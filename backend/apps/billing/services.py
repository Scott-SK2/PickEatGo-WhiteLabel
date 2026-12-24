"""
billing/services.py — règles métier des paiements et des abonnements.

Paiement d'une commande (argent du client vers le restaurant) :
    start_order_payment   crée la page de paiement Stripe sur le compte du restaurant
    confirm_order_payment vérifie auprès de Stripe et, si c'est payé, transmet la commande au restaurant
    abandon_order_payment ferme la page de paiement (le client renonce, ou le délai est dépassé)
    refund_order          rembourse intégralement une commande payée (annulation)
    reconcile_stale_payments  filet de sécurité quand une notification de Stripe s'est perdue

Abonnement (argent du restaurant vers l'éditeur) :
    subscription_state, ordering_blocked, start_subscription_checkout, sync_subscription, change_plan,
    set_cancel_at_period_end, grant_manual, suspend, cancel_now

Stripe est la référence : chaque changement d'état se fait après lecture de l'objet chez Stripe, jamais sur la seule
foi d'un retour de navigateur.
"""
import logging
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import gateway
from .gateway import StripeGatewayError
from .models import BillingSettings, OrderPayment, PaymentAccount, Plan, Subscription

log = logging.getLogger("billing")

CURRENCY = "eur"
MIN_ONLINE_AMOUNT = Decimal("0.50")        # Stripe refuse les paiements plus petits
SESSION_MINUTES = 31                       # durée de vie de la page de paiement (Stripe impose 30 min au minimum)
STALE_AFTER = timedelta(minutes=2)         # au-delà, on revérifie chez Stripe sans attendre sa notification


class BillingError(Exception):
    """Erreur à montrer telle quelle à l'utilisateur."""


def _frontend():
    return settings.FRONTEND_URL.rstrip("/")


def _cents(amount):
    return int((Decimal(amount) * 100).quantize(Decimal("1")))


def _dt(epoch):
    return datetime.fromtimestamp(int(epoch), tz=dt_timezone.utc) if epoch else None


# ═══ Compte de paiement du restaurant ════════════════════════════════════════
def online_payment_state(restaurant):
    """Ce que voit le client : le paiement par carte est-il proposé, est-il obligatoire ?"""
    off = {"enabled": False, "required": False}
    if not gateway.is_configured() or not BillingSettings.load().card_payments_enabled:
        return off
    account = PaymentAccount.objects.filter(restaurant=restaurant).first()
    if account is None or not account.ready or not account.online_enabled:
        return off
    return {"enabled": True, "required": account.online_required}


def apply_account(account, data):
    """Recopie l'état du compte lu chez Stripe."""
    req = data.get("requirements") or {}
    account.charges_enabled = bool(data.get("charges_enabled"))
    account.payouts_enabled = bool(data.get("payouts_enabled"))
    account.details_submitted = bool(data.get("details_submitted"))
    account.requirements_due = bool(req.get("currently_due") or req.get("past_due") or req.get("disabled_reason"))
    account.save(update_fields=["charges_enabled", "payouts_enabled", "details_submitted", "requirements_due", "updated_at"])
    return account


def refresh_account(account, gw=None):
    try:
        return apply_account(account, (gw or gateway.get_gateway()).retrieve_account(account.stripe_account_id))
    except StripeGatewayError as exc:
        log.warning("Paiements : compte %s illisible chez Stripe : %s", account.stripe_account_id, exc)
        raise BillingError("Stripe ne répond pas pour le moment. Réessayez dans quelques minutes.")


def onboarding_link(restaurant, gw=None):
    """Crée le compte Stripe du restaurant s'il n'existe pas, puis rend le lien du formulaire de Stripe."""
    if not BillingSettings.load().card_payments_enabled:
        raise BillingError("Le paiement par carte n'est pas activé sur cette application.")
    try:
        gw = gw or gateway.get_gateway()
        account = PaymentAccount.objects.filter(restaurant=restaurant).first()
        if account is None:
            created = gw.create_account(restaurant.owner.email, name=restaurant.name, url=_frontend() if _frontend().startswith("https://") else "")
            account = PaymentAccount.objects.create(restaurant=restaurant, stripe_account_id=created["id"])
            apply_account(account, created)
        back = f"{_frontend()}/dashboard?stripe="
        return gw.account_link(account.stripe_account_id, refresh_url=back + "reprendre", return_url=back + "retour")["url"]
    except StripeGatewayError as exc:
        log.warning("Paiements : ouverture du compte Stripe impossible pour %s : %s", restaurant.pk, exc)
        raise BillingError(_explain(exc, "Stripe n'a pas pu ouvrir le formulaire d'inscription."))


def _explain(exc, fallback):
    if exc.code == "not_configured":
        return "Le paiement par carte n'est pas activé sur cette application."
    if exc.code in ("hub_unreachable", "hub_error"):
        return f"{fallback} Le service de paiement ne répond pas pour le moment. Réessayez dans une minute."
    if exc.status in (401, 403):
        return "L'accès au service de paiement est refusé (clé ou jeton de l'application). Prévenez l'éditeur de l'application."
    if exc.status and 400 <= exc.status < 500:          # Stripe a compris la demande et la refuse : réessayer n'y changera rien
        return f"{fallback} Stripe a refusé la demande{f' (référence : {exc.code})' if exc.code else ''}. Prévenez l'éditeur de l'application."
    return f"{fallback} Réessayez dans quelques minutes."


# ═══ Paiement d'une commande ═════════════════════════════════════════════════
def start_order_payment(order, gw=None):
    """Crée la page de paiement de la commande sur le compte Stripe du restaurant ; rend son adresse."""
    account = PaymentAccount.objects.filter(restaurant=order.restaurant).first()
    if account is None or not account.ready:
        raise BillingError("Le paiement par carte n'est pas disponible pour ce restaurant.")
    items = ", ".join(f"{i.qty}× {i.name}" for i in order.items.all())
    back = f"{_frontend()}/?commande={order.pk}&paiement="
    expires = timezone.now() + timedelta(minutes=SESSION_MINUTES)
    try:
        session = (gw or gateway.get_gateway()).create_order_session(
            account.stripe_account_id, amount_cents=_cents(order.total_price), currency=CURRENCY,
            title=f"Commande n° {order.number} — {order.restaurant.name}", description=items,
            success_url=back + "ok", cancel_url=back + "annule",
            customer_email=getattr(order.client, "email", "") or "", expires_at=int(expires.timestamp()),
            metadata={"order": str(order.pk), "order_number": order.number, "restaurant": str(order.restaurant_id)},
            idempotency_key=f"order-{order.pk}")
    except StripeGatewayError as exc:
        log.warning("Paiements : page de paiement refusée pour la commande %s : %s", order.number, exc)
        raise BillingError(_explain(exc, "Le paiement par carte est momentanément indisponible."))
    if not session.get("url"):
        raise BillingError("Le paiement par carte est momentanément indisponible. Réessayez dans quelques minutes.")
    OrderPayment.objects.update_or_create(order=order, defaults={
        "restaurant": order.restaurant, "stripe_account_id": account.stripe_account_id, "session_id": session["id"],
        "payment_intent_id": session.get("payment_intent") or "", "checkout_url": session["url"],
        "amount": order.total_price, "currency": CURRENCY, "status": OrderPayment.PENDING,
        "livemode": bool(session.get("livemode")), "expires_at": _dt(session.get("expires_at")) or expires})
    return session["url"]


def _finalize_paid(payment_id, session):
    """Paiement reçu : la commande devient une commande normale et est annoncée au restaurant. Sans effet si déjà fait."""
    from apps.orders.models import Order
    from apps.orders import notify
    with transaction.atomic():
        payment = OrderPayment.objects.select_for_update().select_related("order").get(pk=payment_id)
        order = Order.objects.select_for_update().get(pk=payment.order_id)
        if payment.status != OrderPayment.PENDING:
            return payment, False
        payment.status, payment.paid_at = OrderPayment.PAID, timezone.now()
        payment.payment_intent_id = session.get("payment_intent") or payment.payment_intent_id
        payment.save(update_fields=["status", "paid_at", "payment_intent_id"])
        if order.status == Order.CANCELLED:
            return payment, "late"                       # payé après l'abandon : à rembourser, hors de la transaction
        order.payment_status, order.payment_method = Order.PAY_PAID, Order.PAY_ONLINE
        order.save(update_fields=["payment_status", "payment_method", "updated_at"])
    order = Order.objects.select_related("client", "restaurant__owner").prefetch_related("items__menu_item").get(pk=order.pk)
    notify.announce_new_order(order)
    return payment, True


def _finalize_unpaid(payment_id):
    """Paiement abandonné ou expiré : la commande est annulée, le stock et le code promo sont rendus."""
    from apps.orders.models import Order
    from apps.orders import notify
    with transaction.atomic():
        payment = OrderPayment.objects.select_for_update().get(pk=payment_id)
        if payment.status != OrderPayment.PENDING:
            return False
        payment.status = OrderPayment.CANCELLED
        payment.save(update_fields=["status"])
        order = Order.objects.select_for_update().prefetch_related("items__menu_item").get(pk=payment.order_id)
        if order.status != Order.CANCELLED:
            notify.cancel_order(order, user=order.client)
        order.payment_status = Order.PAY_ABANDONED
        order.save(update_fields=["payment_status"])
    return True


def _session_paid(session):
    return session.get("payment_status") in ("paid", "no_payment_required")


def confirm_order_payment(payment, gw=None):
    """
    Lit la page de paiement chez Stripe et met la commande à jour. Rend « paid », « pending » ou « cancelled ».
    Appelé au retour du client, par la notification de Stripe et par le rattrapage : sans effet s'il n'y a rien de neuf.
    """
    if payment.status == OrderPayment.PAID:
        return "paid"
    if payment.status in (OrderPayment.CANCELLED, OrderPayment.REFUNDED):
        return "cancelled"
    try:
        session = (gw or gateway.get_gateway()).retrieve_session(payment.session_id, payment.stripe_account_id)
    except StripeGatewayError as exc:
        log.warning("Paiements : page %s illisible chez Stripe : %s", payment.session_id, exc)
        raise BillingError("Stripe ne répond pas pour le moment. Votre paiement, s'il a eu lieu, sera pris en compte automatiquement.")
    if _session_paid(session):
        payment, done = _finalize_paid(payment.pk, session)
        if done == "late":
            _refund_late(payment, gw)
            return "cancelled"
        return "paid"
    if session.get("status") == "expired":
        _finalize_unpaid(payment.pk)
        return "cancelled"
    return "pending"                                    # page encore ouverte, ou moyen de paiement à confirmation différée


def _refund_late(payment, gw=None):
    try:
        refund = (gw or gateway.get_gateway()).refund(payment.payment_intent_id, payment.stripe_account_id, f"late-{payment.pk}")
        OrderPayment.objects.filter(pk=payment.pk).update(status=OrderPayment.REFUNDED, refunded_at=timezone.now(), refund_id=refund.get("id", ""))
    except StripeGatewayError as exc:
        log.error("Paiements : commande %s payée après son annulation et remboursement impossible : %s", payment.order_id, exc)


def abandon_order_payment(order, gw=None):
    """Le client renonce : la page de paiement est fermée chez Stripe, puis la commande annulée. Si c'est déjà payé, on le garde."""
    payment = OrderPayment.objects.filter(order=order).first()
    if payment is None or payment.status != OrderPayment.PENDING:
        return "paid" if payment and payment.status == OrderPayment.PAID else "cancelled"
    gw = gw or gateway.get_gateway()
    try:
        session = gw.retrieve_session(payment.session_id, payment.stripe_account_id)
        if _session_paid(session):                      # il a payé juste avant de revenir : la commande est valable
            _finalize_paid(payment.pk, session)
            return "paid"
        if session.get("status") == "open":
            gw.expire_session(payment.session_id, payment.stripe_account_id)
    except StripeGatewayError as exc:
        log.warning("Paiements : fermeture de la page %s impossible : %s", payment.session_id, exc)
        raise BillingError("Stripe ne répond pas pour le moment. Réessayez dans quelques minutes.")
    _finalize_unpaid(payment.pk)
    return "cancelled"


def abandon_previous_payments(order, gw=None):
    """
    Le client repasse commande dans le même restaurant alors qu'une page de paiement est restée ouverte : il l'a quittée.
    On la ferme tout de suite (Stripe est relu d'abord : un paiement abouti reste valable) plutôt que d'attendre son expiration.
    """
    if not order.client_id:
        return 0
    stale = OrderPayment.objects.filter(status=OrderPayment.PENDING, restaurant=order.restaurant, order__client_id=order.client_id) \
        .exclude(order=order).select_related("order")[:3]
    done = 0
    for payment in stale:
        try:
            abandon_order_payment(payment.order, gw)
            done += 1
        except BillingError:
            continue                                  # Stripe ne répond pas : l'expiration ou le rattrapage s'en chargera
    return done


def refund_order(order, gw=None):
    """Rembourse intégralement une commande payée en ligne (annulation par le client ou le restaurant)."""
    from apps.orders.models import Order
    payment = OrderPayment.objects.filter(order=order, status=OrderPayment.PAID).first()
    if payment is None:
        return None
    try:
        refund = (gw or gateway.get_gateway()).refund(payment.payment_intent_id, payment.stripe_account_id, f"refund-{payment.pk}")
    except StripeGatewayError as exc:
        log.warning("Paiements : remboursement refusé pour la commande %s : %s", order.number, exc)
        raise BillingError("Le remboursement n'a pas pu être lancé chez Stripe : la commande n'est pas annulée. Réessayez dans quelques minutes.")
    payment.status, payment.refunded_at, payment.refund_id = OrderPayment.REFUNDED, timezone.now(), refund.get("id", "")
    payment.save(update_fields=["status", "refunded_at", "refund_id"])
    Order.objects.filter(pk=order.pk).update(payment_status=Order.PAY_REFUNDED)
    return payment


def mark_refunded_from_stripe(payment_intent_id, account_id):
    """Remboursement fait par le restaurateur dans son tableau de bord Stripe : on le note (la commande n'est pas annulée d'office)."""
    from apps.orders.models import Order
    payment = OrderPayment.objects.filter(payment_intent_id=payment_intent_id, stripe_account_id=account_id, status=OrderPayment.PAID).first()
    if payment is None:
        return False
    OrderPayment.objects.filter(pk=payment.pk).update(status=OrderPayment.REFUNDED, refunded_at=timezone.now())
    Order.objects.filter(pk=payment.order_id).update(payment_status=Order.PAY_REFUNDED)
    return True


def reconcile_stale_payments(limit=5):
    """Revérifie chez Stripe les paiements en attente depuis plus de deux minutes (notification perdue, navigateur fermé)."""
    stale = list(OrderPayment.objects.filter(status=OrderPayment.PENDING, created_at__lt=timezone.now() - STALE_AFTER)
                 .order_by("created_at")[:limit])
    if not stale or not gateway.is_configured():
        return 0
    gw, done = gateway.get_gateway(), 0
    for payment in stale:
        try:
            state = confirm_order_payment(payment, gw)
            if state == "pending" and payment.expires_at and payment.expires_at < timezone.now():
                abandon_order_payment(payment.order, gw)
            done += 1
        except BillingError:
            continue
    return done


# ═══ Abonnement ══════════════════════════════════════════════════════════════
def ordering_blocked(restaurant):
    """Commandes en ligne suspendues : l'éditeur exige l'abonnement, il n'est plus à jour et la tolérance est dépassée."""
    cfg = BillingSettings.load()
    if not cfg.subscription_enforced:
        return False
    sub = Subscription.objects.filter(restaurant=restaurant).first()
    if sub is None:
        return True
    start = sub.lapse_start()
    return start is not None and timezone.now() > start + timedelta(days=cfg.grace_days)


def subscription_state(restaurant):
    cfg = BillingSettings.load()
    sub = Subscription.objects.select_related("plan").filter(restaurant=restaurant).first()
    current = bool(sub and sub.is_current())
    start = sub.lapse_start() if sub else None
    grace_ends = (start + timedelta(days=cfg.grace_days)) if start else None
    blocked = cfg.subscription_enforced and not current and (sub is None or timezone.now() > grace_ends)
    plan = sub.plan if sub else None
    return {
        "status": sub.status if sub else Subscription.NONE,
        "status_display": sub.get_status_display() if sub else "Aucun",
        "source": sub.source if sub else "",
        "is_current": current,
        "enforced": cfg.subscription_enforced,
        "ordering_blocked": bool(blocked),
        "grace_ends_at": grace_ends if (cfg.subscription_enforced and not current) else None,
        "plan": plan_payload(plan) if plan else None,
        "manual_until": sub.manual_until if sub else None,
        "current_period_end": sub.current_period_end if sub else None,
        "cancel_at_period_end": bool(sub and sub.cancel_at_period_end),
        "managed_by_stripe": bool(sub and sub.source == Subscription.STRIPE and sub.stripe_subscription_id),
        "has_billing_portal": bool(sub and sub.stripe_customer_id),
        "note": sub.note if sub else "",
    }


def plan_payload(plan):
    return {"id": str(plan.id), "name": plan.name, "price": f"{plan.price:.2f}", "description": plan.description,
            "features": plan.features or [], "is_active": plan.is_active, "is_featured": plan.is_featured, "sort_order": plan.sort_order}


def _subscription(restaurant):
    sub, _ = Subscription.objects.get_or_create(restaurant=restaurant)
    return sub


def _product_name(restaurant, plan):
    from apps.tenant.brand import PLATFORM_NAME
    return f"Abonnement {PLATFORM_NAME} — offre {plan.name} ({restaurant.name})"


def start_subscription_checkout(restaurant, plan, gw=None):
    sub = _subscription(restaurant)
    if sub.source == Subscription.STRIPE and sub.stripe_subscription_id and sub.status in (Subscription.ACTIVE, Subscription.TRIALING, Subscription.PAST_DUE):
        raise BillingError("Un abonnement est déjà en cours. Utilisez « Changer d'offre ».")
    back = f"{_frontend()}/dashboard?abonnement="
    try:
        session = (gw or gateway.get_gateway()).create_subscription_session(
            amount_cents=_cents(plan.price), currency=CURRENCY, product_name=_product_name(restaurant, plan),
            success_url=back + "ok&session_id={CHECKOUT_SESSION_ID}", cancel_url=back + "annule",
            customer_id=sub.stripe_customer_id, customer_email=restaurant.owner.email,
            metadata={"restaurant": str(restaurant.pk), "plan": str(plan.pk)})
    except StripeGatewayError as exc:
        log.warning("Abonnement : page de paiement refusée pour %s : %s", restaurant.pk, exc)
        raise BillingError(_explain(exc, "La page de paiement de l'abonnement n'a pas pu être ouverte."))
    if not session.get("url"):
        raise BillingError("La page de paiement de l'abonnement n'a pas pu être ouverte. Réessayez dans quelques minutes.")
    return session["url"]


STRIPE_STATUS = {"active": Subscription.ACTIVE, "trialing": Subscription.TRIALING, "past_due": Subscription.PAST_DUE,
                 "unpaid": Subscription.PAST_DUE, "canceled": Subscription.CANCELED, "incomplete": Subscription.INCOMPLETE,
                 "incomplete_expired": Subscription.CANCELED, "paused": Subscription.PAST_DUE}


def apply_stripe_subscription(sub, data):
    """Recopie dans la base l'abonnement lu chez Stripe."""
    items = ((data.get("items") or {}).get("data")) or []
    # La fin de période figure sur l'abonnement (anciennes versions de l'API) ou sur sa ligne (versions récentes)
    period_end = data.get("current_period_end") or (items[0].get("current_period_end") if items else None)
    status = STRIPE_STATUS.get(data.get("status"), Subscription.NONE)
    was_current = sub.source == Subscription.STRIPE and sub.status in (Subscription.ACTIVE, Subscription.TRIALING)
    sub.source = Subscription.STRIPE
    sub.status = status
    sub.stripe_subscription_id = data.get("id") or sub.stripe_subscription_id
    customer = data.get("customer")
    sub.stripe_customer_id = (customer.get("id") if isinstance(customer, dict) else customer) or sub.stripe_customer_id
    sub.current_period_end = _dt(period_end)
    sub.cancel_at_period_end = bool(data.get("cancel_at_period_end"))
    sub.manual_until = None
    plan_id = (data.get("metadata") or {}).get("plan")
    if plan_id:
        sub.plan = Plan.objects.filter(pk=plan_id).first() or sub.plan
    if status in (Subscription.ACTIVE, Subscription.TRIALING):
        sub.lapsed_at = None
    elif was_current or sub.lapsed_at is None:
        sub.lapsed_at = _dt(data.get("ended_at")) or timezone.now()
    sub.save()
    return sub


def sync_subscription(restaurant, gw=None, subscription_id=None):
    """Relit l'abonnement chez Stripe. `subscription_id` : abonnement qui vient d'être souscrit."""
    sub = _subscription(restaurant)
    sid = subscription_id or sub.stripe_subscription_id
    if not sid and not sub.stripe_customer_id:
        return sub
    try:
        gw = gw or gateway.get_gateway()
        if sid:
            data = gw.retrieve_subscription(sid)
        else:
            found = gw.list_subscriptions(sub.stripe_customer_id)
            data = next((s for s in found if s.get("status") in ("active", "trialing", "past_due")), found[0] if found else None)
            if data is None:
                return sub
    except StripeGatewayError as exc:
        log.warning("Abonnement : lecture impossible chez Stripe pour %s : %s", restaurant.pk, exc)
        raise BillingError("Stripe ne répond pas pour le moment. Réessayez dans quelques minutes.")
    if (data.get("metadata") or {}).get("restaurant") not in (None, "", str(restaurant.pk)):
        return sub                                       # abonnement d'un autre restaurant : ignoré
    return apply_stripe_subscription(sub, data)


def confirm_subscription_checkout(restaurant, session_id, gw=None):
    """Retour de la page de paiement de l'abonnement : on lit la session chez Stripe, puis l'abonnement créé."""
    try:
        gw = gw or gateway.get_gateway()
        session = gw.retrieve_session(session_id)
    except StripeGatewayError as exc:
        log.warning("Abonnement : session %s illisible : %s", session_id, exc)
        raise BillingError("Stripe ne répond pas pour le moment. Votre abonnement sera pris en compte automatiquement.")
    if (session.get("metadata") or {}).get("restaurant") != str(restaurant.pk) or session.get("mode") != "subscription":
        raise BillingError("Cette page de paiement ne correspond pas à votre restaurant.")
    sid = session.get("subscription")
    sid = sid.get("id") if isinstance(sid, dict) else sid
    if not sid:
        return _subscription(restaurant)
    return sync_subscription(restaurant, gw, subscription_id=sid)


def _stripe_sub_or_error(restaurant):
    sub = _subscription(restaurant)
    if sub.source != Subscription.STRIPE or not sub.stripe_subscription_id or sub.status == Subscription.CANCELED:
        raise BillingError("Aucun abonnement payé par carte n'est en cours.")
    return sub


def change_plan(restaurant, plan, gw=None):
    """Change d'offre sans interrompre l'abonnement : Stripe calcule le prorata sur la prochaine facture."""
    sub = _stripe_sub_or_error(restaurant)
    try:
        gw = gw or gateway.get_gateway()
        current = gw.retrieve_subscription(sub.stripe_subscription_id)
        item = (((current.get("items") or {}).get("data")) or [None])[0]
        if not item:
            raise BillingError("Abonnement illisible chez Stripe.")
        metadata = {"restaurant": str(restaurant.pk), "plan": str(plan.pk)}
        # Un prix (et son produit) est créé pour l'occasion, plutôt que de réutiliser le produit que la page de paiement
        # a créé à la souscription : Stripe a refusé cette réutilisation lors des essais en mode test (18 décembre 2026).
        price = gw.create_monthly_price(amount_cents=_cents(plan.price), currency=CURRENCY,
                                        product_name=_product_name(restaurant, plan), metadata=metadata)
        data = gw.change_subscription_price(sub.stripe_subscription_id, item["id"], price["id"], metadata=metadata)
    except StripeGatewayError as exc:
        log.warning("Abonnement : changement d'offre refusé pour %s : %s", restaurant.pk, exc)
        raise BillingError(_explain(exc, "Le changement d'offre n'a pas abouti."))
    return apply_stripe_subscription(sub, data)


def set_cancel_at_period_end(restaurant, cancel, gw=None):
    sub = _stripe_sub_or_error(restaurant)
    try:
        data = (gw or gateway.get_gateway()).set_cancel_at_period_end(sub.stripe_subscription_id, cancel)
    except StripeGatewayError as exc:
        log.warning("Abonnement : résiliation refusée pour %s : %s", restaurant.pk, exc)
        raise BillingError(_explain(exc, "La demande n'a pas abouti."))
    return apply_stripe_subscription(sub, data)


def portal_url(restaurant, gw=None):
    sub = _subscription(restaurant)
    if not sub.stripe_customer_id:
        raise BillingError("Aucun paiement par carte n'est enregistré pour cet abonnement.")
    try:
        return (gw or gateway.get_gateway()).portal_session(sub.stripe_customer_id, f"{_frontend()}/dashboard#settings")["url"]
    except StripeGatewayError as exc:
        log.warning("Abonnement : portail indisponible pour %s : %s", restaurant.pk, exc)
        raise BillingError("L'espace de facturation n'est pas disponible. L'éditeur doit l'activer dans son compte Stripe (Paramètres → Facturation → Portail client).")


INVOICE_STATUS = {"paid": "Payée", "open": "À payer", "draft": "Brouillon", "void": "Annulée", "uncollectible": "Irrécouvrable"}


def subscription_invoices(restaurant, gw=None, limit=12):
    """Factures d'abonnement d'un restaurant, lues chez Stripe : ce que l'éditeur a encaissé (ou attend) de ce restaurant."""
    sub = Subscription.objects.filter(restaurant=restaurant).first()
    if sub is None or not sub.stripe_customer_id:
        return []
    try:
        invoices = (gw or gateway.get_gateway()).list_invoices(sub.stripe_customer_id, limit=limit)
    except StripeGatewayError as exc:
        log.warning("Abonnement : factures illisibles chez Stripe pour %s : %s", restaurant.pk, exc)
        raise BillingError(_explain(exc, "Les factures n'ont pas pu être lues."))
    return [{
        "id": inv.get("id"), "number": inv.get("number") or "", "restaurant": restaurant.name, "restaurant_id": str(restaurant.pk),
        "created_at": _dt(inv.get("created")), "description": inv.get("description") or "",
        "status": inv.get("status") or "", "status_display": INVOICE_STATUS.get(inv.get("status"), inv.get("status") or "—"),
        "total": f"{Decimal(inv.get('total') or 0) / 100:.2f}", "paid": f"{Decimal(inv.get('amount_paid') or 0) / 100:.2f}",
        "currency": inv.get("currency") or CURRENCY, "url": inv.get("url") or "",
    } for inv in invoices or []]


# ── Actions de l'éditeur (back office) ──
def cancel_now(restaurant, gw=None):
    """Arrête tout de suite l'abonnement payé par carte (plus aucun prélèvement)."""
    sub = _subscription(restaurant)
    if sub.source == Subscription.STRIPE and sub.stripe_subscription_id and sub.status != Subscription.CANCELED:
        try:
            data = (gw or gateway.get_gateway()).cancel_subscription(sub.stripe_subscription_id)
        except StripeGatewayError as exc:
            log.warning("Abonnement : arrêt refusé pour %s : %s", restaurant.pk, exc)
            raise BillingError(_explain(exc, "Stripe n'a pas arrêté l'abonnement."))
        return apply_stripe_subscription(sub, data)
    return sub


def grant_manual(restaurant, plan=None, until=None, note="", gw=None):
    """L'éditeur déclare l'abonnement à jour (offert, payé par virement…). Un abonnement par carte en cours est d'abord arrêté."""
    sub = cancel_now(restaurant, gw)
    sub.source, sub.status = Subscription.MANUAL, Subscription.ACTIVE
    sub.plan, sub.manual_until, sub.note = plan or sub.plan, until, note
    sub.stripe_subscription_id, sub.current_period_end, sub.cancel_at_period_end, sub.lapsed_at = "", None, False, None
    sub.save()
    return sub


def suspend(restaurant, note="", gw=None):
    """L'éditeur déclare l'abonnement non à jour, tout de suite."""
    sub = cancel_now(restaurant, gw)
    sub.source, sub.status = Subscription.MANUAL, Subscription.CANCELED
    sub.manual_until, sub.lapsed_at, sub.note = None, timezone.now(), note
    sub.stripe_subscription_id, sub.current_period_end, sub.cancel_at_period_end = "", None, False
    sub.save()
    return sub
