"""
banking/models.py — connexion bancaire du restaurant via Ponto Connect (Isabel).

  BankConnection   lien entre un restaurant et son organisation Ponto (jetons chiffrés, état)
  BankAccount      compte bancaire que le restaurateur a autorisé dans Ponto (solde, IBAN)
  BankTransaction  mouvement importé (montant signé : positif = entrée, négatif = sortie)
  BankAuthRequest  demande d'autorisation en cours (état OAuth2 et vérificateur PKCE, usage unique)
"""
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

REFRESH_TOKEN_LIFETIME = timedelta(days=90)      # un jeton de rafraîchissement inutilisé expire après 90 jours
AUTH_REQUEST_LIFETIME = timedelta(minutes=20)


class BankConnection(models.Model):
    ACTIVE, EXPIRED, ERROR = "active", "expired", "error"
    STATUS_CHOICES = [(ACTIVE, "Active"), (EXPIRED, "À reconnecter"), (ERROR, "En erreur")]

    restaurant = models.OneToOneField("restaurants.Restaurant", on_delete=models.CASCADE, related_name="bank_connection")
    organization_id = models.CharField(max_length=64, blank=True)       # identifiant de l'organisation dans Ponto (« sub »)
    organization_name = models.CharField(max_length=200, blank=True)
    scope = models.CharField(max_length=120, blank=True)
    refresh_token_enc = models.TextField(blank=True)
    access_token_enc = models.TextField(blank=True)
    access_expires_at = models.DateTimeField(null=True, blank=True)
    refreshed_at = models.DateTimeField(null=True, blank=True)         # dernier renouvellement du jeton de rafraîchissement
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=ACTIVE)
    last_error = models.CharField(max_length=300, blank=True)
    connected_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    connected_at = models.DateTimeField(auto_now_add=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    reminder_sent_at = models.DateTimeField(null=True, blank=True)     # rappel « autorisation bientôt expirée » déjà envoyé

    class Meta:
        db_table = "bank_connections"

    def __str__(self):
        return f"Banque {self.restaurant_id} ({self.status})"

    @property
    def refresh_expires_at(self):
        return self.refreshed_at + REFRESH_TOKEN_LIFETIME if self.refreshed_at else None


class BankAccount(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    connection = models.ForeignKey(BankConnection, on_delete=models.CASCADE, related_name="accounts")
    ponto_id = models.CharField(max_length=64)
    reference = models.CharField(max_length=64, blank=True)             # IBAN le plus souvent
    reference_type = models.CharField(max_length=20, blank=True)
    description = models.CharField(max_length=200, blank=True)
    product = models.CharField(max_length=120, blank=True)
    holder_name = models.CharField(max_length=200, blank=True)
    institution_name = models.CharField(max_length=120, blank=True)
    currency = models.CharField(max_length=8, default="EUR")
    current_balance = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    available_balance = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    synchronized_at = models.DateTimeField(null=True, blank=True)       # dernière lecture réussie auprès de la banque (par Ponto)
    authorization_expires_at = models.DateTimeField(null=True, blank=True)   # la banque redemandera l'accord du titulaire à cette date
    availability = models.CharField(max_length=30, blank=True)
    is_active = models.BooleanField(default=True)                       # False : retiré de l'autorisation dans Ponto
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "bank_accounts"
        ordering = ["description", "reference"]
        constraints = [models.UniqueConstraint(fields=["connection", "ponto_id"], name="bank_account_unique_per_connection")]

    def __str__(self):
        return self.reference or self.description or str(self.id)


class BankTransaction(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    account = models.ForeignKey(BankAccount, on_delete=models.CASCADE, related_name="transactions")
    ponto_id = models.CharField(max_length=64)
    amount = models.DecimalField(max_digits=14, decimal_places=2)       # signé : positif = entrée, négatif = sortie
    currency = models.CharField(max_length=8, default="EUR")
    value_date = models.DateField(null=True, blank=True)
    execution_date = models.DateField(null=True, blank=True)
    description = models.CharField(max_length=300, blank=True)
    counterpart_name = models.CharField(max_length=200, blank=True)
    counterpart_reference = models.CharField(max_length=64, blank=True)
    remittance_information = models.CharField(max_length=300, blank=True)
    remittance_information_type = models.CharField(max_length=30, blank=True)
    bank_transaction_code = models.CharField(max_length=40, blank=True)
    additional_information = models.CharField(max_length=300, blank=True)
    imported_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "bank_transactions"
        ordering = ["-execution_date", "-imported_at"]
        constraints = [models.UniqueConstraint(fields=["account", "ponto_id"], name="bank_transaction_unique_per_account")]
        indexes = [models.Index(fields=["account", "execution_date"])]

    @property
    def date(self):
        return self.execution_date or self.value_date


class BankAuthRequest(models.Model):
    """Demande d'autorisation en cours : relie le retour de Ponto (state) au restaurant et au vérificateur PKCE."""
    state = models.CharField(max_length=80, unique=True)
    code_verifier = models.CharField(max_length=128)
    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="+")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "bank_auth_requests"

    @property
    def is_valid(self):
        return self.used_at is None and timezone.now() - self.created_at <= AUTH_REQUEST_LIFETIME
