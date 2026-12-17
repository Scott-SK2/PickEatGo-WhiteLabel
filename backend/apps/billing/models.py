"""
billing/models.py — paiement par carte des commandes et abonnement mensuel des restaurants (Stripe).

Deux circuits d'argent, qui ne se mélangent jamais :
  - Commandes : le client paie le restaurant. Le paiement est créé directement sur le compte Stripe du restaurant
    (compte connecté, « direct charge ») : l'argent ne passe pas par l'éditeur.
  - Abonnement : le restaurant paie l'éditeur, sur le compte Stripe de l'éditeur (Stripe Billing).

L'éditeur règle l'ensemble depuis le back office (BillingSettings, Plan, Subscription).
"""
import uuid
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db import models
from django.utils import timezone


class BillingSettings(models.Model):
    """Réglages d'activation de l'instance (une seule ligne, pk=1), modifiés dans le back office."""
    card_payments_enabled = models.BooleanField(default=True, help_text="Les restaurants peuvent proposer le paiement par carte en ligne")
    subscription_enforced = models.BooleanField(default=False, help_text="Sans abonnement à jour, les commandes en ligne sont suspendues")
    grace_days            = models.PositiveSmallIntegerField(default=7, help_text="Jours de tolérance après l'échéance avant la suspension")
    trial_days            = models.PositiveSmallIntegerField(default=30, help_text="Période d'essai offerte à un nouveau restaurant")
    updated_at            = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "billing_settings"
        verbose_name = "Réglages de facturation"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class Plan(models.Model):
    """Offre d'abonnement mensuel proposée aux restaurants."""
    id          = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name        = models.CharField(max_length=60)
    price       = models.DecimalField(max_digits=8, decimal_places=2, help_text="Prix par mois, en euros")
    description = models.CharField(max_length=200, blank=True)
    features    = models.JSONField(default=list, blank=True, help_text="Liste de phrases affichées sous l'offre")
    is_active   = models.BooleanField(default=True, help_text="Proposée aux restaurants")
    is_featured = models.BooleanField(default=False, help_text="Mise en avant (« la plus choisie »)")
    sort_order  = models.PositiveSmallIntegerField(default=0)
    created_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "billing_plans"
        ordering = ["sort_order", "price"]

    def __str__(self):
        return f"{self.name} ({self.price} €/mois)"


class Subscription(models.Model):
    """Abonnement d'un restaurant. Accordé à la main par l'éditeur (manual) ou payé par Stripe (stripe)."""
    MANUAL, STRIPE = "manual", "stripe"
    SOURCE_CHOICES = [(MANUAL, "Accordé par l'éditeur"), (STRIPE, "Payé par carte (Stripe)")]

    ACTIVE, TRIALING, PAST_DUE, CANCELED, INCOMPLETE, NONE = "active", "trialing", "past_due", "canceled", "incomplete", "none"
    STATUS_CHOICES = [(ACTIVE, "Actif"), (TRIALING, "Période d'essai"), (PAST_DUE, "Paiement en retard"),
                      (CANCELED, "Résilié"), (INCOMPLETE, "Paiement à finaliser"), (NONE, "Aucun")]

    restaurant  = models.OneToOneField("restaurants.Restaurant", on_delete=models.CASCADE, related_name="subscription")
    plan        = models.ForeignKey(Plan, on_delete=models.SET_NULL, null=True, blank=True, related_name="subscriptions")
    source      = models.CharField(max_length=10, choices=SOURCE_CHOICES, default=MANUAL)
    status      = models.CharField(max_length=12, choices=STATUS_CHOICES, default=NONE)
    # Manuel : à jour jusqu'à cette date incluse (vide : sans échéance)
    manual_until = models.DateField(null=True, blank=True)
    # Stripe
    stripe_customer_id     = models.CharField(max_length=64, blank=True)
    stripe_subscription_id = models.CharField(max_length=64, blank=True)
    current_period_end     = models.DateTimeField(null=True, blank=True)
    cancel_at_period_end   = models.BooleanField(default=False)
    lapsed_at   = models.DateTimeField(null=True, blank=True, help_text="Depuis quand l'abonnement Stripe n'est plus à jour")
    note        = models.TextField(blank=True)
    created_at  = models.DateTimeField(auto_now_add=True)
    updated_at  = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "billing_subscriptions"

    def __str__(self):
        return f"{self.restaurant} — {self.get_status_display()}"

    # ── État ──
    def is_current(self, today=None):
        """À jour : le restaurant peut recevoir des commandes en ligne."""
        today = today or timezone.localdate()
        if self.status not in (self.ACTIVE, self.TRIALING):
            return False
        if self.source == self.MANUAL:
            return self.manual_until is None or self.manual_until >= today
        return True

    def lapse_start(self):
        """Moment où l'abonnement a cessé d'être à jour (None s'il l'est encore) : point de départ du délai de tolérance."""
        if self.is_current():
            return None
        if self.source == self.MANUAL and self.manual_until and self.status in (self.ACTIVE, self.TRIALING):
            return timezone.make_aware(datetime.combine(self.manual_until + timedelta(days=1), time.min))
        return self.lapsed_at or self.updated_at or timezone.now()


class PaymentAccount(models.Model):
    """Compte Stripe du restaurant (compte connecté à celui de l'éditeur), sur lequel arrivent les paiements par carte."""
    restaurant        = models.OneToOneField("restaurants.Restaurant", on_delete=models.CASCADE, related_name="payment_account")
    stripe_account_id = models.CharField(max_length=64, unique=True)
    charges_enabled   = models.BooleanField(default=False)     # Stripe accepte les paiements sur ce compte
    payouts_enabled   = models.BooleanField(default=False)     # Stripe verse l'argent sur le compte bancaire
    details_submitted = models.BooleanField(default=False)     # le restaurateur a terminé le formulaire de Stripe
    requirements_due  = models.BooleanField(default=False)     # Stripe attend encore des informations
    # Choix du restaurateur
    online_enabled    = models.BooleanField(default=True, help_text="Propose le paiement par carte en ligne")
    online_required   = models.BooleanField(default=True, help_text="Le client doit payer en ligne pour commander")
    created_at        = models.DateTimeField(auto_now_add=True)
    updated_at        = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "billing_payment_accounts"

    def __str__(self):
        return f"{self.restaurant} — {self.stripe_account_id}"

    @property
    def ready(self):
        return self.charges_enabled and self.details_submitted


class OrderPayment(models.Model):
    """Paiement en ligne d'une commande (session Stripe Checkout créée sur le compte du restaurant)."""
    PENDING, PAID, REFUNDED, CANCELLED = "pending", "paid", "refunded", "cancelled"
    STATUS_CHOICES = [(PENDING, "En attente"), (PAID, "Payé"), (REFUNDED, "Remboursé"), (CANCELLED, "Abandonné")]

    id                = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order             = models.OneToOneField("orders.Order", on_delete=models.CASCADE, related_name="online_payment")
    restaurant        = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="order_payments")
    stripe_account_id = models.CharField(max_length=64)
    session_id        = models.CharField(max_length=255, unique=True)
    payment_intent_id = models.CharField(max_length=255, blank=True)
    checkout_url      = models.TextField(blank=True)
    amount            = models.DecimalField(max_digits=10, decimal_places=2)
    currency          = models.CharField(max_length=3, default="eur")
    status            = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING)
    livemode          = models.BooleanField(default=False)
    expires_at        = models.DateTimeField(null=True, blank=True)
    paid_at           = models.DateTimeField(null=True, blank=True)
    refunded_at       = models.DateTimeField(null=True, blank=True)
    refund_id         = models.CharField(max_length=255, blank=True)
    created_at        = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "billing_order_payments"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.order} — {self.amount} € — {self.get_status_display()}"

    @property
    def amount_cents(self):
        return int((Decimal(self.amount) * 100).quantize(Decimal("1")))
