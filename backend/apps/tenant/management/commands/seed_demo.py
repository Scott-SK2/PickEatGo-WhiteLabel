"""
python manage.py seed_demo [--name "Burger House"] [--no-sales] [--force]

Remplit l'instance avec un contenu de démonstration, pour les rendez-vous commerciaux : identité et logo,
textes d'accueil, mentions légales fictives, carte avec photos et options, livraison, fidélité, code promo,
équipe (codes PIN) et, sauf --no-sales, deux semaines de ventes avec avis clients pour que le tableau de
bord et le rapport comptable ne soient pas vides.

À lancer dans le shell du service, après bootstrap_tenant. La commande refuse de s'exécuter si le
restaurant a déjà des plats (elle n'est pas faite pour un restaurant réel) ; --force passe outre et
n'ajoute que ce qui manque. Rien n'est supprimé.
"""
import random
import uuid
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.menus.models import Category, MenuItem, MenuItemOption
from apps.orders import accounting
from apps.orders.models import Order, OrderItem, PromoCode
from apps.restaurants.models import BusinessHours, Employee, Restaurant, RestaurantPhoto
from apps.tenant.context import get_tenant_restaurant
from apps.tenant.icons import build_icons, normalize_share_image
from apps.tenant.models import Branding

ASSETS = Path(__file__).resolve().parents[2] / "demo_assets"

# (catégorie, nom, prix, description, allergènes, photo, mis en avant, TVA propre, options)
MENU = [
    ("Entrées", "Velouté de tomates rôties", "6.50", "Tomates rôties au four, basilic frais, filet de crème et croûtons maison.", "lactose, gluten", "soupe", False, None, []),
    ("Entrées", "Frites maison au parmesan", "4.80", "Frites fraîches coupées sur place, parmesan râpé, persil et sauce au choix.", "lactose", "frites", True, None,
     [("Mayonnaise maison", "0"), ("Sauce andalouse", "0"), ("Sauce truffe", "1.00")]),
    ("Plats", "Burger Signature", "13.90", "Double steak haché, cheddar affiné, pickles, oignon rouge et sauce maison dans un pain brioché.", "gluten, lactose, œuf, moutarde", "burger", True, None,
     [("Bacon croustillant", "1.50"), ("Double cheddar", "1.00"), ("Sans oignon", "0")]),
    ("Plats", "Crispy Chicken", "12.50", "Filet de poulet pané croustillant, coleslaw, cornichons et sauce épicée douce.", "gluten, œuf, moutarde", "chicken", False, None,
     [("Sauce piquante", "0"), ("Supplément fromage", "1.00")]),
    ("Plats", "Penne à la bolognaise", "11.90", "Sauce mijotée six heures, bœuf belge, parmesan fraîchement râpé.", "gluten, lactose, céleri", "pates", False, None,
     [("Parmesan en plus", "0.80")]),
    ("Plats", "Bowl du jardin", "11.50", "Avocat, pois chiches, patate douce rôtie, tomates cerises, chou rouge et vinaigrette citron.", "sésame", "salade", True, None,
     [("Poulet grillé", "2.50"), ("Feta", "1.50")]),
    ("Desserts", "Brownie fondant", "5.50", "Chocolat noir 70 %, noix de pécan, servi tiède.", "gluten, lactose, œuf, fruits à coque", "brownie", False, None, []),
    ("Desserts", "Tiramisu maison", "5.90", "Mascarpone, café espresso et cacao amer, préparé chaque matin.", "gluten, lactose, œuf", "tiramisu", True, None, []),
    ("Boissons", "Limonade menthe citron vert", "3.90", "Citron vert pressé, menthe fraîche, eau pétillante. 33 cl.", "", "limonade", False, None, []),
    ("Boissons", "Bière blonde pression", "4.20", "Bière belge à la pression. 25 cl. L'abus d'alcool est dangereux pour la santé.", "gluten", "biere", False, "21", []),
]

REVIEWS = [
    (5, "Commande prête à l'heure pile, burger excellent. On reviendra !"),
    (5, "Très pratique de commander avant d'arriver, plus d'attente au comptoir."),
    (4, "Frites au parmesan délicieuses. Portion généreuse."),
    (5, "Livraison rapide et encore chaud. Le tiramisu vaut le détour."),
    (4, "Bon rapport qualité-prix, l'application est simple à utiliser."),
    (5, "Le bowl est frais et copieux. Service souriant."),
]


def _asset(name):
    return (ASSETS / f"{name}.jpg").read_bytes()


def _store_image(data, folder, public_id, field_file, filename):
    """Envoie l'image sur Cloudinary (identifiant renvoyé) ou, sans Cloudinary, l'enregistre en local."""
    from apps.menus.views import cloudinary_upload
    remote = cloudinary_upload(ContentFile(data, name=filename), folder, public_id)
    if remote:
        return remote
    field_file.save(filename, ContentFile(data), save=False)
    return field_file.name


def _logo_png(name, color="#FF6B2C"):
    """Logo de démonstration : initiales blanches sur un carré arrondi à la couleur de la marque."""
    from PIL import Image, ImageDraw, ImageFont
    size = 600
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    rgb = tuple(int(color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=130, fill=rgb + (255,))
    initials = "".join(w[0] for w in name.split()[:2]).upper() or "R"
    try:
        font = ImageFont.load_default(size=270 if len(initials) > 1 else 330)
    except TypeError:       # Pillow ancien : police par défaut sans taille
        font = ImageFont.load_default()
    box = draw.textbbox((0, 0), initials, font=font)
    draw.text(((size - (box[2] - box[0])) / 2 - box[0], (size - (box[3] - box[1])) / 2 - box[1]), initials, font=font, fill="white")
    out = BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


class Command(BaseCommand):
    help = "Contenu de démonstration (carte, photos, marque, équipe, ventes) pour une instance de présentation"

    def add_arguments(self, parser):
        parser.add_argument("--name", default="", help="Renomme le restaurant et l'application (ex. « Burger House »)")
        parser.add_argument("--restaurant-id", default="", help="Restaurant à remplir (défaut : celui de l'instance)")
        parser.add_argument("--no-sales", action="store_true", help="Ne crée pas les ventes ni les avis de démonstration")
        parser.add_argument("--force", action="store_true", help="S'exécute même si le restaurant a déjà des plats (n'ajoute que ce qui manque)")

    def handle(self, *args, **o):
        restaurant = Restaurant.objects.filter(pk=o["restaurant_id"]).first() if o["restaurant_id"] else get_tenant_restaurant()
        if restaurant is None:
            raise CommandError("Aucun restaurant à remplir : lancez d'abord bootstrap_tenant et renseignez TENANT_RESTAURANT_ID, ou passez --restaurant-id.")
        if MenuItem.objects.filter(category__restaurant=restaurant).exists() and not o["force"]:
            raise CommandError(f"« {restaurant.name} » a déjà des plats : cette commande est réservée aux instances de démonstration. "
                               "Ajoutez --force pour compléter malgré tout (rien n'est supprimé).")
        with transaction.atomic():
            self._identity(restaurant, o["name"].strip())
            items = self._menu(restaurant)
            self._commerce(restaurant)
            pins = self._team(restaurant)
            sales = 0 if o["no_sales"] else self._sales(restaurant, items)
        try:
            from apps.tenant.signals import invalidate_branding_cache
            invalidate_branding_cache()
        except Exception:
            pass
        self.stdout.write(self.style.SUCCESS(f"Démonstration prête : « {restaurant.name} », {len(items)} plats, {sales} vente(s) d'exemple."))
        self.stdout.write("  Code promo : BIENVENUE10 (-10 %) · Fidélité : 5 commandes → -10 %")
        self.stdout.write(f"  Codes PIN du mode caissier : {', '.join(f'{n} {p}' for n, p in pins)}")
        self.stdout.write("  Tout est modifiable dans le tableau de bord (Menu, Paramètres, Mon application).")

    # ── Identité, marque, lieu ────────────────────────────────────────────────
    def _identity(self, r, name):
        if name:
            r.name = name[:100]
        r.description = r.description or "Cuisine maison préparée à la commande, avec des produits frais livrés chaque matin. Commandez en ligne, c'est prêt à l'heure que vous choisissez."
        r.cuisine = r.cuisine or ["Américain", "Belge"]
        r.email = r.email or "bonjour@example.com"
        r.is_open = True
        r.prep_time_avg = 15
        r.allow_on_site = r.allow_pickup = r.allow_delivery = True
        r.delivery_fee_mode, r.delivery_fee = "fixed", Decimal("2.50")
        r.delivery_min_order, r.delivery_free_above = Decimal("15"), Decimal("40")
        r.delivery_info = r.delivery_info or "Livraison dans un rayon de 5 km, en 30 à 45 minutes."
        r.loyalty_enabled, r.loyalty_target, r.loyalty_reward_type, r.loyalty_reward_value = True, 5, "percent", Decimal("10")
        r.vat_number = r.vat_number or "BE 0000.000.000"
        r.receipt_footer = r.receipt_footer or "Merci et à bientôt !"
        if not r.logo:
            r.logo = _store_image(_logo_png(r.name), "restaurants/logos", f"{r.id}-{uuid.uuid4().hex[:8]}", r.logo, "logo-demo.png")
        if not r.banner:
            r.banner = _store_image(_asset("lieu"), "restaurants/banners", f"{r.id}-{uuid.uuid4().hex[:8]}", r.banner, "banniere-demo.jpg")
        r.save()
        if not BusinessHours.objects.filter(restaurant=r).exists():
            for d in range(7):
                BusinessHours.objects.create(restaurant=r, day_of_week=d, is_open=True, open_time="11:30", close_time="22:30" if d >= 5 else "22:00")
        if not r.gallery.exists():
            photo = RestaurantPhoto(restaurant=r, caption="La salle", order=0)
            photo.image = _store_image(_asset("lieu"), f"restaurants/{r.id}/gallery", str(uuid.uuid4()), photo.image, "salle-demo.jpg")
            photo.save()

        b = Branding.for_restaurant(r)
        if name:
            b.app_name, b.short_name = name[:40], name[:12].strip()
        b.tagline = b.tagline or "Le goût du fait maison, prêt quand vous arrivez"
        b.welcome_text = b.welcome_text or "Commandez en quelques secondes, choisissez votre heure, nous préparons à la minute."
        b.social_links = b.social_links or {"instagram": "https://instagram.com", "facebook": "https://facebook.com"}
        b.legal_name = b.legal_name or f"{r.name} SRL (société fictive de démonstration)"
        b.company_number = b.company_number or "0000.000.000"
        b.vat_number = b.vat_number or "BE 0000.000.000"
        b.legal_address = b.legal_address or (r.address or "Rue de la Démonstration 1, 1000 Bruxelles")
        b.publisher = b.publisher or "Responsable de démonstration"
        b.terms_text = b.terms_text or ("Application de démonstration : aucune commande passée ici n'est préparée ni facturée.\n\n"
                                        "Dans une application réelle, cette page présente les conditions de commande du restaurant : prix, paiement, retrait, livraison, annulation et réclamations.")
        b.privacy_text = b.privacy_text or ("Application de démonstration : les comptes créés ici servent uniquement à présenter le produit.\n\n"
                                            "Dans une application réelle, cette page décrit les données collectées, leur finalité, leur durée de conservation et les droits des clients.")
        if not b.icon_192:
            logo = _logo_png(r.name, b.theme_color or "#FF6B2C")
            for field, data in build_icons(logo, bg=b.theme_color or "#FF6B2C").items():
                key = f"{field.replace('_', '-')}-{uuid.uuid4().hex[:8]}"
                setattr(b, field, _store_image(data, f"branding/{r.id}", key, getattr(b, field), f"{key}.png"))
        if not b.share_image:
            key = f"share-image-{uuid.uuid4().hex[:8]}"
            b.share_image = _store_image(normalize_share_image(_asset("lieu")), f"branding/{r.id}", key, b.share_image, f"{key}.jpg")
        b.save()

    # ── Carte ─────────────────────────────────────────────────────────────────
    def _menu(self, r):
        cats = {c.name: c for c in Category.objects.filter(restaurant=r)}
        items = []
        for order, (cat_name, name, price, desc, allergens, photo, featured, vat, options) in enumerate(MENU):
            cat = cats.get(cat_name) or Category.objects.create(restaurant=r, name=cat_name, order=len(cats))
            cats[cat_name] = cat
            item = MenuItem.objects.filter(category__restaurant=r, name=name).first()
            if item is None:
                item = MenuItem.objects.create(category=cat, name=name, price=Decimal(price), description=desc, allergens=allergens,
                                               is_featured=featured, vat_rate=Decimal(vat) if vat else None, order=order, is_available=True)
                item.image = _store_image(_asset(photo), f"menus/{r.id}", f"{item.id}-{uuid.uuid4().hex[:8]}", item.image, f"{photo}.jpg")
                item.image_alt = name
                item.save(update_fields=["image", "image_alt"])
                for label, extra in options:
                    MenuItemOption.objects.create(item=item, label=label, extra_price=Decimal(extra))
            items.append(item)
        return items

    def _commerce(self, r):
        PromoCode.objects.get_or_create(restaurant=r, code="BIENVENUE10", defaults={"kind": PromoCode.PERCENT, "value": Decimal("10")})

    def _team(self, r):
        pins = []
        for name, role, pin in (("Sarah", Employee.CASHIER, "4826"), ("Marco", Employee.MANAGER, "7391")):
            emp = Employee.objects.filter(restaurant=r, name=name).first()
            if emp is None:
                emp = Employee(restaurant=r, name=name, role=role)
                emp.set_pin(pin)
                emp.save()
                pins.append((f"{name} ({emp.get_role_display().lower()})", pin))
        return pins or [("déjà créés", "inchangés")]

    # ── Ventes et avis d'exemple ──────────────────────────────────────────────
    def _sales(self, r, items):
        if Order.objects.filter(restaurant=r).exists():
            return 0
        rng = random.Random(2026)
        clients = []
        for first, last in (("Camille", "Leroy"), ("Thomas", "Peeters"), ("Inès", "Dubois"), ("Lucas", "Janssens")):
            email = f"demo-{first.lower()}@example.com".replace("è", "e")
            user = User.objects.filter(email=email).first()
            if user is None:
                user = User.objects.create_user(email=email, password=None, first_name=first, last_name=last, role=User.CLIENT)
            clients.append(user)
        cashier = Employee.objects.filter(restaurant=r, role=Employee.CASHIER).first()
        reviews = list(REVIEWS)
        today = timezone.localdate()
        count = 0
        for back in range(14, 0, -1):
            day = today - timedelta(days=back)
            for _ in range(rng.randint(5, 11)):
                order_type = rng.choice([Order.PICKUP, Order.PICKUP, Order.ON_SITE, Order.DELIVERY, Order.COUNTER])
                counter = order_type == Order.COUNTER
                when = timezone.make_aware(timezone.datetime(day.year, day.month, day.day, rng.choice([12, 12, 13, 18, 19, 19, 20]), rng.randint(0, 59)))
                order = Order.objects.create(
                    restaurant=r, client=None if counter else rng.choice(clients), created_by=r.owner if counter else None,
                    employee=cashier if counter or rng.random() < 0.4 else None, order_type=order_type, status=Order.PICKED_UP,
                    payment_method=rng.choice([Order.PAY_CASH, Order.PAY_CARD, Order.PAY_CARD, Order.PAY_ONLINE]),
                    pickup_date=day, pickup_slot=when.time().replace(second=0), total_price=0,
                    delivery_fee=Decimal("2.50") if order_type == Order.DELIVERY else Decimal("0"),
                    delivery_address="Rue de la Démonstration 12" if order_type == Order.DELIVERY else "",
                    delivery_postcode="1000" if order_type == Order.DELIVERY else "")
                gross = Decimal(0)
                for item in rng.sample(items, rng.randint(1, 3)):
                    qty = rng.randint(1, 2)
                    OrderItem.objects.create(order=order, menu_item=item, name=item.name, price=item.price, qty=qty,
                                             vat_rate=accounting.vat_rate_for(r, order_type, item))
                    gross += item.price * qty
                updates = {"total_price": gross + order.delivery_fee, "created_at": when}
                if not counter and reviews and rng.random() < 0.2:
                    rating, comment = reviews.pop(0)
                    updates.update(client_rating=rating, client_comment=comment, rated_at=when + timedelta(hours=1))
                Order.objects.filter(pk=order.pk).update(**updates)
                count += 1
        rated = Order.objects.filter(restaurant=r, client_rating__isnull=False)
        if rated.exists():
            avg = sum(o.client_rating for o in rated) / rated.count()
            Restaurant.objects.filter(pk=r.pk).update(avg_rating=round(avg, 2), total_orders=count)
        return count
