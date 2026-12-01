"""Commande seed_demo : contenu de démonstration d'une instance de présentation."""
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.menus.models import MenuItem
from apps.orders import accounting
from apps.orders.models import Order, PromoCode
from apps.restaurants.models import Employee


@pytest.mark.django_db
class TestSeedDemo:
    def test_fills_the_instance(self, single_mode, api_client, settings, tmp_path):
        settings.MEDIA_ROOT = tmp_path
        restaurant = single_mode
        call_command("seed_demo", name="Burger House")
        restaurant.refresh_from_db()
        assert restaurant.name == "Burger House" and restaurant.is_open and restaurant.allow_delivery and restaurant.logo and restaurant.banner
        items = MenuItem.objects.filter(category__restaurant=restaurant)
        assert items.count() == 10 and all(i.image for i in items)
        assert items.get(name="Bière blonde pression").vat_rate == 21
        assert items.get(name="Burger Signature").options.count() == 3
        assert PromoCode.objects.filter(restaurant=restaurant, code="BIENVENUE10").exists()
        assert Employee.objects.filter(restaurant=restaurant).count() == 2
        sales = Order.objects.filter(restaurant=restaurant, status=Order.PICKED_UP)
        assert sales.count() >= 70 and sales.filter(client_rating__isnull=False).exists()
        # Le site public reflète la démonstration : marque complète, publication prête
        data = api_client.get("/api/v1/branding/").data
        assert data["brand"]["app_name"] == "Burger House" and data["brand"]["tagline"] and data["brand"]["icon_192_url"]
        checks = {i["key"]: i["ok"] for i in data["publication"]["items"]}
        assert checks["legal"] and checks["hours"] and all(ok for k, ok in checks.items() if k != "domain"), checks   # le domaine dépend de l'hébergement
        # Le rapport comptable a de la matière, TVA à 21 % comprise
        today = timezone.localdate()
        report = accounting.accounting_report(restaurant, today - timezone.timedelta(days=14), today)
        assert report["totals"]["orders"] == sales.count() and "21.00" in [v["rate"] for v in report["vat"]]

    def test_idempotent_and_refuses_a_real_restaurant(self, single_mode, settings, tmp_path):
        settings.MEDIA_ROOT = tmp_path
        call_command("seed_demo")
        counts = (MenuItem.objects.count(), Order.objects.count(), Employee.objects.count())
        with pytest.raises(CommandError):
            call_command("seed_demo")                      # déjà des plats : refus
        call_command("seed_demo", force=True)              # --force : n'ajoute rien en double
        assert (MenuItem.objects.count(), Order.objects.count(), Employee.objects.count()) == counts
