"""
billing/webhooks.py — notifications de Stripe (POST /api/v1/billing/webhook/).

Stripe signe chaque notification ; la signature est vérifiée sur le corps brut avant toute lecture. Une notification
ne fait foi de rien : elle déclenche une relecture de l'objet chez Stripe (voir services.py), ce qui rend le traitement
sans effet s'il est rejoué. Les événements d'un compte connecté qui n'est pas celui de cette instance sont ignorés
(plusieurs instances partagent le même compte Stripe de l'éditeur).
"""
import logging

from . import services
from .models import OrderPayment, PaymentAccount, Subscription

log = logging.getLogger("billing")


def handle(event):
    """Traite un événement vérifié. Rend un mot pour le journal : « ok », « ignored »…"""
    kind = event.get("type", "")
    obj = ((event.get("data") or {}).get("object")) or {}
    account_id = event.get("account") or ""

    if kind.startswith("checkout.session."):
        if obj.get("mode") == "subscription":
            return _subscription_event((obj.get("metadata") or {}).get("restaurant"), obj.get("subscription"))
        payment = OrderPayment.objects.filter(session_id=obj.get("id") or "").first()
        if payment is None or (account_id and payment.stripe_account_id != account_id):
            return "ignored"
        if kind in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
            return services.confirm_order_payment(payment)
        if kind in ("checkout.session.expired", "checkout.session.async_payment_failed"):
            return services.abandon_order_payment(payment.order)
        return "ignored"

    if kind == "charge.refunded":
        return "ok" if obj.get("refunded") and services.mark_refunded_from_stripe(obj.get("payment_intent") or "", account_id) else "ignored"

    if kind == "account.updated":
        account = PaymentAccount.objects.filter(stripe_account_id=obj.get("id") or account_id).first()
        if account is None:
            return "ignored"
        services.apply_account(account, obj)
        return "ok"

    if kind.startswith("customer.subscription."):
        return _subscription_event((obj.get("metadata") or {}).get("restaurant"), obj.get("id"))

    if kind in ("invoice.paid", "invoice.payment_failed", "invoice.payment_succeeded"):
        customer = obj.get("customer")
        sub = Subscription.objects.filter(stripe_customer_id=customer).select_related("restaurant").first() if customer else None
        if sub is None:
            return "ignored"
        services.sync_subscription(sub.restaurant)
        return "ok"

    return "ignored"


def _subscription_event(restaurant_id, subscription_id):
    from apps.restaurants.models import Restaurant
    from apps.tenant.context import is_tenant_restaurant
    subscription_id = subscription_id.get("id") if isinstance(subscription_id, dict) else subscription_id
    sub = Subscription.objects.filter(stripe_subscription_id=subscription_id).select_related("restaurant").first() if subscription_id else None
    restaurant = sub.restaurant if sub else None
    if restaurant is None and restaurant_id:
        try:
            restaurant = Restaurant.objects.filter(pk=restaurant_id).first()
        except (ValueError, TypeError, Exception):
            restaurant = None
    if restaurant is None or not is_tenant_restaurant(restaurant) or not subscription_id:
        return "ignored"
    services.sync_subscription(restaurant, subscription_id=subscription_id)
    return "ok"
