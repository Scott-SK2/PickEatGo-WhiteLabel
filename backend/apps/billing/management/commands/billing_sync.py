"""
Commande : python manage.py billing_sync [--dry-run]

Filet de sécurité quotidien, pour le cas où des notifications de Stripe n'arriveraient pas :
  - relit chez Stripe l'abonnement de chaque restaurant payé par carte ;
  - relit l'état des comptes de paiement des restaurants ;
  - revérifie les paiements de commande restés en attente.
À enchaîner à une tâche planifiée quotidienne existante :
    python manage.py stock_digest ; python manage.py billing_sync
"""
from django.core.management.base import BaseCommand

from apps.billing import gateway, services
from apps.billing.models import PaymentAccount, Subscription


class Command(BaseCommand):
    help = "Relit chez Stripe les abonnements, les comptes de paiement et les paiements en attente"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Affiche l'état connu sans appeler Stripe")

    def handle(self, *args, **options):
        if not gateway.is_configured():
            self.stdout.write("billing_sync : Stripe n'est pas configuré (STRIPE_SECRET_KEY), rien à faire.")
            return
        subs = Subscription.objects.filter(source=Subscription.STRIPE).exclude(stripe_subscription_id="").select_related("restaurant")
        accounts = PaymentAccount.objects.select_related("restaurant")
        if options["dry_run"]:
            for sub in subs:
                self.stdout.write(f"--- abonnement {sub.restaurant.name} : {sub.get_status_display()}, échéance {sub.current_period_end or '—'}")
            for account in accounts:
                self.stdout.write(f"--- compte {account.restaurant.name} : {'prêt' if account.ready else 'à compléter'}")
            return
        gw, done = gateway.get_gateway(), 0
        for sub in subs:
            try:
                services.sync_subscription(sub.restaurant, gw)
                done += 1
            except services.BillingError as exc:
                self.stderr.write(f"{sub.restaurant.name} : {exc}")
        for account in accounts:
            try:
                services.refresh_account(account, gw)
            except services.BillingError as exc:
                self.stderr.write(f"{account.restaurant.name} : {exc}")
        pending = services.reconcile_stale_payments(limit=50)
        self.stdout.write(self.style.SUCCESS(f"billing_sync : {done} abonnement(s), {accounts.count()} compte(s), {pending} paiement(s) en attente revérifié(s)."))
