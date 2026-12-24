"""
billing/views.py — paiement par carte et abonnement.

Restaurateur (titulaire) :
  GET   /api/v1/billing/                         état : Stripe, compte de paiement, abonnement, offres
  POST  /api/v1/billing/payments/connect/        lien vers le formulaire Stripe (ouverture ou reprise du compte)
  POST  /api/v1/billing/payments/refresh/        relit l'état du compte chez Stripe
  PATCH /api/v1/billing/payments/settings/       {online_enabled, online_required}
  POST  /api/v1/billing/subscription/checkout/   {plan} → page de paiement de l'abonnement
  POST  /api/v1/billing/subscription/confirm/    {session_id} au retour de la page de paiement
  POST  /api/v1/billing/subscription/change/     {plan} changer d'offre
  POST  /api/v1/billing/subscription/cancel/     résilier à la fin de la période ; /resume/ pour revenir dessus
  POST  /api/v1/billing/subscription/portal/     espace de facturation Stripe (factures, carte)
Client :
  POST  /api/v1/billing/orders/<id>/confirm/     retour de la page de paiement : vérifie et rend la commande
  POST  /api/v1/billing/orders/<id>/abandon/     renonce au paiement : la commande est annulée
Stripe :
  POST  /api/v1/billing/webhook/                 notifications signées
Éditeur (back office) :
  GET   /api/v1/billing/admin/                   réglages, offres, restaurants, derniers paiements
  GET   /api/v1/billing/admin/invoices/          abonnements encaissés (factures lues chez Stripe)
  PATCH /api/v1/billing/admin/settings/
  POST  /api/v1/billing/admin/plans/ · PATCH/DELETE /api/v1/billing/admin/plans/<id>/
  POST  /api/v1/billing/admin/restaurants/<id>/subscription/   {action: grant|suspend|cancel|sync, plan, until, note}
"""
import logging
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db.models import Count, Sum
from django.utils.dateparse import parse_date
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.restaurants.access import get_owned_restaurant
from apps.restaurants.models import Restaurant
from apps.tenant.context import get_tenant_restaurant, is_single_mode, scope_restaurants

from . import gateway, services, webhooks
from .models import BillingSettings, OrderPayment, PaymentAccount, Plan, Subscription
from .services import BillingError

log = logging.getLogger("billing")


def stripe_payload(fresh=False):
    """
    État de Stripe vu par cette instance. `central` : elle passe par le service de paiement central ; `central_ok` : il répond.
    `fresh` (écrans de l'éditeur) : le service central est interrogé tout de suite, sans s'appuyer sur la dernière réponse connue.
    """
    if gateway.uses_hub():
        status = gateway.hub_status(refresh=fresh)
        # Pourquoi le service central ne convient pas : « token » (il répond mais refuse le jeton), « unreachable » (il ne répond pas)
        error = "" if status.get("ok") else ("token" if status.get("http") in (401, 403) else "unreachable")
        return {"configured": True, "mode": status.get("mode", ""), "webhook": bool(status.get("webhook")), "central": True,
                "central_ok": bool(status.get("ok")), "central_error": error}
    return {"configured": gateway.is_configured(), "mode": gateway.mode(), "webhook": bool(gateway.config()["webhook_secrets"]),
            "central": False, "central_ok": False, "central_error": ""}


def account_payload(restaurant):
    account = PaymentAccount.objects.filter(restaurant=restaurant).first()
    if account is None:
        return None
    return {"created": True, "ready": account.ready, "charges_enabled": account.charges_enabled, "payouts_enabled": account.payouts_enabled,
            "details_submitted": account.details_submitted, "requirements_due": account.requirements_due,
            "online_enabled": account.online_enabled, "online_required": account.online_required}


def state_payload(restaurant):
    cfg = BillingSettings.load()
    return {
        "stripe": stripe_payload(),
        "payments": {"allowed": cfg.card_payments_enabled, "account": account_payload(restaurant),
                     "customer_view": services.online_payment_state(restaurant)},
        "subscription": services.subscription_state(restaurant),
        "plans": [services.plan_payload(p) for p in Plan.objects.filter(is_active=True)],
    }


def bad(message, code=status.HTTP_400_BAD_REQUEST):
    return Response({"detail": message}, status=code)


class OwnerView(APIView):
    """Base : restaurant du titulaire connecté (l'éditeur passe par le back office)."""
    permission_classes = [permissions.IsAuthenticated]

    def restaurant_or_403(self, request):
        rid = request.query_params.get("restaurant") or request.data.get("restaurant")
        if not rid and is_single_mode():
            tenant = get_tenant_restaurant()
            rid = str(tenant.id) if tenant else None
        restaurant = get_owned_restaurant(request.user, rid)
        if restaurant is None or restaurant.owner_id != request.user.id:
            return None, bad("Réservé au titulaire du restaurant.", status.HTTP_403_FORBIDDEN)
        return restaurant, None

    def run(self, request, fn):
        """Exécute une action métier sur le restaurant du titulaire et rend l'état à jour."""
        restaurant, err = self.restaurant_or_403(request)
        if err:
            return err
        try:
            extra = fn(restaurant) or {}
        except BillingError as exc:
            return bad(str(exc), status.HTTP_502_BAD_GATEWAY)
        return Response({**state_payload(restaurant), **extra})

    def plan_or_none(self, request):
        try:
            return Plan.objects.filter(pk=request.data.get("plan"), is_active=True).first()
        except (ValueError, ValidationError):
            return None


class BillingStateView(OwnerView):
    def get(self, request):
        restaurant, err = self.restaurant_or_403(request)
        return err or Response(state_payload(restaurant))


class PaymentsConnectView(OwnerView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "billing_action"

    def post(self, request):
        return self.run(request, lambda r: {"url": services.onboarding_link(r)})


class PaymentsRefreshView(OwnerView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "billing_action"

    def post(self, request):
        def refresh(restaurant):
            account = PaymentAccount.objects.filter(restaurant=restaurant).first()
            if account:
                services.refresh_account(account)
        return self.run(request, refresh)


class PaymentsSettingsView(OwnerView):
    def patch(self, request):
        restaurant, err = self.restaurant_or_403(request)
        if err:
            return err
        account = PaymentAccount.objects.filter(restaurant=restaurant).first()
        if account is None:
            return bad("Créez d'abord votre compte de paiement.")
        for field in ("online_enabled", "online_required"):
            if field in request.data:
                setattr(account, field, bool(request.data[field]))
        account.save(update_fields=["online_enabled", "online_required", "updated_at"])
        return Response(state_payload(restaurant))


class SubscriptionCheckoutView(OwnerView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "billing_action"

    def post(self, request):
        plan = self.plan_or_none(request)
        if plan is None:
            return bad("Choisissez une offre.")
        return self.run(request, lambda r: {"url": services.start_subscription_checkout(r, plan)})


class SubscriptionConfirmView(OwnerView):
    def post(self, request):
        session_id = str(request.data.get("session_id") or "")
        if not session_id.startswith("cs_"):
            return bad("Session de paiement inconnue.")
        return self.run(request, lambda r: services.confirm_subscription_checkout(r, session_id) and None)


class SubscriptionChangeView(OwnerView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "billing_action"

    def post(self, request):
        plan = self.plan_or_none(request)
        if plan is None:
            return bad("Choisissez une offre.")
        return self.run(request, lambda r: services.change_plan(r, plan) and None)


class SubscriptionCancelView(OwnerView):
    cancel = True

    def post(self, request):
        return self.run(request, lambda r: services.set_cancel_at_period_end(r, self.cancel) and None)


class SubscriptionResumeView(SubscriptionCancelView):
    cancel = False


class SubscriptionPortalView(OwnerView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "billing_action"

    def post(self, request):
        return self.run(request, lambda r: {"url": services.portal_url(r)})


# ── Client : retour de la page de paiement d'une commande ────────────────────
class OrderPaymentView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    abandon = False

    def post(self, request, pk):
        from apps.orders.models import Order
        from apps.orders.serializers import OrderSerializer
        try:
            payment = OrderPayment.objects.select_related("order").get(order_id=pk, order__client=request.user)
        except (OrderPayment.DoesNotExist, ValueError, ValidationError):
            return bad("Commande introuvable.", status.HTTP_404_NOT_FOUND)
        try:
            state = services.abandon_order_payment(payment.order) if self.abandon else services.confirm_order_payment(payment)
        except BillingError as exc:
            return bad(str(exc), status.HTTP_502_BAD_GATEWAY)
        order = Order.objects.select_related("client", "restaurant").prefetch_related("items__menu_item").get(pk=pk)
        body = {"payment": state, "order": OrderSerializer(order, context={"request": request}).data if state == "paid" else None}
        if state == "pending":
            payment.refresh_from_db()
            body["payment_url"] = payment.checkout_url
        return Response(body)


class OrderPaymentAbandonView(OrderPaymentView):
    abandon = True


# ── Stripe ───────────────────────────────────────────────────────────────────
class WebhookView(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]
    throttle_classes = []

    def post(self, request):
        try:
            event = gateway.parse_event(request.body, request.META.get("HTTP_STRIPE_SIGNATURE", ""))
        except gateway.StripeGatewayError as exc:
            log.warning("Notification Stripe refusée : %s", exc)
            return bad(str(exc), status.HTTP_503_SERVICE_UNAVAILABLE if exc.code == "not_configured" else status.HTTP_400_BAD_REQUEST)
        try:
            result = webhooks.handle(event)
        except BillingError as exc:                     # Stripe injoignable pendant la relecture : il renverra la notification
            log.warning("Notification Stripe %s à rejouer : %s", event.get("type"), exc)
            return bad("À rejouer.", status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({"received": True, "result": result})


# ── Éditeur : back office ────────────────────────────────────────────────────
class IsPublisher(permissions.BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and getattr(request.user, "is_admin_user", False))


def admin_restaurant_payload(restaurant):
    paid = OrderPayment.objects.filter(restaurant=restaurant, status=OrderPayment.PAID).aggregate(n=Count("id"), total=Sum("amount"))
    return {"id": str(restaurant.id), "name": restaurant.name, "owner_email": restaurant.owner.email if restaurant.owner_id else "",
            "status": restaurant.status, "subscription": services.subscription_state(restaurant),
            "payment_account": account_payload(restaurant), "customer_view": services.online_payment_state(restaurant),
            "paid_orders": paid["n"] or 0, "paid_total": f"{(paid['total'] or Decimal('0')):.2f}"}


# « En attente » ne disait pas ce qui se passe : le client est sur la page de paiement, ou l'a quittée sans payer
PAYMENT_LABELS = {OrderPayment.PENDING: "Paiement en cours", OrderPayment.CANCELLED: "Abandonné par le client"}


def admin_payload():
    cfg = BillingSettings.load()
    restaurants = scope_restaurants(Restaurant.objects.select_related("owner")).order_by("name")
    try:
        services.reconcile_stale_payments()             # pages de paiement quittées sans retour : relues chez Stripe, fermées si expirées
    except Exception:                                   # l'écran ne doit pas dépendre de Stripe
        log.exception("Console : rattrapage des paiements en attente impossible")
    payments = OrderPayment.objects.filter(restaurant__in=restaurants).select_related("order", "restaurant")[:50]
    return {
        "stripe": stripe_payload(fresh=True),
        "settings": {"card_payments_enabled": cfg.card_payments_enabled, "subscription_enforced": cfg.subscription_enforced,
                     "grace_days": cfg.grace_days, "trial_days": cfg.trial_days},
        "plans": [{**services.plan_payload(p), "subscribers": p.subscriptions.count()} for p in Plan.objects.all()],
        "restaurants": [admin_restaurant_payload(r) for r in restaurants],
        "payments": [{"id": str(p.id), "order_number": p.order.number, "restaurant": p.restaurant.name, "amount": f"{p.amount:.2f}",
                      "status": p.status, "status_display": PAYMENT_LABELS.get(p.status, p.get_status_display()), "livemode": p.livemode,
                      "created_at": p.created_at, "paid_at": p.paid_at, "refunded_at": p.refunded_at} for p in payments],
    }


class AdminView(APIView):
    permission_classes = [IsPublisher]


class AdminOverviewView(AdminView):
    def get(self, request):
        return Response(admin_payload())


class AdminInvoicesView(AdminView):
    """Abonnements encaissés : dernières factures d'abonnement de chaque restaurant, lues chez Stripe à la demande."""

    def get(self, request):
        if not gateway.is_configured():
            return Response({"invoices": [], "paid_total": "0.00", "errors": []})
        invoices, errors = [], []
        restaurants = scope_restaurants(Restaurant.objects.select_related("owner")).filter(subscription__stripe_customer_id__gt="").order_by("name")[:60]
        for restaurant in restaurants:
            try:
                invoices += services.subscription_invoices(restaurant)
            except BillingError as exc:
                errors.append(f"{restaurant.name} : {exc}")
        invoices.sort(key=lambda i: i["created_at"] or 0, reverse=True)
        paid = sum((Decimal(i["paid"]) for i in invoices), Decimal("0"))
        return Response({"invoices": invoices[:100], "paid_total": f"{paid:.2f}", "errors": errors})


class AdminSettingsView(AdminView):
    def patch(self, request):
        cfg = BillingSettings.load()
        for field in ("card_payments_enabled", "subscription_enforced"):
            if field in request.data:
                setattr(cfg, field, bool(request.data[field]))
        for field, top in (("grace_days", 90), ("trial_days", 365)):
            if field in request.data:
                try:
                    value = int(request.data[field])
                except (TypeError, ValueError):
                    return bad("Nombre de jours invalide.")
                if not 0 <= value <= top:
                    return bad(f"Nombre de jours entre 0 et {top}.")
                setattr(cfg, field, value)
        cfg.save()
        return Response(admin_payload())


def _plan_fields(data, partial):
    """Valide les champs d'une offre ; rend (champs, erreur)."""
    out = {}
    if "name" in data or not partial:
        name = str(data.get("name") or "").strip()
        if not name:
            return None, "Donnez un nom à l'offre."
        out["name"] = name[:60]
    if "price" in data or not partial:
        try:
            price = Decimal(str(data.get("price")).replace(",", ".")).quantize(Decimal("0.01"))
        except (InvalidOperation, TypeError, ValueError):
            return None, "Prix invalide."
        if not Decimal("1") <= price <= Decimal("9999"):
            return None, "Le prix mensuel doit être compris entre 1 € et 9 999 €."
        out["price"] = price
    if "description" in data:
        out["description"] = str(data.get("description") or "").strip()[:200]
    if "features" in data:
        raw = data.get("features") or []
        if isinstance(raw, str):
            raw = raw.split("\n")
        out["features"] = [str(f).strip()[:120] for f in raw if str(f).strip()][:12]
    for field in ("is_active", "is_featured"):
        if field in data:
            out[field] = bool(data[field])
    if "sort_order" in data:
        try:
            out["sort_order"] = max(0, min(999, int(data["sort_order"])))
        except (TypeError, ValueError):
            return None, "Ordre invalide."
    return out, None


class AdminPlansView(AdminView):
    def post(self, request):
        fields, error = _plan_fields(request.data, partial=False)
        if error:
            return bad(error)
        Plan.objects.create(**fields)
        return Response(admin_payload(), status=status.HTTP_201_CREATED)


class AdminPlanDetailView(AdminView):
    def _plan(self, pk):
        try:
            return Plan.objects.filter(pk=pk).first()
        except (ValueError, ValidationError):
            return None

    def patch(self, request, pk):
        plan = self._plan(pk)
        if plan is None:
            return bad("Offre introuvable.", status.HTTP_404_NOT_FOUND)
        fields, error = _plan_fields(request.data, partial=True)
        if error:
            return bad(error)
        for key, value in fields.items():
            setattr(plan, key, value)
        plan.save()
        return Response(admin_payload())

    def delete(self, request, pk):
        plan = self._plan(pk)
        if plan is None:
            return bad("Offre introuvable.", status.HTTP_404_NOT_FOUND)
        if plan.subscriptions.exists():
            return bad("Des restaurants ont cette offre : désactivez-la plutôt que de la supprimer.", status.HTTP_409_CONFLICT)
        plan.delete()
        return Response(admin_payload())


class AdminSubscriptionView(AdminView):
    def post(self, request, pk):
        try:
            restaurant = scope_restaurants(Restaurant.objects.select_related("owner")).filter(pk=pk).first()
        except (ValueError, ValidationError):
            restaurant = None
        if restaurant is None:
            return bad("Restaurant introuvable.", status.HTTP_404_NOT_FOUND)
        action = request.data.get("action")
        note = str(request.data.get("note") or "").strip()[:500]
        try:
            if action == "grant":
                plan = None
                if request.data.get("plan"):
                    try:
                        plan = Plan.objects.filter(pk=request.data["plan"]).first()
                    except (ValueError, ValidationError):
                        plan = None
                    if plan is None:
                        return bad("Offre introuvable.")
                until = None
                if request.data.get("until"):
                    until = parse_date(str(request.data["until"]))
                    if until is None:
                        return bad("Date invalide.")
                services.grant_manual(restaurant, plan=plan, until=until, note=note)
            elif action == "suspend":
                services.suspend(restaurant, note=note)
            elif action == "cancel":
                services.cancel_now(restaurant)
            elif action == "sync":
                services.sync_subscription(restaurant)
                account = PaymentAccount.objects.filter(restaurant=restaurant).first()
                if account:
                    services.refresh_account(account)
            else:
                return bad("Action inconnue.")
        except BillingError as exc:
            return bad(str(exc), status.HTTP_502_BAD_GATEWAY)
        return Response(admin_payload())
