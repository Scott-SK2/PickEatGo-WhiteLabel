"""
Prépare l'audit d'adaptation aux écrans (tools/audit-ecrans.js) — DÉVELOPPEMENT UNIQUEMENT.

Sur une instance mono-restaurant peuplée par `python manage.py seed_demo`, ce script :
  - crée quatre commandes « AUDIT » en cours (nouvelle, confirmée, en cuisine, prête) pour que le tableau de
    bord, l'écran caissier et le suivi de commande aient du contenu ;
  - crée au besoin un compte éditeur local `audit-admin@example.com` ;
  - écrit <dossier>/jetons.json : une session longue durée par rôle (client, restaurateur, éditeur), pour que
    l'audit n'ait pas à se connecter des centaines de fois, et la commande à suivre.

Usage, depuis backend/ :
    AUDIT_DIR=/chemin/vers/dossier python manage.py shell < ../tools/audit_ecrans_prepare.py

Refuse de s'exécuter hors mode DEBUG : il crée un compte éditeur et des sessions de dix heures.
"""
import json
import os
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db.models import Count
from django.utils import timezone
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import User
from apps.accounts.serializers import UserSerializer
from apps.menus.models import MenuItem
from apps.orders.models import Order, OrderItem
from apps.restaurants.models import Restaurant

if not settings.DEBUG:
    raise SystemExit("audit_ecrans_prepare : réservé au développement (DEBUG=True).")

out_dir = os.environ.get("AUDIT_DIR") or "audit-ecrans"
os.makedirs(out_dir, exist_ok=True)

restaurant = Restaurant.objects.select_related("owner").first()
if restaurant is None or not MenuItem.objects.exists():
    raise SystemExit("audit_ecrans_prepare : lancez d'abord `python manage.py seed_demo`.")
client = User.objects.filter(role="client").annotate(n=Count("orders")).order_by("-n", "email").first()   # celui qui a un historique
if client is None:
    raise SystemExit("audit_ecrans_prepare : aucun compte client (seed_demo en crée).")
admin, _ = User.objects.get_or_create(
    email="audit-admin@example.com",
    defaults={"role": "admin", "first_name": "Audit", "last_name": "Local", "is_staff": True},
)

# Commandes en cours : supprimées et recréées à chaque préparation
Order.objects.filter(note__startswith="AUDIT").delete()
items = list(MenuItem.objects.all()[:4])
today = timezone.localdate()
tracked = None
for i, (status, order_type) in enumerate([
    (Order.NEW, Order.PICKUP), (Order.CONFIRMED, Order.ON_SITE), (Order.COOKING, Order.DELIVERY), (Order.READY, Order.PICKUP),
]):
    order = Order.objects.create(
        restaurant=restaurant, client=client, order_type=order_type, status=status, pickup_date=today,
        pickup_slot="12:%02d" % (10 + 5 * i), total_price=Decimal("0"),
        note="AUDIT sans oignon, bien cuit, merci beaucoup pour la rapidité",
    )
    total = Decimal("0")
    for item in items[: 2 + i % 3]:
        qty = 1 + i % 2
        OrderItem.objects.create(order=order, menu_item=item, name=item.name, price=item.price, qty=qty)
        total += item.price * qty
    order.total_price = total
    order.save()
    if status == Order.COOKING:
        tracked = order


def session(user):
    refresh = RefreshToken.for_user(user)
    access = refresh.access_token
    access.set_exp(lifetime=timedelta(hours=10))
    return {"access": str(access), "refresh": str(refresh), "user": UserSerializer(user).data}


data = {
    "client": session(client),
    "resto": session(restaurant.owner),
    "admin": session(admin),
    "order": {"id": str(tracked.id), "number": tracked.number, "type": tracked.order_type,
              "slot": str(tracked.pickup_slot)[:5], "resto": restaurant.name},
}
path = os.path.join(out_dir, "jetons.json")
with open(path, "w", encoding="utf-8") as fh:
    json.dump(data, fh, default=str)
print(f"audit_ecrans_prepare : {path} écrit (client {client.email}, restaurateur {restaurant.owner.email}).")
