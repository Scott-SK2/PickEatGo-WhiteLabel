"""
payhub/views.py — service de paiement central (actif seulement si PAYMENT_HUB_MODE=true).

  GET  /api/v1/hub/           état public : mode de Stripe, nombre d'instances déclarées (aucun secret)
  POST /api/v1/hub/status/    une instance vérifie son jeton et lit le mode de Stripe
  POST /api/v1/hub/call/      une instance demande une opération Stripe : {method, params}
  POST /api/v1/hub/webhook/   notifications de Stripe : vérifiées, puis transmises à l'instance concernée

Authentification des instances : en-tête « Authorization: Bearer <jeton> » (voir registry.py).
Une notification est transmise telle quelle à l'instance, signée avec son jeton. Si l'instance ne répond pas, ce
service répond 503 à Stripe, qui la renverra de lui-même : aucune file d'attente à gérer ici.
"""
import logging

import requests
from django.conf import settings
from django.http import Http404
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.billing import gateway
from apps.billing.gateway import StripeGatewayError

from . import registry, service

log = logging.getLogger("payhub")
FORWARD_TIMEOUT = (5, 20)


class HubView(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]
    throttle_classes = []

    def initial(self, request, *args, **kwargs):
        if not getattr(settings, "PAYMENT_HUB_MODE", False):
            raise Http404()                     # une instance ordinaire n'expose pas ces adresses
        super().initial(request, *args, **kwargs)

    @staticmethod
    def instance_or_none(request):
        header = request.META.get("HTTP_AUTHORIZATION", "")
        return registry.by_token(header[7:].strip()) if header.startswith("Bearer ") else None

    @staticmethod
    def denied():
        return Response({"ok": False, "error": {"message": "Jeton d'instance inconnu.", "code": "unauthorized", "status": 401}},
                        status=status.HTTP_401_UNAUTHORIZED)


def stripe_state():
    c = gateway.config()
    return {"mode": gateway.key_mode(c["secret_key"]), "webhook": bool(c["webhook_secrets"])}


class HubInfoView(HubView):
    def get(self, request):
        return Response({"service": "pickeatgo-payments", **stripe_state(), "instances": len(registry.instances()),
                         "problems": registry.problems()})


class HubStatusView(HubView):
    def post(self, request):
        inst = self.instance_or_none(request)
        if inst is None:
            return self.denied()
        return Response({"instance": inst["id"], **stripe_state()})


class HubCallView(HubView):
    def post(self, request):
        inst = self.instance_or_none(request)
        if inst is None:
            return self.denied()
        method = request.data.get("method")
        try:
            result = service.execute(inst, method, request.data.get("params") or {}, gateway.direct_gateway())
        except service.HubDenied as exc:
            log.warning("Service de paiement : %s refusé à %s : %s", method, inst["id"], exc)
            return Response({"ok": False, "error": {"message": str(exc), "code": exc.code, "status": exc.status}}, status=exc.status)
        except StripeGatewayError as exc:       # refus ou panne de Stripe : transmis tel quel à l'instance
            log.warning("Service de paiement : %s pour %s, Stripe a répondu : %s", method, inst["id"], exc)
            return Response({"ok": False, "error": {"message": str(exc), "code": exc.code, "status": exc.status}})
        return Response({"ok": True, "result": result})


class HubWebhookView(HubView):
    def post(self, request):
        payload = request.body
        try:
            event = gateway.parse_stripe_event(payload, request.META.get("HTTP_STRIPE_SIGNATURE", ""))
        except StripeGatewayError as exc:
            log.warning("Service de paiement : notification Stripe refusée : %s", exc)
            code = status.HTTP_503_SERVICE_UNAVAILABLE if exc.code == "not_configured" else status.HTTP_400_BAD_REQUEST
            return Response({"detail": str(exc)}, status=code)
        try:
            owner = service.event_instance(event, gateway.direct_gateway())
        except StripeGatewayError as exc:
            log.warning("Service de paiement : destinataire de %s introuvable : %s", event.get("type"), exc)
            return Response({"detail": "À rejouer."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        inst = registry.instances().get(owner) if owner else None
        if inst is None:
            return Response({"received": True, "forwarded": None})        # événement d'un compte inconnu : rien à transmettre
        try:
            resp = requests.post(f"{inst['url']}/api/v1/billing/webhook/", data=payload, timeout=FORWARD_TIMEOUT,
                                 headers={"Content-Type": "application/json", "Stripe-Signature": gateway.sign_payload(payload, inst["token"])})
            code = resp.status_code
        except requests.RequestException as exc:
            log.warning("Service de paiement : %s non transmis à %s (%s) : Stripe le renverra.", event.get("type"), inst["id"], type(exc).__name__)
            return Response({"detail": "Instance injoignable : à rejouer.", "forwarded": inst["id"]}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        if code >= 300:
            log.warning("Service de paiement : %s transmis à %s, réponse %s : Stripe le renverra.", event.get("type"), inst["id"], code)
            return Response({"detail": "Instance en erreur : à rejouer.", "forwarded": inst["id"], "status": code}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({"received": True, "forwarded": inst["id"], "status": code})
