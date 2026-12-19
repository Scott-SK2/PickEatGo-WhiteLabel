"""
Adresses servies par le service de paiement central (PAYMENT_HUB_MODE=true) : rien d'autre que la supervision et
le service lui-même. Ni comptes, ni commandes, ni administration : ce service n'a pas de base de données.
"""
from django.urls import include, path

from .urls import health

urlpatterns = [
    path("api/v1/health/", health),
    path("api/v1/hub/", include("apps.payhub.urls")),
]
