"""
Commandes à l'avance (restaurant fermé, autre jour) et trace d'annulation (qui, quand).
L'heure est figée : lundi 5 janvier 2026, 09:00 à Bruxelles.
"""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.core import mail
from django.utils import timezone

from apps.menus.models import Category, MenuItem
from apps.orders.models import Order
from apps.restaurants.models import BusinessHours

NOW = datetime(2026, 1, 5, 9, 0, tzinfo=ZoneInfo("Europe/Brussels"))      # un lundi
TODAY = date(2026, 1, 5)


@pytest.fixture(autouse=True)
def frozen(monkeypatch, settings):
    settings.EMAIL_SYNC = True
    monkeypatch.setattr(timezone, "now", lambda: NOW)


@pytest.fixture
def dish(restaurant):
    cat = Category.objects.create(restaurant=restaurant, name="Plats")
    return MenuItem.objects.create(category=cat, name="Burger", price=Decimal("10.00"))


@pytest.fixture
def week(restaurant):
    """Ouvert de 11:30 à 22:00, fermé le mardi."""
    for d in range(7):
        BusinessHours.objects.create(restaurant=restaurant, day_of_week=d, is_open=d != 1, open_time=time(11, 30), close_time=time(22, 0))
    return restaurant


@pytest.fixture
def me(api_client, client_user):
    api_client.force_authenticate(client_user)
    return api_client


def order(client, restaurant, dish, day, slot="12:00"):
    return client.post("/api/v1/orders/", {"restaurant": str(restaurant.id), "order_type": "emporter", "pickup_slot": slot,
                                           "pickup_date": day.isoformat(), "items": [{"menu_item_id": str(dish.id), "qty": 1}]}, format="json")


@pytest.mark.django_db
class TestOrderingAhead:
    def test_closed_restaurant_takes_an_order_for_another_day(self, me, week, dish):
        week.is_open = False                                   # interrupteur sur « fermé »
        week.save()
        r = order(me, week, dish, TODAY + timedelta(days=2))   # mercredi midi
        assert r.status_code == 201, r.data
        saved = Order.objects.get(pk=r.data["id"])
        assert saved.pickup_date == TODAY + timedelta(days=2) and saved.is_preorder
        assert saved.pickup_label == "mer. 07/01 à 12:00"
        assert "le mer. 07/01 à 12:00" in mail.outbox[-1].body                     # le client a la date par écrit

    def test_today_stays_refused_when_the_switch_is_off(self, me, week, dish):
        week.is_open = False
        week.save()
        r = order(me, week, dish, TODAY)
        assert r.status_code == 400 and "fermé" in str(r.data).lower() and "à l'avance" in str(r.data)

    def test_before_opening_the_coming_service_can_be_ordered(self, me, week, dish):
        assert week.is_open_now is False                       # 09:00, ouverture à 11:30
        assert order(me, week, dish, TODAY, "12:00").status_code == 201
        assert order(me, week, dish, TODAY, "23:00").status_code == 400            # après la fermeture

    def test_the_chosen_day_and_time_must_be_served(self, me, week, dish):
        closed_day = order(me, week, dish, TODAY + timedelta(days=1))              # mardi : fermé
        assert closed_day.status_code == 400 and "fermé le mar. 06/01" in str(closed_day.data)
        too_early = order(me, week, dish, TODAY + timedelta(days=2), "09:00")
        assert too_early.status_code == 400 and "de 11:30 à 22:00" in str(too_early.data)

    def test_limit_in_days_is_the_restaurants_choice(self, me, week, dish):
        assert week.preorder_days == 7
        late = order(me, week, dish, TODAY + timedelta(days=9))
        assert late.status_code == 400 and "7 jour(s)" in str(late.data)
        week.preorder_days = 0
        week.save()
        off = order(me, week, dish, TODAY + timedelta(days=2))
        assert off.status_code == 400 and "ne prend pas de commande à l'avance" in str(off.data)
        assert order(me, week, dish, TODAY, "12:00").status_code == 400            # ni avant l'ouverture du jour

    def test_setting_is_exposed_and_bounded(self, api_client, restaurateur_user, week):
        assert api_client.get(f"/api/v1/restaurants/{week.id}/").data["preorder_days"] == 7
        api_client.force_authenticate(restaurateur_user)
        assert api_client.patch(f"/api/v1/restaurants/{week.id}/", {"preorder_days": 31}, format="json").status_code == 400
        assert api_client.patch(f"/api/v1/restaurants/{week.id}/", {"preorder_days": 14}, format="json").data["preorder_days"] == 14

    def test_restaurant_is_told_it_is_for_another_day(self, me, week, dish, monkeypatch):
        from apps.notifications import push
        sent = []
        monkeypatch.setattr(push, "send_push", lambda users, title, body, **kw: sent.append((title, body, kw.get("url"))))
        saved = Order.objects.get(pk=order(me, week, dish, TODAY + timedelta(days=2)).data["id"])
        push.notify_new_order(saved)
        title, body, url = sent[-1]
        assert "à l'avance" in title and "retrait mer. 07/01 à 12:00" in body and url == "/dashboard#orders"


@pytest.mark.django_db
class TestCancellationTrace:
    def test_client_cancellation_is_dated_and_signed(self, me, restaurant, dish):
        oid = order(me, restaurant, dish, TODAY).data["id"]
        mail.outbox.clear()
        assert me.patch(f"/api/v1/orders/{oid}/cancel/", {}, format="json").status_code == 200
        row = me.get(f"/api/v1/orders/{oid}/").data
        assert row["status"] == "annulee" and row["cancelled_by"] == "client" and row["cancelled_at"] is not None
        listed = me.get("/api/v1/orders/").data["results"]                         # elle reste dans « Mes commandes »
        assert [o["id"] for o in listed] == [oid] and listed[0]["cancelled_by"] == "client"
        proof = mail.outbox[-1]
        assert "annulée" in proof.subject and "à votre demande, le 05/01/2026 à 09:00" in proof.body and "Rien n'a été débité" in proof.body

    def test_restaurant_cancellation_names_the_restaurant(self, me, api_client, restaurateur_user, restaurant, dish):
        oid = order(me, restaurant, dish, TODAY).data["id"]
        mail.outbox.clear()
        api_client.force_authenticate(restaurateur_user)
        assert api_client.patch(f"/api/v1/orders/{oid}/cancel/", {}, format="json").status_code == 200
        saved = Order.objects.get(pk=oid)
        assert saved.cancelled_by == "restaurant" and saved.cancelled_at == NOW
        assert "annulée par Test Burger" in mail.outbox[-1].body
