"""
orders/notify.py — annonces d'une commande : temps réel (WebSocket), notifications push et e-mails.

Regroupées ici pour être appelées aussi bien à la création d'une commande qu'à la confirmation de son paiement en
ligne (apps.billing) : une commande payée par carte n'est annoncée au restaurant qu'une fois le paiement reçu.
Chaque canal est indépendant : l'échec de l'un n'empêche pas les autres.
"""
import json

from asgiref.sync import async_to_sync
from django.utils import timezone
from channels.layers import get_channel_layer
from rest_framework.renderers import JSONRenderer


def order_to_dict(order):
    """Convertit une commande en dict JSON-sérialisable (sans UUID natifs)."""
    from .serializers import OrderSerializer
    return json.loads(JSONRenderer().render(OrderSerializer(order).data))     # UUID, Decimal, datetime → chaînes


def notify_restaurant(order, event_type):
    async_to_sync(get_channel_layer().group_send)(f"restaurant_{order.restaurant_id}", {
        "type": "order.event", "event": event_type, "order": order_to_dict(order)})


def notify_all(order, event_type):
    """WebSocket (restaurant + client) puis notification push."""
    from apps.notifications import emails
    from apps.notifications.push import notify_order_status
    from .models import Order
    try:
        notify_restaurant(order, event_type)
    except Exception as e:
        print(f"[WS] Erreur notification restaurant: {e}")
    if not order.client_id:   # vente comptoir : pas de client à prévenir
        return
    try:
        async_to_sync(get_channel_layer().group_send)(f"client_{order.client_id}", {
            "type": "order.event", "event": event_type, "order": order_to_dict(order)})
    except Exception as e:
        print(f"[WS] Erreur notification client: {e}")
    if event_type == "status_update":
        try:
            notify_order_status(order)   # push (si le client est abonné)
        except Exception as e:
            print(f"[Push] Erreur : {e}")
        if order.status == Order.READY:
            try:
                emails.order_ready(order)
            except Exception as e:
                print(f"[Mail] Erreur prête : {e}")


def announce_new_order(order):
    """Nouvelle commande à préparer : tableau de bord du restaurant, push à ses appareils, récapitulatif au client."""
    from apps.notifications import emails
    from apps.notifications.push import notify_new_order
    try:
        notify_restaurant(order, "new_order")
    except Exception as e:
        print(f"[WS] Erreur notification new_order: {e}")
    try:
        notify_new_order(order)
    except Exception as e:
        print(f"[Push] Erreur new_order: {e}")
    try:
        emails.order_confirmation(order)
    except Exception as e:
        print(f"[Mail] Erreur confirmation: {e}")


def cancel_order(order, user=None):
    """Annule une commande : statut, stock rendu, code promo rendu. L'appelant gère le paiement et les annonces."""
    from apps.menus.stock import restore_for_order
    from .models import Order
    from .promotions import release_promo
    order.status = Order.CANCELLED
    order.cancelled_at = timezone.now()
    if user is not None:                      # sans auteur : paiement jamais abouti, la commande n'a jamais été transmise
        order.cancelled_by = Order.BY_CLIENT if user.id == order.client_id else Order.BY_RESTAURANT
    order.save(update_fields=["status", "cancelled_at", "cancelled_by", "updated_at"])
    restore_for_order(order, user=user)
    release_promo(order)
