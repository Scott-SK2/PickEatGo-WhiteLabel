"""billing/signals.py — un nouveau restaurant reçoit sa période d'essai."""
from datetime import timedelta

from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

from apps.restaurants.models import Restaurant

from .models import BillingSettings, Subscription


@receiver(post_save, sender=Restaurant)
def start_trial(sender, instance, created, raw=False, **kwargs):
    if not created or raw:
        return
    days = BillingSettings.load().trial_days
    defaults = {"source": Subscription.MANUAL, "status": Subscription.NONE}
    if days:
        defaults.update(status=Subscription.TRIALING, manual_until=timezone.localdate() + timedelta(days=days),
                        note=f"Période d'essai de {days} jours.")
    Subscription.objects.get_or_create(restaurant=instance, defaults=defaults)
