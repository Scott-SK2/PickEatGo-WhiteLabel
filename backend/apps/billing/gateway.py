"""
billing/gateway.py — seul module qui parle à Stripe (bibliothèque officielle `stripe`).

Deux contextes :
  - le compte de l'éditeur (« plateforme ») : abonnements des restaurants, création des comptes connectés ;
  - le compte connecté d'un restaurant (en-tête Stripe-Account) : paiements des commandes, remboursements.

Documentation suivie :
  - https://docs.stripe.com/connect/direct-charges (paiements créés sur le compte connecté, page hébergée Checkout)
  - https://docs.stripe.com/connect/migrate-to-controller-properties (compte avec tableau de bord Stripe complet)
  - https://docs.stripe.com/webhooks (signature des notifications)

Ce module ne connaît ni la base ni les commandes : il rend des dictionnaires et lève StripeGatewayError.
"""
import stripe
from django.conf import settings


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
    }


def is_configured():
    return bool(config()["secret_key"])


def mode():
    """« live » : argent réel. « test » : cartes de test de Stripe. « » : non configuré."""
    key = config()["secret_key"]
    if not key:
        return ""
    return "live" if key.startswith(("sk_live_", "rk_live_")) else "test"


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
    def create_account(self, email, name="", url=""):
        """Compte avec tableau de bord Stripe complet : Stripe vérifie l'identité, le restaurant paie ses frais et porte ses litiges."""
        params = {
            "country": self.country, "email": email,
            "controller": {"stripe_dashboard": {"type": "full"}, "fees": {"payer": "account"},
                           "losses": {"payments": "stripe"}, "requirement_collection": "stripe"},
        }
        profile = {k: v for k, v in (("name", name[:100]), ("url", url)) if v}
        if profile:
            params["business_profile"] = profile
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

    def portal_session(self, customer_id, return_url):
        return self._call(self.client.v1.billing_portal.sessions.create, {"customer": customer_id, "return_url": return_url})


def get_gateway():
    """Point d'entrée unique (remplacé par un faux dans les tests)."""
    return Gateway()


def parse_event(payload, signature):
    """Vérifie la signature d'une notification Stripe avec chacun des secrets configurés ; rend l'événement (dict)."""
    secrets = config()["webhook_secrets"]
    if not secrets:
        raise StripeGatewayError("Aucun secret de notification Stripe n'est configuré (STRIPE_WEBHOOK_SECRET).", code="not_configured")
    last = None
    for secret in secrets:
        try:
            return _plain(stripe.Webhook.construct_event(payload, signature, secret))
        except (stripe.SignatureVerificationError, ValueError) as exc:
            last = exc
    raise StripeGatewayError(f"Signature de notification invalide ({type(last).__name__}).", code="bad_signature")
