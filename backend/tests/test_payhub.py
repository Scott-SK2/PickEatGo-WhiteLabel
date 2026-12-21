"""
Service de paiement central (apps.payhub) et passerelle distante des instances (billing.gateway.RemoteGateway).

Dans ces tests, un même processus joue les deux rôles : l'instance « resto » (qui n'a aucune clé Stripe et passe par le
service central) et le service central (qui détient la clé et parle au faux Stripe). Les appels HTTP entre les deux
sont acheminés vers le client de test de Django.
"""
import json
import time

import pytest
import requests
from django.core import mail
from rest_framework.test import APIClient

from apps.billing import gateway, services
from apps.billing.models import OrderPayment, PaymentAccount, Subscription
from apps.orders.models import Order
from apps.payhub import registry, service as hub_service
from test_billing import BASE, WEBHOOK_SECRET, FakeStripe, as_admin, as_client, dish, orders_seen_by, owner, place, plan, signed  # noqa: F401

HUB = "https://pay.example.com"
RESTO_API, OTHER_API = "https://resto-api.example.com", "https://autre-api.example.com"
TOKEN, OTHER_TOKEN = "jeton-resto-" + "a" * 40, "jeton-autre-" + "b" * 40


class Wire:
    """Remplace requests.post : achemine vers le service central ou vers l'instance, et garde la trace des envois."""

    def __init__(self):
        self.sent, self.instance_down, self.hub_down = [], False, False

    def __call__(self, url, json=None, data=None, headers=None, timeout=None):
        self.sent.append({"url": url, "json": json, "data": data, "headers": dict(headers or {})})
        if url.startswith(HUB):
            if self.hub_down:
                raise requests.ConnectionError("service central éteint")
            extra = {"HTTP_AUTHORIZATION": headers["Authorization"]} if headers and "Authorization" in headers else {}
            return _Reply(APIClient().post(url[len(HUB):], json or {}, format="json", **extra))
        if url.startswith(RESTO_API):
            if self.instance_down:
                raise requests.ConnectionError("instance endormie")
            return _Reply(APIClient().post(url[len(RESTO_API):], data=data, content_type="application/json",
                                           HTTP_STRIPE_SIGNATURE=headers["Stripe-Signature"]))
        return _Reply(None, 502)


class _Reply:
    def __init__(self, response, code=None):
        self.status_code = code or response.status_code
        self._response = response

    def json(self):
        if self._response is None:
            raise ValueError("pas de corps")
        return self._response.json()


@pytest.fixture
def hub(monkeypatch, settings):
    """Le service central (clé Stripe, deux instances déclarées) et l'instance « resto » qui passe par lui."""
    settings.PAYMENT_HUB_MODE = True
    settings.PAYMENT_HUB_INSTANCES = {"resto": f"{RESTO_API}|{TOKEN}", "autre": f"{OTHER_API}|{OTHER_TOKEN}"}
    settings.STRIPE_SECRET_KEY, settings.STRIPE_WEBHOOK_SECRET = "sk_test_cle_centrale", WEBHOOK_SECRET
    settings.PAYMENT_HUB_URL, settings.PAYMENT_HUB_TOKEN = HUB, TOKEN
    settings.FRONTEND_URL, settings.EMAIL_SYNC = "https://resto.example.com", True
    fake, wire = FakeStripe(), Wire()
    monkeypatch.setattr(gateway, "direct_gateway", lambda: fake)
    monkeypatch.setattr(requests, "post", wire)
    hub_service._owners.clear()
    fake.wire = wire
    return fake


def ask(token, method, **params):
    """Appel direct au service central, comme le ferait une instance."""
    return APIClient().post("/api/v1/hub/call/", {"method": method, "params": params}, format="json", HTTP_AUTHORIZATION=f"Bearer {token}")


@pytest.fixture
def connected(hub, owner, restaurant):
    """Compte de paiement du restaurant ouvert et validé en passant par le service central."""
    assert owner.post(f"{BASE}payments/connect/", {"restaurant": str(restaurant.id)}, format="json").status_code == 200
    account = PaymentAccount.objects.get(restaurant=restaurant)
    hub.complete_onboarding(account.stripe_account_id)
    owner.post(f"{BASE}payments/refresh/", {"restaurant": str(restaurant.id)}, format="json")
    account.refresh_from_db()
    assert account.ready
    return account


# ── Le service lui-même ───────────────────────────────────────────────────────
@pytest.mark.django_db
class TestService:
    def test_hidden_on_an_ordinary_instance(self, api_client, settings):
        settings.PAYMENT_HUB_MODE = False
        assert api_client.get("/api/v1/hub/").status_code == 404
        assert api_client.post("/api/v1/hub/call/", {}, format="json").status_code == 404
        assert api_client.post("/api/v1/hub/webhook/", {}, format="json").status_code == 404

    def test_central_service_serves_nothing_else(self, api_client, hub, settings):
        settings.ROOT_URLCONF = "pickeatgo.urls_hub"
        info = api_client.get("/api/v1/hub/")
        assert info.status_code == 200 and info.json() == {"service": "pickeatgo-payments", "mode": "test", "webhook": True, "instances": 2, "problems": []}
        assert api_client.get("/api/v1/health/").status_code == 200
        for path in ("/api/v1/orders/", "/api/v1/auth/login/", "/api/v1/billing/", "/api/v1/branding/", "/admin/"):
            assert api_client.get(path).status_code == 404, path

    def test_a_token_is_required(self, hub):
        assert ask("", "retrieve_account", account_id="acct_1").status_code == 401
        assert ask("x" * 50, "retrieve_account", account_id="acct_1").status_code == 401
        assert APIClient().post("/api/v1/hub/call/", {"method": "retrieve_account"}, format="json").status_code == 401
        assert APIClient().post("/api/v1/hub/status/", HTTP_AUTHORIZATION=f"Bearer {OTHER_TOKEN}").json() == {"instance": "autre", "mode": "test", "webhook": True}
        assert APIClient().post("/api/v1/hub/status/").status_code == 401

    def test_declarations_are_checked(self, settings):
        settings.PAYMENT_HUB_INSTANCES = {"ok": f"https://a.example.com|{TOKEN}", "court": "https://b.example.com|abc", "http": f"http://c.example.com|{OTHER_TOKEN}",
                                          "vide": "https://d.example.com", "double": f"https://e.example.com/|{TOKEN}|acct_1, acct_2,autre"}
        found = registry.instances()
        assert sorted(found) == ["double", "ok"] and found["double"] == {"id": "double", "url": "https://e.example.com", "token": TOKEN, "accounts": ["acct_1", "acct_2"]}
        problems = " ".join(registry.problems())
        assert "HUB_INSTANCE_COURT" in problems and "HUB_INSTANCE_HTTP" in problems and "HUB_INSTANCE_VIDE" in problems and "même jeton" in problems
        assert TOKEN not in problems and registry.by_token(TOKEN)["id"] in ("ok", "double") and registry.by_token("") is None

    def test_unknown_operations_and_bad_parameters(self, hub):
        r = ask(TOKEN, "delete_everything")
        assert r.status_code == 400 and r.json()["error"]["code"] == "unknown_method"
        assert ask(TOKEN, "_call").status_code == 400 and ask(TOKEN, "client").status_code == 400
        r = ask(TOKEN, "create_account")
        assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"

    def test_every_gateway_method_has_an_access_rule(self):
        assert set(hub_service.HANDLERS) == set(gateway.REMOTE_METHODS) and "create_order_session" in gateway.REMOTE_METHODS and len(gateway.REMOTE_METHODS) == 16


# ── Une instance sans clé Stripe ──────────────────────────────────────────────
@pytest.mark.django_db
class TestInstanceThroughTheService:
    def test_state_reports_the_central_service(self, hub, owner, restaurant):
        state = owner.get(BASE, {"restaurant": str(restaurant.id)}).data
        assert state["stripe"] == {"configured": True, "mode": "test", "webhook": True, "central": True, "central_ok": True, "central_error": ""}
        assert isinstance(gateway.get_gateway(), gateway.RemoteGateway) and gateway.is_configured()

    def test_order_paid_and_refunded_without_any_stripe_key_on_the_instance(self, hub, connected, as_client, owner, restaurant, dish):
        assert hub.accounts[connected.stripe_account_id]["metadata"] == {"instance": "resto"}       # le compte est marqué au nom de l'instance
        r = place(as_client, restaurant, dish, pay_online=True)
        assert r.status_code == 201 and r.data["payment_url"].startswith("https://checkout.stripe.test/c/")
        name, acct, kw = [c for c in hub.calls if c[0] == "create_order_session"][-1]
        assert acct == connected.stripe_account_id and kw["amount_cents"] == 2500
        assert kw["metadata"]["instance"] == "resto" and kw["metadata"]["order"] == r.data["id"] and kw["idempotency_key"] == f"resto-order-{r.data['id']}"
        payment = OrderPayment.objects.get(order_id=r.data["id"])
        hub.pay(payment.session_id)
        assert as_client.post(f"{BASE}orders/{r.data['id']}/confirm/").data["payment"] == "paid"
        assert orders_seen_by(owner) == [r.data["id"]] and len(mail.outbox) == 1
        assert owner.patch(f"/api/v1/orders/{r.data['id']}/cancel/").data["refunded"] is True
        payment.refresh_from_db()
        assert hub.refunds == [(payment.payment_intent_id, connected.stripe_account_id, f"resto-refund-{payment.id}")]
        calls = [s for s in hub.wire.sent if s["url"] == f"{HUB}/api/v1/hub/call/"]
        assert calls and all(s["headers"]["Authorization"] == f"Bearer {TOKEN}" for s in calls)

    def test_subscription_through_the_service(self, hub, owner, restaurant, plan):
        from apps.billing.models import Plan
        url = owner.post(f"{BASE}subscription/checkout/", {"restaurant": str(restaurant.id), "plan": str(plan.id)}, format="json").data["url"]
        kw = [c for c in hub.calls if c[0] == "create_subscription_session"][-1][1]
        assert kw["metadata"] == {"restaurant": str(restaurant.id), "plan": str(plan.id), "instance": "resto"}
        sub = hub.subscribe(url.rsplit("/", 1)[1])
        state = owner.post(f"{BASE}subscription/confirm/", {"restaurant": str(restaurant.id), "session_id": url.rsplit("/", 1)[1]}, format="json").data
        assert state["subscription"]["status"] == "active" and state["subscription"]["managed_by_stripe"]
        premium = Plan.objects.get(name="Premium")
        assert owner.post(f"{BASE}subscription/change/", {"restaurant": str(restaurant.id), "plan": str(premium.id)}, format="json").data["subscription"]["plan"]["name"] == "Premium"
        assert hub.subscriptions[sub["id"]]["metadata"]["instance"] == "resto"
        assert owner.post(f"{BASE}subscription/cancel/", {"restaurant": str(restaurant.id)}, format="json").data["subscription"]["cancel_at_period_end"]
        assert owner.post(f"{BASE}subscription/portal/", {"restaurant": str(restaurant.id)}, format="json").data["url"].startswith("https://billing.stripe.test/")

    def test_service_down_is_said_plainly(self, hub, owner, as_client, restaurant, dish, connected):
        hub.wire.hub_down = True
        r = place(as_client, restaurant, dish, pay_online=True)
        assert r.status_code == 502 and "service de paiement ne répond pas" in r.data["detail"]
        assert Order.objects.get().status == Order.CANCELLED                       # pas de commande fantôme
        from rest_framework.test import APIClient as Client
        from apps.accounts.models import User
        admin = Client()
        admin.force_authenticate(User.objects.create_superuser(email="ed@test.com", password="pass1234", first_name="E", last_name="D"))
        state = admin.get(f"{BASE}admin/").data["stripe"]                           # l'écran de l'éditeur interroge le service à chaque ouverture
        assert state["central"] and not state["central_ok"] and state["mode"] == "" and state["central_error"] == "unreachable"
        assert owner.get(BASE, {"restaurant": str(restaurant.id)}).data["stripe"]["central_ok"] is False
        hub.wire.hub_down = False
        assert admin.get(f"{BASE}admin/").data["stripe"] == {"configured": True, "mode": "test", "webhook": True, "central": True, "central_ok": True, "central_error": ""}

    def test_wrong_token_is_reported_to_the_publisher(self, hub, owner, restaurant, settings):
        settings.PAYMENT_HUB_TOKEN = "z" * 50
        r = owner.post(f"{BASE}payments/connect/", {"restaurant": str(restaurant.id)}, format="json")
        assert r.status_code == 502 and "accès au service de paiement est refusé" in r.data["detail"]
        gateway.hub_status(refresh=True)
        state = owner.get(BASE, {"restaurant": str(restaurant.id)}).data["stripe"]
        assert state["central"] and not state["central_ok"] and state["central_error"] == "token"       # il répond, mais ne reconnaît pas ce jeton

    def test_remote_gateway_requires_https(self, settings):
        settings.PAYMENT_HUB_URL, settings.PAYMENT_HUB_TOKEN, settings.DEBUG = "http://pay.example.com", TOKEN, False
        with pytest.raises(gateway.StripeGatewayError):
            gateway.RemoteGateway()
        settings.PAYMENT_HUB_URL = ""
        assert not gateway.uses_hub() and not gateway.is_configured()


# ── Cloisonnement entre instances ─────────────────────────────────────────────
@pytest.mark.django_db
class TestIsolation:
    def test_another_instance_cannot_touch_this_restaurants_money(self, hub, connected, as_client, restaurant, dish):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        payment = OrderPayment.objects.get(order_id=oid)
        hub.pay(payment.session_id)
        acct = connected.stripe_account_id
        before = len(hub.calls)
        for method, params in (("retrieve_account", {"account_id": acct}),
                               ("account_link", {"account_id": acct, "refresh_url": "https://x.example.com", "return_url": "https://x.example.com"}),
                               ("create_order_session", {"account_id": acct, "amount_cents": 100, "currency": "eur", "title": "x", "success_url": "https://x.example.com",
                                                         "cancel_url": "https://x.example.com", "expires_at": int(time.time()) + 1900, "metadata": {}, "idempotency_key": "k"}),
                               ("retrieve_session", {"session_id": payment.session_id, "account_id": acct}),
                               ("expire_session", {"session_id": payment.session_id, "account_id": acct}),
                               ("refund", {"payment_intent_id": "pi_1", "account_id": acct, "idempotency_key": "k"})):
            r = ask(OTHER_TOKEN, method, **params)
            assert r.status_code == 404 and r.json()["error"]["code"] == "resource_missing", method
        assert len(hub.calls) == before and hub.refunds == []                        # rien n'est parti chez Stripe
        assert ask(TOKEN, "retrieve_account", account_id=acct).json()["ok"] is True    # le propriétaire, lui, y accède

    def test_another_instance_cannot_touch_this_restaurants_subscription(self, hub, owner, restaurant, plan):
        url = owner.post(f"{BASE}subscription/checkout/", {"restaurant": str(restaurant.id), "plan": str(plan.id)}, format="json").data["url"]
        session_id = url.rsplit("/", 1)[1]
        sub = hub.subscribe(session_id)
        for method, params in (("retrieve_subscription", {"subscription_id": sub["id"]}), ("cancel_subscription", {"subscription_id": sub["id"]}),
                               ("set_cancel_at_period_end", {"subscription_id": sub["id"], "cancel": True}),
                               ("change_subscription_price", {"subscription_id": sub["id"], "item_id": "si_1", "price_id": "price_x", "metadata": {}}),
                               ("retrieve_session", {"session_id": session_id}), ("portal_session", {"customer_id": "cus_1", "return_url": "https://x.example.com"})):
            assert ask(OTHER_TOKEN, method, **params).status_code == 404, method
        assert ask(OTHER_TOKEN, "list_subscriptions", customer_id="cus_1").json() == {"ok": True, "result": []}
        assert ask(OTHER_TOKEN, "list_invoices", customer_id="cus_1").json() == {"ok": True, "result": []}       # ni ses factures
        mine = ask(TOKEN, "list_invoices", customer_id="cus_1", limit=500).json()["result"]
        assert len(mine) == 1 and mine[0]["amount_paid"] == 6900 and [c for c in hub.calls if c[0] == "list_invoices"][-1][2] == 50
        assert hub.subscriptions[sub["id"]]["status"] == "active" and not hub.subscriptions[sub["id"]]["cancel_at_period_end"]
        # Un client Stripe d'une autre instance n'est pas réutilisé : la page d'abonnement repart de l'adresse e-mail
        ask(OTHER_TOKEN, "create_subscription_session", amount_cents=3900, currency="eur", product_name="x", success_url="https://x.example.com",
            cancel_url="https://x.example.com", customer_id="cus_1", customer_email="autre@example.com", metadata={"restaurant": "r"})
        kw = [c for c in hub.calls if c[0] == "create_subscription_session"][-1][1]
        assert kw["customer_id"] == "" and kw["customer_email"] == "autre@example.com" and kw["metadata"]["instance"] == "autre"

    def test_an_account_created_before_the_service_is_attached_by_declaration(self, hub, settings):
        legacy = hub.create_account("ancien@example.com")                             # créé avant le service central : aucune marque
        assert ask(TOKEN, "retrieve_account", account_id=legacy["id"]).status_code == 404
        hub_service._owners.clear()
        settings.PAYMENT_HUB_INSTANCES = {"resto": f"{RESTO_API}|{TOKEN}|{legacy['id']}", "autre": f"{OTHER_API}|{OTHER_TOKEN}"}
        assert ask(TOKEN, "retrieve_account", account_id=legacy["id"]).json()["ok"] is True
        assert ask(OTHER_TOKEN, "retrieve_account", account_id=legacy["id"]).status_code == 404

    def test_stripe_refusals_pass_through(self, hub, connected):
        hub.fail_refund = True
        r = ask(TOKEN, "refund", payment_intent_id="pi_1", account_id=connected.stripe_account_id, idempotency_key="k")
        assert r.status_code == 200 and r.json() == {"ok": False, "error": {"message": "charge_already_refunded", "code": "charge_already_refunded", "status": 400}}


# ── Notifications : Stripe → service central → instance ───────────────────────
@pytest.mark.django_db
class TestNotifications:
    def _deliver(self, event, **kw):
        body, header = signed(event, **kw)
        return APIClient().post("/api/v1/hub/webhook/", data=body, content_type="application/json", HTTP_STRIPE_SIGNATURE=header)

    def test_payment_notification_reaches_the_right_instance(self, hub, connected, as_client, owner, restaurant, dish):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        payment = OrderPayment.objects.get(order_id=oid)
        hub.pay(payment.session_id)                                                   # le client a fermé son navigateur
        event = {"id": "evt_1", "type": "checkout.session.completed", "account": connected.stripe_account_id,
                 "data": {"object": {"id": payment.session_id, "mode": "payment"}}}
        r = self._deliver(event)
        assert r.status_code == 200 and r.json() == {"received": True, "forwarded": "resto", "status": 200}
        sent = [s for s in hub.wire.sent if s["url"].startswith(RESTO_API)][-1]
        assert sent["url"] == f"{RESTO_API}/api/v1/billing/webhook/" and json.loads(sent["data"]) == event
        assert gateway._verify(sent["data"], sent["headers"]["Stripe-Signature"], [TOKEN])["id"] == "evt_1"     # signée avec le jeton de l'instance
        with pytest.raises(gateway.StripeGatewayError):
            gateway._verify(sent["data"], sent["headers"]["Stripe-Signature"], [WEBHOOK_SECRET])
        assert orders_seen_by(owner) == [oid] and len(mail.outbox) == 1

    def test_instance_asleep_means_stripe_will_retry(self, hub, connected, as_client, restaurant, dish):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        payment = OrderPayment.objects.get(order_id=oid)
        hub.pay(payment.session_id)
        event = {"type": "checkout.session.completed", "account": connected.stripe_account_id, "data": {"object": {"id": payment.session_id, "mode": "payment"}}}
        hub.wire.instance_down = True
        assert self._deliver(event).status_code == 503
        assert OrderPayment.objects.get(pk=payment.pk).status == OrderPayment.PENDING
        hub.wire.instance_down = False
        assert self._deliver(event).status_code == 200 and OrderPayment.objects.get(pk=payment.pk).status == OrderPayment.PAID

    def test_unknown_accounts_and_forged_notifications(self, hub, connected):
        before = len(hub.wire.sent)
        unknown = {"type": "checkout.session.completed", "account": "acct_inconnu", "data": {"object": {"id": "cs_x", "mode": "payment"}}}
        assert self._deliver(unknown).json() == {"received": True, "forwarded": None}
        mine = {"type": "account.updated", "account": connected.stripe_account_id, "data": {"object": {"id": connected.stripe_account_id}}}
        assert self._deliver(mine, secret="whsec_faux").status_code == 400
        assert self._deliver(mine, at=time.time() - 3600).status_code == 400
        assert len(hub.wire.sent) == before                                           # rien n'a été transmis

    def test_subscription_events_are_routed_by_their_mark(self, hub, owner, restaurant, plan):
        url = owner.post(f"{BASE}subscription/checkout/", {"restaurant": str(restaurant.id), "plan": str(plan.id)}, format="json").data["url"]
        sub = hub.subscribe(url.rsplit("/", 1)[1])
        done = {"type": "checkout.session.completed", "data": {"object": {"id": url.rsplit("/", 1)[1], "mode": "subscription", "subscription": sub["id"],
                                                                         "metadata": {"restaurant": str(restaurant.id), "instance": "resto"}}}}
        assert self._deliver(done).json()["forwarded"] == "resto"
        local = Subscription.objects.get(restaurant=restaurant)
        assert local.source == Subscription.STRIPE and local.status == Subscription.ACTIVE
        hub.subscriptions[sub["id"]]["status"] = "past_due"
        invoice = {"type": "invoice.payment_failed", "data": {"object": {"id": "in_1", "object": "invoice", "customer": "cus_1",
                                                                         "parent": {"subscription_details": {"subscription": sub["id"]}}}}}
        assert self._deliver(invoice).json()["forwarded"] == "resto"                  # facture sans marque : l'abonnement est relu pour trouver l'instance
        local.refresh_from_db()
        assert local.status == Subscription.PAST_DUE
        orphan = {"type": "customer.subscription.updated", "data": {"object": {"id": "sub_x", "object": "subscription", "metadata": {"instance": "disparue"}}}}
        assert self._deliver(orphan).json()["forwarded"] is None

    def test_instance_only_trusts_its_own_token(self, hub, connected, api_client, settings):
        settings.STRIPE_WEBHOOK_SECRET = ""                                           # une instance qui passe par le service n'a pas ce secret
        event = {"type": "account.updated", "account": connected.stripe_account_id, "data": {"object": dict(hub.accounts[connected.stripe_account_id])}}
        body = json.dumps(event)
        post = lambda sig: api_client.post(f"{BASE}webhook/", data=body, content_type="application/json", HTTP_STRIPE_SIGNATURE=sig)    # noqa: E731
        assert post(gateway.sign_payload(body, TOKEN)).json() == {"received": True, "result": "ok"}
        assert post(gateway.sign_payload(body, OTHER_TOKEN)).status_code == 400
        assert post(gateway.sign_payload(body, WEBHOOK_SECRET)).status_code == 400
