"""
Paiement par carte des commandes et abonnement mensuel des restaurants (apps.billing).

Stripe est remplacé par un faux en mémoire (mêmes méthodes que billing.gateway.Gateway). La forme réelle des appels est
vérifiée à part, face au simulateur officiel stripe-mock, quand STRIPE_MOCK_URL est défini (voir la fin du fichier).
"""
import hashlib
import hmac
import json
import os
import time
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core import mail
from django.core.management import call_command
from django.utils import timezone

from apps.accounts.models import User
from apps.billing import gateway, services
from apps.billing.models import BillingSettings, OrderPayment, PaymentAccount, Plan, Subscription
from apps.menus.models import Category, MenuItem
from apps.orders.models import Order
from apps.restaurants.models import Restaurant

BASE = "/api/v1/billing/"
WEBHOOK_SECRET = "whsec_test_secret"


class FakeStripe:
    """Stripe en mémoire : comptes connectés, pages de paiement, remboursements, abonnements."""

    def __init__(self):
        self.calls = []
        self.accounts, self.sessions, self.subscriptions, self.refunds, self.products, self.prices = {}, {}, {}, [], {}, {}
        self.invoices = []
        self.down = False
        self.fail_refund = False
        self.n = 0

    def _check(self):
        if self.down:
            raise gateway.StripeGatewayError("Stripe injoignable", code="api_connection_error")

    def _id(self, prefix):
        self.n += 1
        return f"{prefix}_{self.n}"

    # comptes
    def create_account(self, email, name="", url="", metadata=None):
        self._check()
        acc = {"id": self._id("acct"), "email": email, "metadata": dict(metadata or {}), "charges_enabled": False, "payouts_enabled": False, "details_submitted": False,
               "requirements": {"currently_due": ["external_account"], "disabled_reason": "requirements.past_due"}}
        self.accounts[acc["id"]] = acc
        self.calls.append(("create_account", email, name))
        return dict(acc)

    def retrieve_account(self, account_id):
        self._check()
        if account_id not in self.accounts:
            raise gateway.StripeGatewayError(f"No such account: '{account_id}'", code="resource_missing", status=404)
        return dict(self.accounts[account_id])

    def account_link(self, account_id, refresh_url, return_url):
        self._check()
        self.calls.append(("account_link", account_id, refresh_url, return_url))
        return {"url": f"https://connect.stripe.test/setup/{account_id}"}

    def complete_onboarding(self, account_id):
        self.accounts[account_id].update(charges_enabled=True, payouts_enabled=True, details_submitted=True, requirements={"currently_due": []})

    # paiement d'une commande
    def create_order_session(self, account_id, **kw):
        self._check()
        sid = self._id("cs_test")
        self.sessions[sid] = {"id": sid, "url": f"https://checkout.stripe.test/c/{sid}", "mode": "payment", "status": "open", "payment_status": "unpaid",
                              "payment_intent": None, "expires_at": kw["expires_at"], "metadata": kw["metadata"], "livemode": False,
                              "_account": account_id, "_amount": kw["amount_cents"]}
        self.calls.append(("create_order_session", account_id, kw))
        return dict(self.sessions[sid])

    def pay(self, session_id):
        self.sessions[session_id].update(status="complete", payment_status="paid", payment_intent=self._id("pi"))

    def retrieve_session(self, session_id, account_id=None):
        self._check()
        session = self.sessions[session_id]
        assert session.get("_account") == account_id, "la session doit être lue sur le compte où elle a été créée"
        return dict(session)

    def expire_session(self, session_id, account_id=None):
        self._check()
        assert self.sessions[session_id]["status"] == "open"
        self.sessions[session_id]["status"] = "expired"
        self.calls.append(("expire_session", session_id, account_id))
        return dict(self.sessions[session_id])

    def refund(self, payment_intent_id, account_id, idempotency_key):
        self._check()
        if self.fail_refund:
            raise gateway.StripeGatewayError("charge_already_refunded", code="charge_already_refunded", status=400)
        self.refunds.append((payment_intent_id, account_id, idempotency_key))
        return {"id": self._id("re"), "status": "succeeded"}

    # abonnement
    def create_subscription_session(self, **kw):
        self._check()
        sid = self._id("cs_test")
        self.sessions[sid] = {"id": sid, "url": f"https://checkout.stripe.test/s/{sid}", "mode": "subscription", "status": "open",
                              "payment_status": "unpaid", "subscription": None, "metadata": kw["metadata"], "_account": None, "_kw": kw}
        self.calls.append(("create_subscription_session", kw))
        return dict(self.sessions[sid])

    def subscribe(self, session_id, status="active"):
        """Le restaurateur a payé la page d'abonnement."""
        session = self.sessions[session_id]
        sub = {"id": self._id("sub"), "status": status, "customer": "cus_1", "cancel_at_period_end": False, "metadata": dict(session["metadata"]),
               "items": {"data": [{"id": "si_1", "current_period_end": int(time.time()) + 30 * 86400, "price": {"id": "price_1", "product": "prod_1"}}]}}
        self.subscriptions[sub["id"]] = sub
        session.update(status="complete", payment_status="paid", subscription=sub["id"])
        amount = session["_kw"]["amount_cents"]
        self.invoices.append({"id": self._id("in"), "number": f"PEG-{len(self.invoices) + 1:04d}", "status": "paid", "created": int(time.time()), "customer": "cus_1",
                              "total": amount, "amount_paid": amount, "amount_due": 0, "currency": "eur",
                              "url": "https://invoice.stripe.test/i/1", "description": f"1 × {session['_kw']['product_name']}"})
        return sub

    def list_invoices(self, customer_id, limit=12):
        self._check()
        self.calls.append(("list_invoices", customer_id, limit))
        return [dict(i) for i in self.invoices if i["customer"] == customer_id][:limit]

    def retrieve_subscription(self, subscription_id):
        self._check()
        return json.loads(json.dumps(self.subscriptions[subscription_id]))

    def list_subscriptions(self, customer_id):
        self._check()
        return [json.loads(json.dumps(s)) for s in self.subscriptions.values() if s["customer"] == customer_id]

    def create_monthly_price(self, *, amount_cents, currency, product_name, metadata):
        self._check()
        price = {"id": self._id("price"), "object": "price", "unit_amount": amount_cents, "currency": currency, "product": self._id("prod"), "active": True}
        self.products[price["product"]] = product_name
        self.prices[price["id"]] = price
        self.calls.append(("create_price", amount_cents, product_name))
        return dict(price)

    def change_subscription_price(self, subscription_id, item_id, price_id, *, metadata):
        self._check()
        sub = self.subscriptions[subscription_id]
        assert item_id == sub["items"]["data"][0]["id"] and price_id in self.prices, "ligne et prix existants attendus"
        sub["items"]["data"][0]["price"] = dict(self.prices[price_id])
        sub["metadata"] = metadata
        self.calls.append(("change_price", subscription_id, item_id, price_id))
        return self.retrieve_subscription(subscription_id)

    def set_cancel_at_period_end(self, subscription_id, cancel):
        self._check()
        self.subscriptions[subscription_id]["cancel_at_period_end"] = bool(cancel)
        return self.retrieve_subscription(subscription_id)

    def cancel_subscription(self, subscription_id):
        self._check()
        self.subscriptions[subscription_id].update(status="canceled", ended_at=int(time.time()))
        self.calls.append(("cancel_subscription", subscription_id))
        return self.retrieve_subscription(subscription_id)

    def portal_session(self, customer_id, return_url):
        self._check()
        return {"url": f"https://billing.stripe.test/p/{customer_id}"}


# ── Fixtures ──────────────────────────────────────────────────────────────────
@pytest.fixture
def stripe(monkeypatch, settings):
    settings.STRIPE_SECRET_KEY, settings.STRIPE_WEBHOOK_SECRET = "sk_test_cle", WEBHOOK_SECRET
    settings.FRONTEND_URL = "https://resto.example.com"
    settings.EMAIL_SYNC = True            # e-mails envoyés tout de suite (sinon en arrière-plan : les vérifications seraient aléatoires)
    fake = FakeStripe()
    monkeypatch.setattr(gateway, "get_gateway", lambda: fake)
    return fake


@pytest.fixture
def dish(restaurant):
    cat = Category.objects.create(restaurant=restaurant, name="Plats")
    return MenuItem.objects.create(category=cat, name="Burger", price=Decimal("12.50"), stock_qty=10)


@pytest.fixture
def account(stripe, restaurant):
    """Compte de paiement du restaurant, inscription Stripe terminée."""
    created = stripe.create_account(restaurant.owner.email)
    stripe.complete_onboarding(created["id"])
    acc = PaymentAccount.objects.create(restaurant=restaurant, stripe_account_id=created["id"])
    return services.apply_account(acc, stripe.retrieve_account(created["id"]))


@pytest.fixture
def owner(api_client, restaurateur_user):
    api_client.force_authenticate(restaurateur_user)
    return api_client


@pytest.fixture
def as_client(client_user):
    from rest_framework.test import APIClient
    c = APIClient()
    c.force_authenticate(client_user)
    return c


@pytest.fixture
def as_admin(admin_user):
    from rest_framework.test import APIClient
    c = APIClient()
    c.force_authenticate(admin_user)
    return c


@pytest.fixture
def plan(db):
    return Plan.objects.filter(is_featured=True).first() or Plan.objects.create(name="Pro", price=Decimal("69.00"), is_featured=True)


def other_client(n):
    """Un autre client connecté (un même client qui repasse commande fait abandonner sa page de paiement précédente)."""
    from rest_framework.test import APIClient
    user = User.objects.create_user(email=f"client{n}@example.com", password="Essai-1234", first_name="Client", last_name=str(n), phone="0470")
    c = APIClient()
    c.force_authenticate(user)
    return c


def place(client, restaurant, dish, qty=2, **extra):
    return client.post("/api/v1/orders/", {"restaurant": str(restaurant.id), "order_type": "emporter", "pickup_slot": "23:59",
                                           "pickup_date": timezone.localdate().isoformat(),
                                           "items": [{"menu_item_id": str(dish.id), "qty": qty}], **extra}, format="json")


def paid_order(as_client, stripe, restaurant, dish):
    r = place(as_client, restaurant, dish, pay_online=True)
    assert r.status_code == 201, r.data
    payment = OrderPayment.objects.get(order_id=r.data["id"])
    stripe.pay(payment.session_id)
    assert as_client.post(f"{BASE}orders/{r.data['id']}/confirm/").data["payment"] == "paid"
    return Order.objects.get(pk=r.data["id"])


def signed(payload, secret=WEBHOOK_SECRET, at=None):
    """Corps et en-tête Stripe-Signature tels que Stripe les envoie (HMAC-SHA256 de « horodatage.corps »)."""
    body = json.dumps(payload)
    ts = int(at or time.time())
    sig = hmac.new(secret.encode(), f"{ts}.{body}".encode(), hashlib.sha256).hexdigest()
    return body, f"t={ts},v1={sig}"


def webhook(client, payload, **kw):
    body, header = signed(payload, **kw)
    return client.post(f"{BASE}webhook/", data=body, content_type="application/json", HTTP_STRIPE_SIGNATURE=header)


def orders_seen_by(client):
    return [o["id"] for o in client.get("/api/v1/orders/").data["results"]]


# ── Compte de paiement du restaurant ──────────────────────────────────────────
@pytest.mark.django_db
class TestPaymentAccount:
    def test_nothing_is_offered_without_stripe(self, owner, restaurant, api_client):
        state = owner.get(BASE, {"restaurant": str(restaurant.id)}).data
        assert state["stripe"] == {"configured": False, "mode": "", "webhook": False, "central": False, "central_ok": False, "central_error": ""}
        assert state["payments"]["customer_view"] == {"enabled": False, "required": False}
        public = api_client.get(f"/api/v1/restaurants/{restaurant.id}/").data
        assert public["online_payment"] == {"enabled": False, "required": False} and public["ordering_suspended"] is False
        r = owner.post(f"{BASE}payments/connect/", {"restaurant": str(restaurant.id)}, format="json")
        assert r.status_code == 502 and "pas activé" in r.data["detail"]

    def test_onboarding_then_card_payment_is_offered(self, owner, restaurant, stripe):
        r = owner.post(f"{BASE}payments/connect/", {"restaurant": str(restaurant.id)}, format="json")
        assert r.status_code == 200 and r.data["url"].startswith("https://connect.stripe.test/setup/acct_")
        acc = PaymentAccount.objects.get(restaurant=restaurant)
        assert stripe.calls[0] == ("create_account", "resto@test.com", "Test Burger")
        assert stripe.calls[1][2:] == ("https://resto.example.com/dashboard?stripe=reprendre", "https://resto.example.com/dashboard?stripe=retour")
        assert r.data["payments"]["account"]["ready"] is False and r.data["payments"]["customer_view"]["enabled"] is False
        owner.post(f"{BASE}payments/connect/", {"restaurant": str(restaurant.id)}, format="json")
        assert PaymentAccount.objects.count() == 1 and len(stripe.accounts) == 1                    # le compte n'est créé qu'une fois
        stripe.complete_onboarding(acc.stripe_account_id)
        state = owner.post(f"{BASE}payments/refresh/", {"restaurant": str(restaurant.id)}, format="json").data
        assert state["payments"]["account"]["ready"] and state["payments"]["customer_view"] == {"enabled": True, "required": True}
        assert state["stripe"]["mode"] == "test"

    def test_restaurateur_chooses_optional_or_off(self, owner, restaurant, account):
        r = owner.patch(f"{BASE}payments/settings/", {"restaurant": str(restaurant.id), "online_required": False}, format="json")
        assert r.data["payments"]["customer_view"] == {"enabled": True, "required": False}
        r = owner.patch(f"{BASE}payments/settings/", {"restaurant": str(restaurant.id), "online_enabled": False}, format="json")
        assert r.data["payments"]["customer_view"] == {"enabled": False, "required": False}

    def test_reserved_to_the_owner(self, as_client, as_admin, restaurant, stripe, db):
        other = User.objects.create_user(email="autre@test.com", password="pass1234", first_name="A", last_name="B", role=User.RESTAURATEUR)
        from rest_framework.test import APIClient
        stranger = APIClient()
        stranger.force_authenticate(other)
        for c in (as_client, as_admin, stranger):
            assert c.get(BASE, {"restaurant": str(restaurant.id)}).status_code == 403
            assert c.post(f"{BASE}payments/connect/", {"restaurant": str(restaurant.id)}, format="json").status_code == 403
        assert APIClient().get(BASE).status_code == 401

    def test_account_updated_notification(self, api_client, account, stripe):
        stripe.accounts[account.stripe_account_id].update(charges_enabled=False, requirements={"currently_due": ["individual.verification.document"]})
        event = {"type": "account.updated", "account": account.stripe_account_id, "data": {"object": stripe.accounts[account.stripe_account_id]}}
        assert webhook(api_client, event).data == {"received": True, "result": "ok"}
        account.refresh_from_db()
        assert not account.ready and account.requirements_due
        other = {"type": "account.updated", "account": "acct_autre_instance", "data": {"object": {"id": "acct_autre_instance", "charges_enabled": True}}}
        assert webhook(api_client, other).data["result"] == "ignored"


# ── Paiement d'une commande ───────────────────────────────────────────────────
@pytest.mark.django_db
class TestOrderPayment:
    def test_payment_is_required_when_the_restaurant_asks(self, as_client, restaurant, dish, account):
        r = place(as_client, restaurant, dish)
        assert r.status_code == 400 and "paiement par carte" in str(r.data)
        assert Order.objects.count() == 0

    def test_unpaid_order_is_not_sent_to_the_restaurant(self, as_client, owner, restaurant, dish, account, stripe):
        r = place(as_client, restaurant, dish, pay_online=True)
        assert r.status_code == 201 and r.data["payment_url"].startswith("https://checkout.stripe.test/c/cs_test_")
        order = Order.objects.get(pk=r.data["id"])
        assert order.payment_status == Order.PAY_PENDING and order.status == Order.NEW
        name, acct, kw = stripe.calls[-1]
        assert name == "create_order_session" and acct == account.stripe_account_id            # sur le compte du restaurant, pas celui de l'éditeur
        assert kw["amount_cents"] == 2500 and kw["currency"] == "eur" and kw["metadata"]["order"] == str(order.id)
        assert kw["success_url"] == f"https://resto.example.com/?commande={order.id}&paiement=ok"
        assert kw["cancel_url"].endswith("paiement=annule") and kw["customer_email"] == "client@test.com"
        assert kw["idempotency_key"] == f"order-{order.id}" and "2× Burger" in kw["description"]
        assert 29 * 60 < kw["expires_at"] - time.time() <= 31 * 60 + 5
        assert orders_seen_by(owner) == [] and orders_seen_by(as_client) == [] and mail.outbox == []
        assert owner.patch(f"/api/v1/orders/{order.id}/advance/").status_code == 400            # pas payée : ne se prépare pas
        dish.refresh_from_db()
        assert dish.stock_qty == 8                                                              # le stock est réservé pendant le paiement

    def test_confirmed_payment_releases_the_order_once(self, as_client, owner, restaurant, dish, account, stripe):
        r = place(as_client, restaurant, dish, pay_online=True)
        oid = r.data["id"]
        payment = OrderPayment.objects.get(order_id=oid)
        pending = as_client.post(f"{BASE}orders/{oid}/confirm/").data
        assert pending["payment"] == "pending" and pending["order"] is None and pending["payment_url"] == payment.checkout_url
        stripe.pay(payment.session_id)
        done = as_client.post(f"{BASE}orders/{oid}/confirm/").data
        assert done["payment"] == "paid" and done["order"]["payment_status"] == "payee" and done["order"]["payment_method"] == "en_ligne"
        assert orders_seen_by(owner) == [oid] and orders_seen_by(as_client) == [oid]
        assert len(mail.outbox) == 1 and "enregistrée" in mail.outbox[0].subject
        assert as_client.post(f"{BASE}orders/{oid}/confirm/").data["payment"] == "paid" and len(mail.outbox) == 1     # rejoué : rien de plus
        payment.refresh_from_db()
        assert payment.status == OrderPayment.PAID and payment.payment_intent_id.startswith("pi_") and payment.paid_at

    def test_only_the_buyer_confirms(self, as_client, owner, as_admin, restaurant, dish, account, stripe):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        assert owner.post(f"{BASE}orders/{oid}/confirm/").status_code == 404
        assert as_admin.post(f"{BASE}orders/{oid}/abandon/").status_code == 404

    def test_abandon_cancels_and_gives_stock_back(self, as_client, owner, restaurant, dish, account, stripe):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        r = as_client.post(f"{BASE}orders/{oid}/abandon/")
        assert r.data == {"payment": "cancelled", "order": None}
        order = Order.objects.get(pk=oid)
        assert order.status == Order.CANCELLED and order.payment_status == Order.PAY_ABANDONED
        assert stripe.calls[-1][0] == "expire_session" and OrderPayment.objects.get(order=order).status == OrderPayment.CANCELLED
        dish.refresh_from_db()
        assert dish.stock_qty == 10 and mail.outbox == []
        assert as_client.post(f"{BASE}orders/{oid}/abandon/").data["payment"] == "cancelled"       # rejoué : sans effet

    def test_abandon_after_paying_keeps_the_order(self, as_client, restaurant, dish, account, stripe):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        stripe.pay(OrderPayment.objects.get(order_id=oid).session_id)
        r = as_client.post(f"{BASE}orders/{oid}/abandon/")
        assert r.data["payment"] == "paid" and r.data["order"]["payment_status"] == "payee"
        assert Order.objects.get(pk=oid).status == Order.NEW

    def test_stripe_down_leaves_no_ghost_order(self, as_client, restaurant, dish, account, stripe):
        stripe.down = True
        r = place(as_client, restaurant, dish, pay_online=True)
        assert r.status_code == 502 and "indisponible" in r.data["detail"]
        order = Order.objects.get()
        assert order.status == Order.CANCELLED and order.payment_status == Order.PAY_ABANDONED and not OrderPayment.objects.exists()
        dish.refresh_from_db()
        assert dish.stock_qty == 10

    def test_optional_payment_and_tiny_amounts(self, as_client, owner, restaurant, dish, account, stripe):
        account.online_required = False
        account.save()
        r = place(as_client, restaurant, dish)                                  # paiement au retrait, comme avant
        assert r.status_code == 201 and "payment_url" not in r.data and r.data["payment_status"] == ""
        assert orders_seen_by(owner) == [r.data["id"]] and len(mail.outbox) == 1
        cheap = MenuItem.objects.create(category=dish.category, name="Sauce", price=Decimal("0.30"))
        r = place(as_client, restaurant, cheap, qty=1, pay_online=True)         # sous le minimum de Stripe : pas de page de paiement
        assert r.status_code == 201 and "payment_url" not in r.data and r.data["payment_status"] == ""

    def test_publisher_switch_turns_card_payment_off(self, as_client, restaurant, dish, account, as_admin):
        assert as_admin.patch(f"{BASE}admin/settings/", {"card_payments_enabled": False}, format="json").status_code == 200
        assert services.online_payment_state(restaurant) == {"enabled": False, "required": False}
        assert place(as_client, restaurant, dish, pay_online=True).status_code == 400
        assert place(as_client, restaurant, dish).status_code == 201           # la commande classique reste possible

    def test_paid_order_keeps_its_payment_method(self, as_client, owner, restaurant, dish, account, stripe):
        order = paid_order(as_client, stripe, restaurant, dish)
        for _ in range(3):
            owner.patch(f"/api/v1/orders/{order.id}/advance/", {"payment_method": "especes"}, format="json")
        order.refresh_from_db()
        assert order.status == Order.READY and order.payment_method == Order.PAY_ONLINE


# ── Annulation et remboursement ───────────────────────────────────────────────
@pytest.mark.django_db
class TestRefund:
    def test_restaurant_cancels_a_paid_order(self, as_client, owner, restaurant, dish, account, stripe):
        order = paid_order(as_client, stripe, restaurant, dish)
        r = owner.patch(f"/api/v1/orders/{order.id}/cancel/")
        assert r.status_code == 200 and r.data == {"status": "annulee", "payment_status": "remboursee", "refunded": True}
        payment = OrderPayment.objects.get(order=order)
        assert stripe.refunds == [(payment.payment_intent_id, account.stripe_account_id, f"refund-{payment.id}")]
        assert payment.status == OrderPayment.REFUNDED and payment.refund_id.startswith("re_")
        dish.refresh_from_db()
        assert dish.stock_qty == 10

    def test_client_cancels_a_new_paid_order(self, as_client, restaurant, dish, account, stripe):
        order = paid_order(as_client, stripe, restaurant, dish)
        assert as_client.patch(f"/api/v1/orders/{order.id}/cancel/").data["refunded"] is True
        assert len(stripe.refunds) == 1

    def test_failed_refund_does_not_cancel(self, as_client, owner, restaurant, dish, account, stripe):
        order = paid_order(as_client, stripe, restaurant, dish)
        stripe.fail_refund = True
        r = owner.patch(f"/api/v1/orders/{order.id}/cancel/")
        assert r.status_code == 502 and "n'est pas annulée" in r.data["detail"]
        order.refresh_from_db()
        assert order.status == Order.NEW and order.payment_status == Order.PAY_PAID

    def test_client_cancels_while_on_the_payment_page(self, as_client, restaurant, dish, account, stripe):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        r = as_client.patch(f"/api/v1/orders/{oid}/cancel/")
        assert r.status_code == 200 and r.data["refunded"] is False and stripe.refunds == []
        assert Order.objects.get(pk=oid).status == Order.CANCELLED

    def test_refund_made_in_stripe_is_recorded(self, api_client, as_client, restaurant, dish, account, stripe):
        order = paid_order(as_client, stripe, restaurant, dish)
        pi = OrderPayment.objects.get(order=order).payment_intent_id
        event = {"type": "charge.refunded", "account": account.stripe_account_id, "data": {"object": {"id": "ch_1", "refunded": True, "payment_intent": pi}}}
        assert webhook(api_client, event).data["result"] == "ok"
        order.refresh_from_db()
        assert order.payment_status == Order.PAY_REFUNDED and order.status == Order.NEW      # le restaurateur décide de la suite

    def test_payment_arriving_after_abandon_is_refunded(self, as_client, restaurant, dish, account, stripe):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        payment = OrderPayment.objects.get(order_id=oid)
        Order.objects.filter(pk=oid).update(status=Order.CANCELLED)             # annulée entre-temps, le paiement arrive quand même
        stripe.pay(payment.session_id)
        assert services.confirm_order_payment(payment) == "cancelled"
        payment.refresh_from_db()
        assert payment.status == OrderPayment.REFUNDED and len(stripe.refunds) == 1 and stripe.refunds[0][2] == f"late-{payment.id}"


# ── Notifications de Stripe et rattrapage ─────────────────────────────────────
@pytest.mark.django_db
class TestWebhookAndReconciliation:
    def _event(self, kind, payment, account):
        return {"id": "evt_1", "type": kind, "account": account.stripe_account_id, "data": {"object": {"id": payment.session_id, "mode": "payment"}}}

    def test_completed_notification_releases_the_order(self, api_client, as_client, owner, restaurant, dish, account, stripe):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        payment = OrderPayment.objects.get(order_id=oid)
        stripe.pay(payment.session_id)                                           # le client a fermé son navigateur après avoir payé
        r = webhook(api_client, self._event("checkout.session.completed", payment, account))
        assert r.status_code == 200 and r.data == {"received": True, "result": "paid"}
        assert orders_seen_by(owner) == [oid] and len(mail.outbox) == 1
        assert webhook(api_client, self._event("checkout.session.completed", payment, account)).data["result"] == "paid" and len(mail.outbox) == 1

    def test_a_notification_alone_proves_nothing(self, api_client, as_client, owner, restaurant, dish, account, stripe):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        payment = OrderPayment.objects.get(order_id=oid)
        r = webhook(api_client, self._event("checkout.session.completed", payment, account))     # Stripe dit toujours « non payé »
        assert r.data["result"] == "pending" and orders_seen_by(owner) == []

    def test_expired_notification_cancels(self, api_client, as_client, restaurant, dish, account, stripe):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        payment = OrderPayment.objects.get(order_id=oid)
        stripe.sessions[payment.session_id]["status"] = "expired"
        assert webhook(api_client, self._event("checkout.session.expired", payment, account)).data["result"] == "cancelled"
        assert Order.objects.get(pk=oid).status == Order.CANCELLED

    def test_signature_is_checked(self, api_client, as_client, restaurant, dish, account, stripe, settings):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        payment = OrderPayment.objects.get(order_id=oid)
        stripe.pay(payment.session_id)
        event = self._event("checkout.session.completed", payment, account)
        assert webhook(api_client, event, secret="whsec_autre").status_code == 400
        assert webhook(api_client, event, at=time.time() - 3600).status_code == 400            # notification rejouée une heure après
        body, header = signed(event)
        tampered = api_client.post(f"{BASE}webhook/", data=body.replace("completed", "expired"), content_type="application/json", HTTP_STRIPE_SIGNATURE=header)
        assert tampered.status_code == 400 and api_client.post(f"{BASE}webhook/", data=body, content_type="application/json").status_code == 400
        assert OrderPayment.objects.get(pk=payment.pk).status == OrderPayment.PENDING
        settings.STRIPE_WEBHOOK_SECRET = "whsec_ancien, " + WEBHOOK_SECRET                    # deux secrets acceptés (rotation, deux adresses)
        assert webhook(api_client, event).data["result"] == "paid"
        settings.STRIPE_WEBHOOK_SECRET = ""
        assert webhook(api_client, event).status_code == 503

    def test_other_instances_events_are_ignored(self, api_client, as_client, restaurant, dish, account, stripe):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        payment = OrderPayment.objects.get(order_id=oid)
        stripe.pay(payment.session_id)
        foreign = {"type": "checkout.session.completed", "account": "acct_autre_instance", "data": {"object": {"id": payment.session_id, "mode": "payment"}}}
        assert webhook(api_client, foreign).data["result"] == "ignored"
        unknown = {"type": "checkout.session.completed", "account": account.stripe_account_id, "data": {"object": {"id": "cs_inconnue", "mode": "payment"}}}
        assert webhook(api_client, unknown).data["result"] == "ignored"
        assert webhook(api_client, {"type": "payout.paid", "data": {"object": {}}}).data["result"] == "ignored"

    def test_stripe_unreachable_asks_for_a_retry(self, api_client, as_client, restaurant, dish, account, stripe):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        payment = OrderPayment.objects.get(order_id=oid)
        stripe.pay(payment.session_id)
        stripe.down = True
        assert webhook(api_client, self._event("checkout.session.completed", payment, account)).status_code == 503

    def test_lost_notification_is_caught_up_when_the_restaurant_looks(self, as_client, owner, restaurant, dish, account, stripe):
        paid = place(as_client, restaurant, dish, qty=1, pay_online=True).data["id"]
        gone = place(other_client(2), restaurant, dish, qty=1, pay_online=True).data["id"]
        fresh = place(other_client(3), restaurant, dish, qty=1, pay_online=True).data["id"]
        stripe.pay(OrderPayment.objects.get(order_id=paid).session_id)
        old = timezone.now() - timedelta(minutes=40)
        OrderPayment.objects.filter(order_id__in=[paid, gone]).update(created_at=old, expires_at=old + timedelta(minutes=31))
        assert orders_seen_by(owner) == [paid]                                    # payée : rattrapée ; délai dépassé : annulée ; récente : laissée
        assert Order.objects.get(pk=gone).status == Order.CANCELLED
        assert Order.objects.get(pk=fresh).payment_status == Order.PAY_PENDING
        dish.refresh_from_db()
        assert dish.stock_qty == 8

    def test_daily_command(self, as_client, restaurant, dish, account, stripe, capsys):
        oid = place(as_client, restaurant, dish, pay_online=True).data["id"]
        stripe.pay(OrderPayment.objects.get(order_id=oid).session_id)
        OrderPayment.objects.update(created_at=timezone.now() - timedelta(minutes=10))
        stripe.accounts[account.stripe_account_id]["charges_enabled"] = False
        call_command("billing_sync")
        assert "1 paiement(s) en attente" in capsys.readouterr().out
        assert Order.objects.get(pk=oid).payment_status == Order.PAY_PAID
        account.refresh_from_db()
        assert not account.charges_enabled


# ── Abonnement ────────────────────────────────────────────────────────────────
@pytest.mark.django_db
class TestSubscription:
    def test_new_restaurant_starts_with_a_trial(self, owner, restaurant):
        sub = Subscription.objects.get(restaurant=restaurant)
        assert sub.status == Subscription.TRIALING and sub.manual_until == timezone.localdate() + timedelta(days=30) and sub.is_current()
        state = owner.get(BASE, {"restaurant": str(restaurant.id)}).data
        assert state["subscription"]["is_current"] and not state["subscription"]["ordering_blocked"] and len(state["plans"]) == 3
        assert [p["name"] for p in state["plans"]] == ["Essentiel", "Pro", "Premium"]

    def test_enforcement_and_grace(self, as_client, as_admin, api_client, restaurant, dish):
        sub = Subscription.objects.get(restaurant=restaurant)
        sub.manual_until = timezone.localdate() - timedelta(days=3)
        sub.save()
        assert place(as_client, restaurant, dish).status_code == 201             # l'éditeur n'exige rien : aucune suspension
        as_admin.patch(f"{BASE}admin/settings/", {"subscription_enforced": True, "grace_days": 7}, format="json")
        state = services.subscription_state(restaurant)
        assert not state["is_current"] and not state["ordering_blocked"] and state["grace_ends_at"] is not None     # tolérance en cours
        assert place(as_client, restaurant, dish).status_code == 201
        as_admin.patch(f"{BASE}admin/settings/", {"grace_days": 2}, format="json")
        r = place(as_client, restaurant, dish)
        assert r.status_code == 400 and "momentanément indisponibles" in str(r.data)
        assert api_client.get(f"/api/v1/restaurants/{restaurant.id}/").data["ordering_suspended"] is True
        sub.manual_until = None
        sub.save()
        assert place(as_client, restaurant, dish).status_code == 201

    def test_subscribe_by_card(self, owner, restaurant, stripe, plan):
        r = owner.post(f"{BASE}subscription/checkout/", {"restaurant": str(restaurant.id), "plan": str(plan.id)}, format="json")
        assert r.status_code == 200 and r.data["url"].startswith("https://checkout.stripe.test/s/")
        kw = stripe.calls[-1][1]
        assert kw["amount_cents"] == 6900 and kw["metadata"] == {"restaurant": str(restaurant.id), "plan": str(plan.id)}
        assert kw["customer_email"] == "resto@test.com" and kw["customer_id"] == "" and "offre Pro" in kw["product_name"]
        assert kw["success_url"] == "https://resto.example.com/dashboard?abonnement=ok&session_id={CHECKOUT_SESSION_ID}"
        session_id = r.data["url"].rsplit("/", 1)[1]
        stripe.subscribe(session_id)
        state = owner.post(f"{BASE}subscription/confirm/", {"restaurant": str(restaurant.id), "session_id": session_id}, format="json").data
        s = state["subscription"]
        assert s["status"] == "active" and s["source"] == "stripe" and s["is_current"] and s["plan"]["name"] == "Pro"
        assert s["managed_by_stripe"] and s["current_period_end"] is not None and s["manual_until"] is None
        again = owner.post(f"{BASE}subscription/checkout/", {"restaurant": str(restaurant.id), "plan": str(plan.id)}, format="json")
        assert again.status_code == 502 and "déjà en cours" in again.data["detail"]
        assert owner.post(f"{BASE}subscription/checkout/", {"restaurant": str(restaurant.id), "plan": "pas-une-offre"}, format="json").status_code == 400

    def test_confirm_rejects_another_restaurants_session(self, owner, restaurant, stripe, plan):
        stripe.sessions["cs_test_x"] = {"id": "cs_test_x", "mode": "subscription", "metadata": {"restaurant": "un-autre"}, "subscription": "sub_x", "_account": None}
        r = owner.post(f"{BASE}subscription/confirm/", {"restaurant": str(restaurant.id), "session_id": "cs_test_x"}, format="json")
        assert r.status_code == 502 and Subscription.objects.get(restaurant=restaurant).source == Subscription.MANUAL
        assert owner.post(f"{BASE}subscription/confirm/", {"restaurant": str(restaurant.id), "session_id": "n'importe"}, format="json").status_code == 400

    def _subscribed(self, owner, restaurant, stripe, plan):
        url = owner.post(f"{BASE}subscription/checkout/", {"restaurant": str(restaurant.id), "plan": str(plan.id)}, format="json").data["url"]
        sub = stripe.subscribe(url.rsplit("/", 1)[1])
        owner.post(f"{BASE}subscription/confirm/", {"restaurant": str(restaurant.id), "session_id": url.rsplit("/", 1)[1]}, format="json")
        return sub

    def test_change_plan_cancel_and_resume(self, owner, restaurant, stripe, plan):
        sub = self._subscribed(owner, restaurant, stripe, plan)
        premium = Plan.objects.get(name="Premium")
        r = owner.post(f"{BASE}subscription/change/", {"restaurant": str(restaurant.id), "plan": str(premium.id)}, format="json")
        assert r.data["subscription"]["plan"]["name"] == "Premium"
        created = [c for c in stripe.calls if c[0] == "create_price"]
        assert len(created) == 1 and created[0][1] == 11900 and "offre Premium" in created[0][2]      # prix et produit neufs, au nom de l'offre
        price = stripe.subscriptions[sub["id"]]["items"]["data"][0]["price"]
        assert price["unit_amount"] == 11900 and ("change_price", sub["id"], "si_1", price["id"]) in stripe.calls
        assert stripe.subscriptions[sub["id"]]["metadata"]["plan"] == str(premium.id)
        r = owner.post(f"{BASE}subscription/cancel/", {"restaurant": str(restaurant.id)}, format="json")
        assert r.data["subscription"]["cancel_at_period_end"] and r.data["subscription"]["is_current"]       # reste actif jusqu'à l'échéance
        r = owner.post(f"{BASE}subscription/resume/", {"restaurant": str(restaurant.id)}, format="json")
        assert not r.data["subscription"]["cancel_at_period_end"]
        assert owner.post(f"{BASE}subscription/portal/", {"restaurant": str(restaurant.id)}, format="json").data["url"] == "https://billing.stripe.test/p/cus_1"

    def test_refusal_by_stripe_is_not_presented_as_a_passing_incident(self, owner, restaurant, stripe, plan, monkeypatch):
        self._subscribed(owner, restaurant, stripe, plan)

        def refuse(**kw):
            raise gateway.StripeGatewayError("This product is not active", code="resource_missing", status=400)
        monkeypatch.setattr(stripe, "create_monthly_price", refuse)
        r = owner.post(f"{BASE}subscription/change/", {"restaurant": str(restaurant.id), "plan": str(Plan.objects.get(name="Premium").id)}, format="json")
        assert r.status_code == 502 and "Stripe a refusé la demande (référence : resource_missing)" in r.data["detail"] and "Réessayez" not in r.data["detail"]
        assert Subscription.objects.get(restaurant=restaurant).plan == plan                     # rien n'a changé
        stripe.down = True                                                                    # panne passagère : là, on invite à réessayer
        r = owner.post(f"{BASE}subscription/cancel/", {"restaurant": str(restaurant.id)}, format="json")
        assert r.status_code == 502 and "Réessayez dans quelques minutes" in r.data["detail"]

    def test_actions_need_a_card_subscription(self, owner, restaurant, stripe, plan):
        for action in ("change", "cancel", "resume", "portal"):
            r = owner.post(f"{BASE}subscription/{action}/", {"restaurant": str(restaurant.id), "plan": str(plan.id)}, format="json")
            assert r.status_code == 502, action

    def test_overview_closes_expired_payment_pages(self, as_admin, as_client, restaurant, dish, account, stripe):
        oid = place(as_client, restaurant, dish, qty=1, pay_online=True).data["id"]
        old = timezone.now() - timedelta(minutes=40)
        OrderPayment.objects.filter(order_id=oid).update(created_at=old, expires_at=old + timedelta(minutes=31))
        data = as_admin.get(f"{BASE}admin/").data
        assert [p["status_display"] for p in data["payments"]] == ["Abandonné par le client"]

    def test_stripe_notifications_update_the_subscription(self, api_client, owner, as_client, as_admin, restaurant, dish, stripe, plan):
        sub = self._subscribed(owner, restaurant, stripe, plan)
        stripe.subscriptions[sub["id"]]["status"] = "past_due"
        failed = {"type": "invoice.payment_failed", "data": {"object": {"id": "in_1", "customer": "cus_1"}}}
        assert webhook(api_client, failed).data["result"] == "ok"
        local = Subscription.objects.get(restaurant=restaurant)
        assert local.status == Subscription.PAST_DUE and local.lapsed_at is not None and not local.is_current()
        stripe.subscriptions[sub["id"]]["status"] = "active"
        assert webhook(api_client, {"type": "invoice.paid", "data": {"object": {"id": "in_2", "customer": "cus_1"}}}).data["result"] == "ok"
        local.refresh_from_db()
        assert local.is_current() and local.lapsed_at is None
        stripe.subscriptions[sub["id"]].update(status="canceled", ended_at=int(time.time()) - 5 * 86400)
        deleted = {"type": "customer.subscription.deleted", "data": {"object": {"id": sub["id"], "metadata": {"restaurant": str(restaurant.id)}}}}
        assert webhook(api_client, deleted).data["result"] == "ok"
        as_admin.patch(f"{BASE}admin/settings/", {"subscription_enforced": True, "grace_days": 3}, format="json")
        assert services.ordering_blocked(restaurant) and place(as_client, restaurant, dish).status_code == 400
        stranger = {"type": "customer.subscription.updated", "data": {"object": {"id": "sub_inconnu", "metadata": {"restaurant": "00000000-0000-4000-8000-000000000000"}}}}
        assert webhook(api_client, stranger).data["result"] == "ignored"

    def test_checkout_completed_notification_activates_without_the_browser(self, api_client, owner, restaurant, stripe, plan):
        url = owner.post(f"{BASE}subscription/checkout/", {"restaurant": str(restaurant.id), "plan": str(plan.id)}, format="json").data["url"]
        sub = stripe.subscribe(url.rsplit("/", 1)[1])
        event = {"type": "checkout.session.completed", "data": {"object": {"id": url.rsplit("/", 1)[1], "mode": "subscription",
                                                                         "subscription": sub["id"], "metadata": {"restaurant": str(restaurant.id)}}}}
        assert webhook(api_client, event).data["result"] == "ok"
        assert Subscription.objects.get(restaurant=restaurant).source == Subscription.STRIPE

    def test_period_end_is_read_from_both_api_shapes(self, restaurant, plan):
        sub = Subscription.objects.get(restaurant=restaurant)
        end = int(time.time()) + 86400
        services.apply_stripe_subscription(sub, {"id": "sub_a", "status": "active", "customer": {"id": "cus_9"}, "current_period_end": end, "metadata": {"plan": str(plan.id)}})
        assert int(sub.current_period_end.timestamp()) == end and sub.stripe_customer_id == "cus_9" and sub.plan == plan
        services.apply_stripe_subscription(sub, {"id": "sub_a", "status": "trialing", "customer": "cus_9", "items": {"data": [{"id": "si", "current_period_end": end + 60}]}})
        assert int(sub.current_period_end.timestamp()) == end + 60 and sub.status == Subscription.TRIALING and sub.plan == plan


# ── Back office de l'éditeur ──────────────────────────────────────────────────
@pytest.mark.django_db
class TestBackOffice:
    def test_overview_is_for_the_publisher(self, as_admin, owner, as_client, restaurant, account, api_client):
        assert owner.get(f"{BASE}admin/").status_code == 403 and as_client.get(f"{BASE}admin/").status_code == 403
        from rest_framework.test import APIClient
        assert APIClient().get(f"{BASE}admin/").status_code == 401
        data = as_admin.get(f"{BASE}admin/").data
        assert data["stripe"] == {"configured": True, "mode": "test", "webhook": True, "central": False, "central_ok": False, "central_error": ""}
        assert data["settings"] == {"card_payments_enabled": True, "subscription_enforced": False, "grace_days": 7, "trial_days": 30}
        assert [p["name"] for p in data["plans"]] == ["Essentiel", "Pro", "Premium"]
        row = next(r for r in data["restaurants"] if r["id"] == str(restaurant.id))
        assert row["subscription"]["status"] == "trialing" and row["payment_account"]["ready"] and row["customer_view"]["enabled"]

    def test_settings_validation(self, as_admin, db):
        assert as_admin.patch(f"{BASE}admin/settings/", {"grace_days": 400}, format="json").status_code == 400
        assert as_admin.patch(f"{BASE}admin/settings/", {"trial_days": "x"}, format="json").status_code == 400
        r = as_admin.patch(f"{BASE}admin/settings/", {"trial_days": 0, "grace_days": 0, "subscription_enforced": True}, format="json")
        assert r.data["settings"] == {"card_payments_enabled": True, "subscription_enforced": True, "grace_days": 0, "trial_days": 0}
        fresh = Restaurant.objects.create(owner=User.objects.create_user(email="n@test.com", password="pass1234", first_name="N", last_name="N", role=User.RESTAURATEUR),
                                          name="Nouveau", cuisine="x", address="x", phone="x")
        assert Subscription.objects.get(restaurant=fresh).status == Subscription.NONE          # plus d'essai offert

    def test_plans_are_managed_by_the_publisher(self, as_admin, owner, restaurant, db):
        assert owner.post(f"{BASE}admin/plans/", {"name": "X", "price": "10"}, format="json").status_code == 403
        r = as_admin.post(f"{BASE}admin/plans/", {"name": "Découverte", "price": "19,90", "features": "Une ligne\n\nUne autre", "sort_order": 0}, format="json")
        assert r.status_code == 201 and r.data["plans"][0]["name"] == "Découverte" and r.data["plans"][0]["price"] == "19.90"
        assert r.data["plans"][0]["features"] == ["Une ligne", "Une autre"]
        pid = r.data["plans"][0]["id"]
        for bad in ({"name": "", "price": "10"}, {"name": "A", "price": "abc"}, {"name": "A", "price": "0"}, {"name": "A", "price": "100000"}):
            assert as_admin.post(f"{BASE}admin/plans/", bad, format="json").status_code == 400
        r = as_admin.patch(f"{BASE}admin/plans/{pid}/", {"price": "24.00", "is_active": False}, format="json")
        assert r.data["plans"][0]["price"] == "24.00" and not r.data["plans"][0]["is_active"]
        assert pid not in [p["id"] for p in owner.get(BASE, {"restaurant": str(restaurant.id)}).data["plans"]]       # plus proposée
        Subscription.objects.filter(restaurant=restaurant).update(plan_id=pid)
        assert as_admin.delete(f"{BASE}admin/plans/{pid}/").status_code == 409
        Subscription.objects.filter(restaurant=restaurant).update(plan=None)
        assert as_admin.delete(f"{BASE}admin/plans/{pid}/").status_code == 200 and not Plan.objects.filter(pk=pid).exists()
        assert as_admin.patch(f"{BASE}admin/plans/00000000-0000-4000-8000-000000000000/", {"price": "5"}, format="json").status_code == 404

    def test_publisher_grants_suspends_and_cancels(self, as_admin, owner, restaurant, stripe, plan):
        url = f"{BASE}admin/restaurants/{restaurant.id}/subscription/"
        until = (timezone.localdate() + timedelta(days=90)).isoformat()
        r = as_admin.post(url, {"action": "grant", "plan": str(plan.id), "until": until, "note": "Payé par virement"}, format="json")
        s = r.data["restaurants"][0]["subscription"]
        assert s["status"] == "active" and s["source"] == "manual" and s["manual_until"].isoformat() == until and s["note"] == "Payé par virement"
        r = as_admin.post(url, {"action": "suspend", "note": "Impayé"}, format="json")
        assert not r.data["restaurants"][0]["subscription"]["is_current"]
        # Un abonnement par carte en cours est arrêté chez Stripe avant d'être remplacé par un accord manuel
        checkout = owner.post(f"{BASE}subscription/checkout/", {"restaurant": str(restaurant.id), "plan": str(plan.id)}, format="json").data["url"]
        sub = stripe.subscribe(checkout.rsplit("/", 1)[1])
        owner.post(f"{BASE}subscription/confirm/", {"restaurant": str(restaurant.id), "session_id": checkout.rsplit("/", 1)[1]}, format="json")
        r = as_admin.post(url, {"action": "grant"}, format="json")
        assert ("cancel_subscription", sub["id"]) in stripe.calls
        s = r.data["restaurants"][0]["subscription"]
        assert s["source"] == "manual" and s["is_current"] and s["manual_until"] is None and not s["managed_by_stripe"]
        assert as_admin.post(url, {"action": "sync"}, format="json").status_code == 200
        assert as_admin.post(url, {"action": "autre"}, format="json").status_code == 400
        assert as_admin.post(url, {"action": "grant", "until": "pas-une-date"}, format="json").status_code == 400
        assert owner.post(url, {"action": "grant"}, format="json").status_code == 403
        assert as_admin.post(f"{BASE}admin/restaurants/00000000-0000-4000-8000-000000000000/subscription/", {"action": "grant"}, format="json").status_code == 404

    def test_subscription_invoices_are_listed_for_the_publisher(self, as_admin, owner, as_client, restaurant, stripe, plan):
        url = f"{BASE}admin/invoices/"
        assert owner.get(url).status_code == 403 and as_client.get(url).status_code == 403
        assert as_admin.get(url).data == {"invoices": [], "paid_total": "0.00", "errors": []}           # personne n'a encore payé par carte
        assert not [c for c in stripe.calls if c[0] == "list_invoices"]                                 # et Stripe n'est pas interrogé pour rien
        checkout = owner.post(f"{BASE}subscription/checkout/", {"restaurant": str(restaurant.id), "plan": str(plan.id)}, format="json").data["url"]
        stripe.subscribe(checkout.rsplit("/", 1)[1])
        owner.post(f"{BASE}subscription/confirm/", {"restaurant": str(restaurant.id), "session_id": checkout.rsplit("/", 1)[1]}, format="json")
        stripe.invoices.append({"id": "in_open", "number": "PEG-0002", "status": "open", "created": int(time.time()) + 60, "customer": "cus_1", "total": 6900,
                                "amount_paid": 0, "amount_due": 6900, "currency": "eur", "url": "", "description": "Mois suivant"})
        data = as_admin.get(url).data
        assert data["paid_total"] == "69.00" and data["errors"] == [] and [i["number"] for i in data["invoices"]] == ["PEG-0002", "PEG-0001"]      # la plus récente d'abord
        paid = data["invoices"][1]
        assert paid["restaurant"] == "Test Burger" and paid["total"] == "69.00" and paid["paid"] == "69.00" and paid["status_display"] == "Payée"
        assert "offre Pro" in paid["description"] and paid["url"] == "https://invoice.stripe.test/i/1" and paid["created_at"] is not None
        assert data["invoices"][0]["status_display"] == "À payer" and data["invoices"][0]["paid"] == "0.00"
        stripe.down = True
        down = as_admin.get(url).data
        assert down["invoices"] == [] and len(down["errors"]) == 1 and "Test Burger" in down["errors"][0]

    def test_overview_lists_payments(self, as_admin, as_client, restaurant, dish, account, stripe):
        paid_order(as_client, stripe, restaurant, dish)
        left = place(as_client, restaurant, dish, qty=1, pay_online=True).data["id"]          # page de paiement quittée sans payer…
        place(as_client, restaurant, dish, qty=1, pay_online=True)                            # …puis le client repasse commande
        data = as_admin.get(f"{BASE}admin/").data
        assert sorted(p["status"] for p in data["payments"]) == ["cancelled", "paid", "pending"]
        labels = {p["status"]: p["status_display"] for p in data["payments"]}
        assert labels["cancelled"] == "Abandonné par le client" and labels["pending"] == "Paiement en cours"
        assert Order.objects.get(pk=left).payment_status == Order.PAY_ABANDONED               # fermée tout de suite, sans attendre l'expiration
        row = data["restaurants"][0]
        assert row["paid_orders"] == 1 and row["paid_total"] == "25.00"

    def test_instance_page_reports_stripe(self, as_admin, single_mode, account):
        services_block = as_admin.get("/api/v1/branding/instance/").data["services"]
        assert services_block["payments"] == {"configured": True, "mode": "test", "webhook": True, "central": False, "central_ok": False, "central_error": "", "account_ready": True, "paid_orders": 0}


# ── Passerelle ────────────────────────────────────────────────────────────────
class TestGateway:
    def test_mode_follows_the_key(self, settings):
        for key, expected in (("", ""), ("sk_test_abc", "test"), ("rk_test_abc", "test"), ("sk_live_abc", "live"), ("rk_live_abc", "live")):
            settings.STRIPE_SECRET_KEY = key
            assert gateway.mode() == expected and gateway.is_configured() == bool(key)

    def test_unconfigured_gateway_refuses(self, settings):
        settings.STRIPE_SECRET_KEY = ""
        with pytest.raises(gateway.StripeGatewayError) as e:
            gateway.Gateway()
        assert e.value.code == "not_configured"

    def test_local_base_address_only_in_debug(self, settings):
        settings.STRIPE_SECRET_KEY, settings.STRIPE_API_BASE, settings.DEBUG = "sk_test_x", "http://127.0.0.1:9", False
        with pytest.raises(gateway.StripeGatewayError):
            gateway.Gateway()
        settings.DEBUG = True
        assert gateway.Gateway().country == "BE"

    def test_event_signature(self, settings):
        settings.STRIPE_WEBHOOK_SECRET = WEBHOOK_SECRET
        body, header = signed({"id": "evt_1", "object": "event", "type": "account.updated", "data": {"object": {"id": "acct_1"}}})
        event = gateway.parse_event(body.encode(), header)
        assert event["type"] == "account.updated" and event["data"]["object"]["id"] == "acct_1"
        with pytest.raises(gateway.StripeGatewayError) as e:
            gateway.parse_event(body.encode() + b" ", header)
        assert e.value.code == "bad_signature"


# ── Forme réelle des appels, face au simulateur officiel de Stripe ────────────
@pytest.mark.skipif(not os.environ.get("STRIPE_MOCK_URL"), reason="STRIPE_MOCK_URL non défini (simulateur stripe-mock)")
class TestAgainstStripeMock:
    """stripe-mock valide chaque requête contre la description officielle de l'API : un paramètre mal nommé est refusé."""

    @pytest.fixture
    def gw(self, settings):
        settings.STRIPE_SECRET_KEY, settings.STRIPE_API_BASE, settings.DEBUG = "sk_test_123", os.environ["STRIPE_MOCK_URL"], True
        return gateway.Gateway()

    def test_connected_account_calls(self, gw):
        account = gw.create_account("resto@example.com", name="Burger House", url="https://resto.example.com")
        assert account["id"].startswith("acct_")
        assert gw.retrieve_account(account["id"])["object"] == "account"
        assert gw.account_link(account["id"], "https://resto.example.com/a", "https://resto.example.com/b")["url"]

    def test_order_payment_calls(self, gw):
        session = gw.create_order_session("acct_123", amount_cents=2500, currency="eur", title="Commande n° 4521 — Burger House", description="2× Burger",
                                          success_url="https://resto.example.com/?paiement=ok", cancel_url="https://resto.example.com/?paiement=annule",
                                          customer_email="client@example.com", expires_at=int(time.time()) + 1860,
                                          metadata={"order": "o-1", "order_number": "4521", "restaurant": "r-1"}, idempotency_key=f"test-{time.time()}")
        assert session["object"] == "checkout.session"
        assert gw.retrieve_session(session["id"], "acct_123")["object"] == "checkout.session"
        assert gw.expire_session(session["id"], "acct_123")["object"] == "checkout.session"
        assert gw.refund("pi_123", "acct_123", f"refund-{time.time()}")["object"] == "refund"

    def test_subscription_calls(self, gw):
        session = gw.create_subscription_session(amount_cents=6900, currency="eur", product_name="Abonnement PickEatGo — offre Pro (Burger House)",
                                                 success_url="https://resto.example.com/dashboard?abonnement=ok&session_id={CHECKOUT_SESSION_ID}",
                                                 cancel_url="https://resto.example.com/dashboard?abonnement=annule", customer_id="",
                                                 customer_email="resto@example.com", metadata={"restaurant": "r-1", "plan": "p-1"})
        assert session["object"] == "checkout.session"
        gw.create_subscription_session(amount_cents=6900, currency="eur", product_name="Abonnement", success_url="https://resto.example.com/ok",
                                       cancel_url="https://resto.example.com/ko", customer_id="cus_123", customer_email="", metadata={"restaurant": "r-1", "plan": "p-1"})
        sub = gw.retrieve_subscription("sub_123")
        assert sub["object"] == "subscription" and isinstance(gw.list_subscriptions("cus_123"), list)
        item = sub["items"]["data"][0]
        price = gw.create_monthly_price(amount_cents=11900, currency="eur", product_name="Abonnement PickEatGo — offre Premium (Burger House)",
                                        metadata={"restaurant": "r-1", "plan": "p-2"})
        assert price["object"] == "price"
        assert gw.change_subscription_price("sub_123", item["id"], price["id"], metadata={"restaurant": "r-1", "plan": "p-2"})["object"] == "subscription"
        assert gw.set_cancel_at_period_end("sub_123", True)["object"] == "subscription"
        assert gw.cancel_subscription("sub_123")["object"] == "subscription"
        assert gw.portal_session("cus_123", "https://resto.example.com/dashboard")["url"]
