"""
Données de départ :
  - trois offres d'exemple (noms et prix fictifs, à ajuster dans le back office) ;
  - les restaurants déjà inscrits sont considérés à jour, sans échéance, sur l'offre mise en avant.
"""
from decimal import Decimal

from django.db import migrations

PLANS = [
    ("Essentiel", "39.00", "Pour démarrer la commande en ligne.", False, 1,
     ["Commandes à emporter et sur place", "Tableau de bord, caisse et tickets", "Menu, stocks et horaires", "Application installable à votre nom"]),
    ("Pro", "69.00", "L'offre complète pour un restaurant actif.", True, 2,
     ["Tout Essentiel", "Livraison avec zones et frais", "Paiement par carte en ligne", "Fidélité et codes promo", "Rapport comptable mensuel"]),
    ("Premium", "119.00", "Pour aller plus loin, avec un accompagnement.", False, 3,
     ["Tout Pro", "Connexion bancaire", "Assistance prioritaire", "Aide à la mise en place du menu"]),
]


def seed(apps, schema_editor):
    Plan = apps.get_model("billing", "Plan")
    Subscription = apps.get_model("billing", "Subscription")
    Settings = apps.get_model("billing", "BillingSettings")
    Restaurant = apps.get_model("restaurants", "Restaurant")
    Settings.objects.get_or_create(pk=1)
    if not Plan.objects.exists():
        for name, price, description, featured, order, features in PLANS:
            Plan.objects.create(name=name, price=Decimal(price), description=description, is_featured=featured, sort_order=order, features=features)
    default_plan = Plan.objects.filter(is_featured=True).first() or Plan.objects.order_by("sort_order").first()
    for restaurant in Restaurant.objects.all():
        Subscription.objects.get_or_create(restaurant=restaurant, defaults={
            "plan": default_plan, "source": "manual", "status": "active", "manual_until": None,
            "note": "Restaurant inscrit avant la mise en place des abonnements : considéré à jour."})


class Migration(migrations.Migration):
    dependencies = [("billing", "0001_initial")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
