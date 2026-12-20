"""
billing/gateway.py — seul module qui parle à Stripe (bibliothèque officielle `stripe`).

Deux contextes :
  - le compte de l'éditeur (« plateforme ») : abonnements des restaurants, création des comptes connectés ;
  - le compte connecté d'un restaurant (en-tête Stripe-Account) : paiements des commandes, remboursements.

Documentation suivie :
  - https://docs.stripe.com/connect/direct-charges (paiements créés sur le compte connecté, page hébergée Checkout)
  - https://docs.stripe.com/connect/migrate-to-controller-properties (compte avec tableau de bord Stripe complet)
  - https://docs.stripe.com/webhooks (signature des notifications)

Deux façons d'atteindre Stripe, choisies par les réglages de l'instance :
  - directe (STRIPE_SECRET_KEY) : l'instance détient la clé de l'éditeur et appelle Stripe elle-même ;
  - par le service de paiement central (PAYMENT_HUB_URL + PAYMENT_HUB_TOKEN) : l'instance ne détient aucune clé Stripe.
    Elle demande chaque opération au service central (apps.payhub), qui vérifie qu'elle porte bien sur son restaurant,
    appelle Stripe, et lui transmet les notifications. Les mêmes méthodes existent dans les deux cas.

Ce module ne connaît ni la base ni les commandes : il rend des dictionnaires et lève StripeGatewayError.
"""
import inspect

import requests
import stripe
from django.conf import settings
from django.core.cache import cache

HUB_TIMEOUT = (10, 50)          # connexion, réponse : un service central endormi met jusqu'à une minute à se réveiller
HUB_STATUS_CACHE = 300          # secondes


class StripeGatewayError(Exception):
    """Stripe a refusé ou n'a pas répondu. `code` reprend le code d'erreur de Stripe quand il existe."""

    def __init__(self, message, code="", status=None):
        super().__init__(message)
        self.code = code
        self.status = status


def config():
    secrets = [s.strip() for s in (getattr(settings, "STRIPE_WEBHOOK_SECRET", "") or "").split(",") if s.strip()]
    return {
        "secret_key": (getattr(settings, "STRIPE_SECRET_KEY", "") or "").strip(),
        "webhook_secrets": secrets,
        "country": (getattr(settings, "STRIPE_COUNTRY", "") or "BE").strip().upper(),
        "api_base": (getattr(settings, "STRIPE_API_BASE", "") or "").strip().rstrip("/"),
        "hub_url": (getattr(settings, "PAYMENT_HUB_URL", "") or "").strip().rstrip("/"),
        "hub_token": (getattr(settings, "PAYMENT_HUB_TOKEN", "") or "").strip(),
    }


def uses_hub():
    """L'instance passe par le service de paiement central (prioritaire sur une clé Stripe locale)."""
    c = config()
    return bool(c["hub_url"] and c["hub_token"])


def is_configured():
    return uses_hub() or bool(config()["secret_key"])


def key_mode(key):
    if not key:
        return ""
    return "live" if key.startswith(("sk_live_", "rk_live_")) else "test"


def mode():
    """« live » : argent réel. « test » : cartes de test de Stripe. « » : non configuré ou service central injoignable."""
    if uses_hub():
        return hub_status().get("mode", "")
    return key_mode(config()["secret_key"])


def hub_status(refresh=False):
    """État du service central vu par cette instance : {ok, mode, webhook, instance}. Gardé cinq minutes en mémoire."""
    c = config()
    if not uses_hub():
        return {"ok": False}
    key = f"payhub-status:{c['hub_url']}"
    status = None if refresh else cache.get(key)
    if status is None:
        try:
            resp = requests.post(f"{c['hub_url']}/api/v1/hub/status/", headers={"Authorization": f"Bearer {c['hub_token']}"}, timeout=(4, 10))
            body = resp.json() if resp.status_code == 200 else {}
            status = {"ok": resp.status_code == 200, "mode": body.get("mode", ""), "webhook": bool(body.get("webhook")),
                      "instance": body.get("instance", ""), "http": resp.status_code}
        except (requests.RequestException, ValueError):
            status = {"ok": False, "mode": "", "webhook": False, "instance": "", "http": 0}
        cache.set(key, status, HUB_STATUS_CACHE if status["ok"] else 30)
    return status


def _plain(obj):
    return obj.to_dict() if hasattr(obj, "to_dict") else obj


class Gateway:
    def __init__(self):
        c = config()
        if not c["secret_key"]:
            raise StripeGatewayError("Stripe n'est pas configuré sur cette application.", code="not_configured")
        kwargs = {"max_network_retries": 2}
        if c["api_base"]:
            if not (settings.DEBUG or c["api_base"].startswith("https://")):
                raise StripeGatewayError("STRIPE_API_BASE doit être en https.", code="not_configured")
            kwargs["base_addresses"] = {"api": c["api_base"]}       # faux Stripe des essais locaux
        self.client = stripe.StripeClient(c["secret_key"], **kwargs)
        self.country = c["country"]

    @staticmethod
    def _call(fn, *args, **kwargs):
        try:
            return _plain(fn(*args, **kwargs))
        except stripe.StripeError as exc:
            raise StripeGatewayError(getattr(exc, "user_message", None) or str(exc) or "Stripe a refusé la demande.",
                                     code=getattr(exc, "code", "") or "", status=getattr(exc, "http_status", None))

    @staticmethod
    def _on(account_id):
        return {"stripe_account": account_id} if account_id else {}

    # ── Comptes connectés (restaurants) ──
    def create_account(self, email, name="", url="", metadata=None):
        """Compte avec tableau de bord Stripe complet : Stripe vérifie l'identité, le restaurant paie ses frais et porte ses litiges."""
        params = {
            "country": self.country, "email": email,
            "controller": {"stripe_dashboard": {"type": "full"}, "fees": {"payer": "account"},
                           "losses": {"payments": "stripe"}, "requirement_collection": "stripe"},
        }
        profile = {k: v for k, v in (("name", name[:100]), ("url", url)) if v}
        if profile:
            params["business_profile"] = profile
        if metadata:
            params["metadata"] = metadata          # le service central y note l'instance propriétaire du compte
        return self._call(self.client.v1.accounts.create, params)

    def retrieve_account(self, account_id):
        return self._call(self.client.v1.accounts.retrieve, account_id)

    def account_link(self, account_id, refresh_url, return_url):
        return self._call(self.client.v1.account_links.create, {
            "account": account_id, "refresh_url": refresh_url, "return_url": return_url, "type": "account_onboarding"})

    # ── Paiement d'une commande (sur le compte du restaurant) ──
    def create_order_session(self, account_id, *, amount_cents, currency, title, description, success_url, cancel_url,
                             customer_email, expires_at, metadata, idempotency_key):
        line = {"quantity": 1, "price_data": {"currency": currency, "unit_amount": amount_cents,
                                              "product_data": {"name": title[:250]}}}
        if description:
            line["price_data"]["product_data"]["description"] = description[:500]
        params = {
            "mode": "payment", "line_items": [line], "success_url": success_url, "cancel_url": cancel_url,
            "expires_at": expires_at, "client_reference_id": metadata.get("order", ""), "metadata": metadata,
            "payment_intent_data": {"metadata": metadata, "description": title[:250]},
        }
        if customer_email:
            params["customer_email"] = customer_email
        return self._call(self.client.v1.checkout.sessions.create, params,
                          {**self._on(account_id), "idempotency_key": idempotency_key})

    def retrieve_session(self, session_id, account_id=None):
        return self._call(self.client.v1.checkout.sessions.retrieve, session_id, None, self._on(account_id))

    def expire_session(self, session_id, account_id=None):
        return self._call(self.client.v1.checkout.sessions.expire, session_id, None, self._on(account_id))

    def refund(self, payment_intent_id, account_id, idempotency_key):
        return self._call(self.client.v1.refunds.create, {"payment_intent": payment_intent_id, "reason": "requested_by_customer"},
                          {**self._on(account_id), "idempotency_key": idempotency_key})

    # ── Abonnement d'un restaurant (sur le compte de l'éditeur) ──
    def create_subscription_session(self, *, amount_cents, currency, product_name, success_url, cancel_url,
                                    customer_id, customer_email, metadata):
        params = {
            "mode": "subscription", "success_url": success_url, "cancel_url": cancel_url,
            "line_items": [{"quantity": 1, "price_data": {"currency": currency, "unit_amount": amount_cents,
                                                          "recurring": {"interval": "month"},
                                                          "product_data": {"name": product_name[:250]}}}],
            "client_reference_id": metadata.get("restaurant", ""), "metadata": metadata,
            "subscription_data": {"metadata": metadata},
        }
        if customer_id:
            params["customer"] = customer_id
        elif customer_email:
            params["customer_email"] = customer_email
        return self._call(self.client.v1.checkout.sessions.create, params)

    def retrieve_subscription(self, subscription_id):
        return self._call(self.client.v1.subscriptions.retrieve, subscription_id)

    def list_subscriptions(self, customer_id):
        return self._call(self.client.v1.subscriptions.list, {"customer": customer_id, "status": "all", "limit": 5}).get("data", [])

    def create_monthly_price(self, *, amount_cents, currency, product_name, metadata):
        """Prix mensuel et son produit, créés explicitement : ils sont actifs et réutilisables par un abonnement existant."""
        return self._call(self.client.v1.prices.create, {
            "currency": currency, "unit_amount": amount_cents, "recurring": {"interval": "month"},
            "product_data": {"name": product_name[:250], "metadata": metadata}, "metadata": metadata})

    def change_subscription_price(self, subscription_id, item_id, price_id, *, metadata):
        """Remplace le prix de la ligne de l'abonnement ; Stripe calcule le prorata sur la prochaine facture."""
        return self._call(self.client.v1.subscriptions.update, subscription_id, {
            "items": [{"id": item_id, "price": price_id}], "proration_behavior": "create_prorations", "metadata": metadata})

    def set_cancel_at_period_end(self, subscription_id, cancel):
        return self._call(self.client.v1.subscriptions.update, subscription_id, {"cancel_at_period_end": bool(cancel)})

    def cancel_subscription(self, subscription_id):
        return self._call(self.client.v1.subscriptions.cancel, subscription_id)

    def list_invoices(self, customer_id, limit=12):
        """Dernières factures d'abonnement d'un client de l'éditeur, réduites à ce que le back office affiche."""
        data = self._call(self.client.v1.invoices.list, {"customer": customer_id, "limit": int(limit)}).get("data", [])
        out = []
        for inv in data:
            lines = ((inv.get("lines") or {}).get("data")) or []
            url = inv.get("hosted_invoice_url") or ""
            out.append({"id": inv.get("id"), "number": inv.get("number") or "", "status": inv.get("status") or "", "created": inv.get("created"),
                        "total": inv.get("total") or 0, "amount_paid": inv.get("amount_paid") or 0, "amount_due": inv.get("amount_due") or 0,
                        "currency": inv.get("currency") or "eur", "url": url if url.startswith("https://") else "",
                        "description": (lines[0].get("description") or "") if lines else ""})
        return out

    def portal_session(self, customer_id, return_url):
        return self._call(self.client.v1.billing_portal.sessions.create, {"customer": customer_id, "return_url": return_url})


# Opérations qu'une instance peut demander au service central : exactement les méthodes publiques de Gateway.
REMOTE_METHODS = tuple(name for name, fn in vars(Gateway).items() if callable(fn) and not name.startswith("_"))


class RemoteGateway:
    """
    Mêmes méthodes que Gateway, exécutées par le service de paiement central. L'instance s'identifie par son jeton ;
    le service central refuse toute opération sur un compte, une page de paiement ou un abonnement d'une autre instance.
    """

    def __init__(self, session=None):
        c = config()
        if not uses_hub():
            raise StripeGatewayError("Le service de paiement central n'est pas configuré.", code="not_configured")
        if not (settings.DEBUG or c["hub_url"].startswith("https://")):
            raise StripeGatewayError("PAYMENT_HUB_URL doit être en https.", code="not_configured")
        self.url, self.token = f"{c['hub_url']}/api/v1/hub/call/", c["hub_token"]
        self.session = session or requests

    def __getattr__(self, name):
        if name not in REMOTE_METHODS:
            raise AttributeError(name)
        signature = inspect.signature(getattr(Gateway, name))

        def call(*args, **kwargs):
            bound = signature.bind(None, *args, **kwargs)          # mêmes arguments que la méthode directe
            bound.apply_defaults()
            params = {k: v for k, v in bound.arguments.items() if k != "self"}
            return self._remote(name, params)
        return call

    def _remote(self, method, params):
        try:
            resp = self.session.post(self.url, json={"method": method, "params": params},
                                     headers={"Authorization": f"Bearer {self.token}"}, timeout=HUB_TIMEOUT)
        except requests.RequestException as exc:
            raise StripeGatewayError(f"Service de paiement central injoignable ({type(exc).__name__}).", code="hub_unreachable")
        try:
            body = resp.json()
        except ValueError:
            body = None
        if resp.status_code == 200 and isinstance(body, dict) and body.get("ok"):
            return body.get("result")
        error = (body or {}).get("error") if isinstance(body, dict) else None
        if isinstance(error, dict):                                 # refus de Stripe ou du service central, transmis tel quel
            raise StripeGatewayError(error.get("message") or "Demande refusée.", code=error.get("code") or "", status=error.get("status"))
        raise StripeGatewayError(f"Le service de paiement central a répondu {resp.status_code}.", code="hub_error",
                                 status=resp.status_code if resp.status_code in (401, 403) else None)


def get_gateway():
    """Point d'entrée unique (remplacé par un faux dans les tests) : service central s'il est configuré, sinon Stripe en direct."""
    return RemoteGateway() if uses_hub() else Gateway()


def direct_gateway():
    """Stripe en direct, avec la clé locale : c'est ce qu'utilise le service central lui-même."""
    return Gateway()


def sign_payload(payload, secret, at=None):
    """En-tête de signature au format de Stripe (HMAC-SHA256 de « horodatage.corps ») : le service central signe ainsi ce qu'il transmet."""
    import hashlib
    import hmac
    import time
    ts = int(at or time.time())
    body = payload.decode() if isinstance(payload, (bytes, bytearray)) else payload
    return f"t={ts},v1={hmac.new(secret.encode(), f'{ts}.{body}'.encode(), hashlib.sha256).hexdigest()}"


def parse_stripe_event(payload, signature):
    """Notification reçue directement de Stripe (service central, ou instance en accès direct)."""
    return _verify(payload, signature, config()["webhook_secrets"])


def parse_event(payload, signature):
    """
    Notification reçue par une instance : signée par Stripe (accès direct) ou par le service central avec le jeton de
    l'instance. Rend l'événement (dict).
    """
    c = config()
    return _verify(payload, signature, ([c["hub_token"]] if uses_hub() else []) + c["webhook_secrets"])


def _verify(payload, signature, secrets):
    if not secrets:
        raise StripeGatewayError("Aucun secret de notification Stripe n'est configuré (STRIPE_WEBHOOK_SECRET).", code="not_configured")
    last = None
    for secret in secrets:
        try:
            return _plain(stripe.Webhook.construct_event(payload, signature, secret))
        except (stripe.SignatureVerificationError, ValueError) as exc:
            last = exc
    raise StripeGatewayError(f"Signature de notification invalide ({type(last).__name__}).", code="bad_signature")
