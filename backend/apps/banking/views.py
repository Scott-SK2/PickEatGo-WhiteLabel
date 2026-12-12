"""
banking/views.py — connexion bancaire du restaurateur (Ponto Connect).

  GET  /api/v1/banking/                état : disponible ? connectée ? comptes et soldes
  POST /api/v1/banking/connect/        prépare l'autorisation et renvoie l'adresse Ponto où envoyer le restaurateur
  POST /api/v1/banking/callback/       retour de Ponto {state, code} : enregistre la connexion, importe les comptes
  POST /api/v1/banking/reauthorize/    lien Ponto pour renouveler l'accord de la banque sur un compte
  POST /api/v1/banking/sync/           relit les comptes et importe les nouveaux mouvements
  GET  /api/v1/banking/transactions/   mouvements (compte, période, recherche, sens), totaux, pagination
  GET  /api/v1/banking/statement/      relevé d'une période ; type=pdf → document PDF
  POST /api/v1/banking/disconnect/     coupe le lien avec Ponto et efface les données bancaires

Réservé au titulaire du restaurant : ni l'équipe (codes PIN), ni l'éditeur n'ont accès aux données bancaires.
"""
import calendar
from datetime import date

from django.http import HttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.restaurants.access import get_owned_restaurant
from apps.tenant.brand import brand_context
from apps.tenant.context import get_tenant_restaurant, is_single_mode

from . import ponto, services, statement
from .models import BankConnection

PAGE_SIZE = 50


def _money(value):
    return None if value is None else f"{value:.2f}"


def connection_payload(conn):
    accounts = list(conn.accounts.all())
    active = [a for a in accounts if a.is_active]
    expirations = [a.authorization_expires_at for a in active if a.authorization_expires_at]
    return {
        "status": conn.status,
        "needs_reconnect": conn.status != BankConnection.ACTIVE,
        "organization_name": conn.organization_name,
        "connected_at": conn.connected_at,
        "last_sync_at": conn.last_sync_at,
        "authorization_expires_at": min(expirations) if expirations else None,     # la banque redemandera l'accord à cette date
        "accounts": [{
            "id": str(a.id), "name": a.description or a.product or "Compte", "institution": a.institution_name,
            "reference": a.reference, "holder_name": a.holder_name, "currency": a.currency,
            "current_balance": _money(a.current_balance), "available_balance": _money(a.available_balance),
            "synchronized_at": a.synchronized_at, "authorization_expires_at": a.authorization_expires_at, "is_active": a.is_active,
        } for a in accounts],
    }


def state_payload(restaurant):
    conn = BankConnection.objects.filter(restaurant=restaurant).first()
    return {
        "available": ponto.is_configured(),
        "environment": ponto.config()["env"],          # « sandbox » : comptes fictifs de démonstration
        "connected": conn is not None,
        "connection": connection_payload(conn) if conn else None,
    }


class BankView(APIView):
    """Base : authentification et restaurant du titulaire."""
    permission_classes = [permissions.IsAuthenticated]

    def restaurant_or_403(self, request):
        rid = request.query_params.get("restaurant") or request.data.get("restaurant")
        if not rid and is_single_mode():
            tenant = get_tenant_restaurant()
            rid = str(tenant.id) if tenant else None
        restaurant = get_owned_restaurant(request.user, rid)
        if restaurant is None or restaurant.owner_id != request.user.id:      # l'éditeur n'accède pas aux données bancaires
            return None, Response({"detail": "La connexion bancaire est réservée au titulaire du restaurant."}, status=status.HTTP_403_FORBIDDEN)
        return restaurant, None

    def connection_or_error(self, restaurant):
        conn = BankConnection.objects.filter(restaurant=restaurant).first()
        if conn is None:
            return None, Response({"detail": "Aucune banque n'est connectée."}, status=status.HTTP_404_NOT_FOUND)
        return conn, None

    @staticmethod
    def unavailable():
        return Response({"detail": "La connexion bancaire n'est pas activée sur cette application."}, status=status.HTTP_400_BAD_REQUEST)

    @staticmethod
    def bank_error(exc):
        return Response({"detail": str(exc), "reconnect": exc.reconnect}, status=status.HTTP_409_CONFLICT if exc.reconnect else status.HTTP_502_BAD_GATEWAY)


class BankStateView(BankView):
    def get(self, request):
        restaurant, err = self.restaurant_or_403(request)
        return err or Response(state_payload(restaurant))


class BankConnectView(BankView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "bank_sync"

    def post(self, request):
        restaurant, err = self.restaurant_or_403(request)
        if err:
            return err
        if not ponto.is_configured():
            return self.unavailable()
        try:
            url = services.start_authorization(restaurant, request.user)
        except ponto.PontoError:
            return Response({"detail": "La connexion bancaire est mal configurée sur cette application. Contactez votre éditeur."}, status=status.HTTP_502_BAD_GATEWAY)
        return Response({"authorization_url": url})


class BankCallbackView(BankView):
    def post(self, request):
        state, code = str(request.data.get("state") or ""), str(request.data.get("code") or "")
        if request.data.get("error") or not state or not code:
            return Response({"detail": "La connexion n'a pas été finalisée dans Ponto. Vous pouvez la relancer quand vous voulez."}, status=status.HTTP_400_BAD_REQUEST)
        if not ponto.is_configured():
            return self.unavailable()
        try:
            conn = services.complete_authorization(request.user, state, code)
        except services.BankError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except ponto.PontoError:
            return Response({"detail": "Ponto ne répond pas pour le moment. Réessayez dans quelques minutes."}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(state_payload(conn.restaurant))


class BankSyncView(BankView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "bank_sync"

    def post(self, request):
        restaurant, err = self.restaurant_or_403(request)
        if err:
            return err
        conn, err = self.connection_or_error(restaurant)
        if err:
            return err
        if not ponto.is_configured():
            return self.unavailable()
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        ip = forwarded.split(",")[0].strip() or request.META.get("REMOTE_ADDR") or None
        try:
            result = services.sync(conn, request_refresh_ip=ip)
        except services.BankError as exc:
            return self.bank_error(exc)
        except ponto.PontoError:
            return Response({"detail": "Ponto ne répond pas pour le moment. Réessayez dans quelques minutes."}, status=status.HTTP_502_BAD_GATEWAY)
        return Response({**state_payload(restaurant), "result": result})


class BankReauthorizeView(BankView):
    """POST {account} → adresse Ponto où renouveler l'accord de la banque pour ce compte."""
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "bank_sync"

    def post(self, request):
        restaurant, err = self.restaurant_or_403(request)
        if err:
            return err
        conn, err = self.connection_or_error(restaurant)
        if err:
            return err
        if not ponto.is_configured():
            return self.unavailable()
        try:
            account = conn.accounts.filter(pk=request.data.get("account"), is_active=True).first()
        except Exception:
            account = None
        if account is None:
            return Response({"detail": "Compte introuvable."}, status=status.HTTP_404_NOT_FOUND)
        try:
            return Response({"redirect_url": services.reauthorization_url(conn, account)})
        except services.BankError as exc:
            return self.bank_error(exc)


class BankPeriodMixin:
    @staticmethod
    def period(params):
        """month=AAAA-MM, ou from / to ; à défaut le mois en cours."""
        month = str(params.get("month") or "")
        if len(month) == 7:
            try:
                y, m = int(month[:4]), int(month[5:])
                return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
            except ValueError:
                pass
        d_from, d_to = parse_date(str(params.get("from") or "")), parse_date(str(params.get("to") or ""))
        today = timezone.localdate()
        return d_from or today.replace(day=1), d_to or today

    @staticmethod
    def accounts(conn, params):
        qs = conn.accounts.all()
        account = params.get("account")
        if account:
            try:
                qs = qs.filter(pk=account)
            except Exception:
                return qs.none()
        return qs


class BankTransactionsView(BankView, BankPeriodMixin):
    def get(self, request):
        restaurant, err = self.restaurant_or_403(request)
        if err:
            return err
        conn, err = self.connection_or_error(restaurant)
        if err:
            return err
        p = request.query_params
        d_from, d_to = self.period(p)
        try:
            accounts = list(self.accounts(conn, p))
        except Exception:
            accounts = []
        qs = statement.filter_transactions(accounts, d_from, d_to, str(p.get("q") or "").strip()[:80], str(p.get("direction") or ""))
        try:
            page = max(1, int(p.get("page") or 1))
        except ValueError:
            page = 1
        tot = statement.totals(qs)
        rows = qs.order_by("-execution_date", "-value_date", "-imported_at")[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
        return Response({
            "from": d_from, "to": d_to, "page": page, "page_size": PAGE_SIZE, "count": tot["count"],
            "totals": {"in": _money(tot["in"]), "out": _money(tot["out"]), "net": _money(tot["net"])},
            "results": [{
                "id": str(t.id), "date": t.date, "amount": _money(t.amount), "currency": t.currency,
                "label": statement.transaction_label(t), "counterpart": t.counterpart_name, "counterpart_reference": t.counterpart_reference,
                "communication": t.remittance_information, "account": str(t.account_id),
            } for t in rows],
        })


class BankStatementView(BankView, BankPeriodMixin):
    def get(self, request):
        restaurant, err = self.restaurant_or_403(request)
        if err:
            return err
        conn, err = self.connection_or_error(restaurant)
        if err:
            return err
        d_from, d_to = self.period(request.query_params)
        try:
            accounts = list(self.accounts(conn, request.query_params))
        except Exception:
            accounts = []
        report = statement.build(restaurant, accounts, d_from, d_to)
        if request.query_params.get("type") == "pdf":
            brand = brand_context(restaurant)
            pdf = statement.render_pdf(report, {"app_name": brand.get("app_name"), "legal_name": (brand.get("legal") or {}).get("legal_name")})
            resp = HttpResponse(pdf, content_type="application/pdf")
            resp["Content-Disposition"] = f'attachment; filename="mouvements-bancaires-{d_from:%Y-%m-%d}-{d_to:%Y-%m-%d}.pdf"'
            return resp
        tot = report["totals"]
        return Response({"label": report["label"], "from": d_from, "to": d_to, "count": tot["count"],
                         "totals": {"in": _money(tot["in"]), "out": _money(tot["out"]), "net": _money(tot["net"])}})


class BankDisconnectView(BankView):
    def post(self, request):
        restaurant, err = self.restaurant_or_403(request)
        if err:
            return err
        conn, err = self.connection_or_error(restaurant)
        if err:
            return err
        confirmed = services.disconnect(conn) if ponto.is_configured() else (conn.delete() and False)
        detail = ("Banque déconnectée. Vos données bancaires ont été effacées de l'application." if confirmed else
                  "Banque déconnectée et données effacées. Ponto n'a pas confirmé la suppression du lien : retirez-le aussi dans votre espace Ponto pour arrêter sa facturation.")
        return Response({"detail": detail, "confirmed": bool(confirmed), **state_payload(restaurant)})
