"""
notifications/emails.py — e-mails transactionnels (confirmation de commande,
commande prête, réinitialisation de mot de passe).

Sans EMAIL_HOST, Django affiche les messages dans la console. L'envoi lié aux
commandes se fait dans un thread (EMAIL_SYNC=True force l'envoi immédiat, utile en test).

Marque : chaque message est signé du nom de l'application (contexte « brand ») : PickEatGo
en mode plateforme, le nom du restaurant en mode mono-restaurant, avec la mention
« propulsé par PickEatGo » selon le réglage POWERED_BY_BADGE.
"""
import logging
import threading

from django.conf import settings
from django.core.mail import send_mail

from apps.tenant.brand import brand_context, subject as brand_subject

log = logging.getLogger(__name__)


def _send(subject, body, to, sync=None, from_email=None):
    if not to:
        return
    if sync is None:
        sync = getattr(settings, "EMAIL_SYNC", False)
    sender = from_email or settings.DEFAULT_FROM_EMAIL

    def run():
        try:
            send_mail(subject, body, sender, [to], fail_silently=False)
        except Exception as e:      # SMTP indisponible : on ne bloque jamais la commande, mais l'échec est tracé
            # Visible dans la console éditeur → Instance → journal technique (identifiants refusés, expéditeur non autorisé, port bloqué…)
            log.warning("E-mail non envoyé à %s (%s) : %s: %s", to, subject, type(e).__name__, e)

    if sync:
        run()
    else:
        threading.Thread(target=run, daemon=True).start()


def _order_lines(order):
    return "\n".join(f"  {l.qty}× {l.name} — {l.price * l.qty:.2f} €" for l in order.items.all())


def _ctx(order=None):
    """Contexte de marque ; en mode single le restaurant de la commande est celui de l'instance."""
    return brand_context(order.restaurant if order is not None and order.restaurant_id else None)


def _when(order, word):
    """« à 12:30 » aujourd'hui ; « le mer. 25/12 à 12:30 » pour une commande passée à l'avance."""
    label = order.pickup_label
    return f"le {label}" if " à " in label else f"{word} {label}"


def order_confirmation(order):
    """Récapitulatif envoyé au client dès la commande passée."""
    if not order.client or not order.client.email:
        return
    brand = _ctx(order)
    resto = order.restaurant.name if order.restaurant else "le restaurant"
    lines = [f"Bonjour {order.client.first_name},", "",
             f"Votre commande #{order.number} chez {resto} est enregistrée.",
             (f"Livraison prévue {_when(order, 'vers')} à : {order.delivery_address}." if order.order_type == "livraison"
              else f"Retrait prévu {_when(order, 'à')} ({'sur place' if order.order_type == 'sur_place' else 'à emporter'})."), "",
             _order_lines(order)]
    if order.discount_amount:
        lines += [f"  {order.discount_label} : −{order.discount_amount:.2f} €"]
    if order.delivery_fee:
        lines += [f"  Frais de livraison : {order.delivery_fee:.2f} €"]
    lines += [f"  Total : {order.total_price:.2f} €", ""]
    if order.note:
        lines += [f"Votre note : {order.note}", ""]
    lines += [f"Vous recevrez un e-mail quand elle sera prête. Suivi en direct sur {brand['app_name']}.", "", "Bon appétit !", brand["signature"]]
    _send(brand_subject(f"Commande #{order.number} enregistrée — {resto}", brand), "\n".join(lines), order.client.email,
          from_email=brand["from_email"])


def order_cancelled(order):
    """Trace écrite d'une annulation : qui a annulé, quand, et ce qu'il advient du paiement par carte."""
    if not order.client or not order.client.email:
        return
    from django.utils import timezone
    brand = _ctx(order)
    resto = order.restaurant.name if order.restaurant else "le restaurant"
    when = timezone.localtime(order.cancelled_at or timezone.now()).strftime("%d/%m/%Y à %H:%M")
    who = "à votre demande" if order.cancelled_by == "client" else f"par {resto}"
    lines = [f"Bonjour {order.client.first_name},", "",
             f"Votre commande #{order.number} chez {resto} a été annulée {who}, le {when}.", "",
             _order_lines(order), f"  Total : {order.total_price:.2f} €", ""]
    if order.payment_status == "remboursee":
        lines += ["Votre paiement par carte est remboursé intégralement. Il réapparaît sur votre compte sous quelques jours ouvrables.", ""]
    elif order.payment_status == "payee":
        lines += ["Votre paiement par carte sera remboursé par le restaurant. Contactez-le si le remboursement tarde.", ""]
    else:
        lines += ["Rien n'a été débité.", ""]
    lines += [f"Cette commande reste visible dans « Mes commandes » sur {brand['app_name']}.", "", brand["signature"]]
    _send(brand_subject(f"Commande #{order.number} annulée — {resto}", brand), "\n".join(lines), order.client.email,
          from_email=brand["from_email"])


def order_ready(order):
    if not order.client or not order.client.email:
        return
    brand = _ctx(order)
    resto = order.restaurant.name if order.restaurant else "le restaurant"
    addr = f"{order.restaurant.address}" if order.restaurant and order.restaurant.address else ""
    body = (f"Bonjour {order.client.first_name},\n\n"
            f"Votre commande #{order.number} est prête chez {resto}.\n"
            + (f"Adresse : {addr}\n" if addr else "")
            + f"\nÀ tout de suite !\n{brand['signature']}")
    _send(brand_subject(f"Votre commande #{order.number} est prête 🎉", brand), body, order.client.email, from_email=brand["from_email"])


def password_reset(user, link):
    brand = brand_context()
    body = (f"Bonjour {user.first_name},\n\n"
            f"Vous avez demandé à réinitialiser votre mot de passe {brand['app_name']}.\n"
            f"Cliquez sur ce lien (valable quelques heures) :\n\n{link}\n\n"
            f"Si vous n'êtes pas à l'origine de cette demande, ignorez simplement cet e-mail.\n\n{brand['signature']}")
    _send(brand_subject("Réinitialisation de votre mot de passe", brand), body, user.email, sync=True, from_email=brand["from_email"])


def bank_reminder(connection, kind, expires_at=None):
    """Rappel au titulaire : accord bancaire bientôt expiré (« expiring ») ou connexion à refaire (« reconnect »)."""
    restaurant = connection.restaurant
    owner = restaurant.owner
    if not owner or not owner.email:
        return
    brand = brand_context(restaurant)
    link = f"{settings.FRONTEND_URL.rstrip('/')}/dashboard#sales"
    if kind == "expiring":
        when = f" le {expires_at:%d/%m/%Y}" if expires_at else " dans quelques jours"
        title = "Votre banque va redemander votre accord"
        text = (f"L'accord que vous avez donné à votre banque pour partager vos mouvements arrive à échéance{when}. "
                "Les banques demandent de le renouveler régulièrement.\n\n"
                "Pour ne pas interrompre l'import, ouvrez la rubrique Banque et renouvelez l'accord :")
    else:
        title = "La connexion à votre banque doit être refaite"
        text = ("L'application ne peut plus lire vos mouvements bancaires : l'autorisation a expiré ou a été retirée. "
                "Vos mouvements déjà importés restent consultables.\n\nPour reprendre l'import, reconnectez votre banque :")
    body = f"Bonjour {owner.first_name},\n\n{text}\n\n{link}\n\n{brand['signature']}"
    _send(brand_subject(title, brand), body, owner.email, sync=True, from_email=brand["from_email"])

