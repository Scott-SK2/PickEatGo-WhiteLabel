"""
Commande : python manage.py bank_sync [--dry-run]

Pour chaque restaurant dont la banque est connectée (Ponto Connect) :
  - importe les nouveaux mouvements (Ponto relit lui-même les banques quatre fois par jour) ;
  - renouvelle le jeton d'accès, ce qui garde la connexion vivante (elle expire après 90 jours sans usage) ;
  - prévient le titulaire par e-mail quand l'accord donné à sa banque arrive à échéance dans les 7 jours, ou
    quand la connexion doit être refaite (une fois par semaine au plus).
À planifier une fois par jour. Pour ne pas ajouter de tâche planifiée, l'enchaîner à une tâche existante :
    python manage.py stock_digest ; python manage.py bank_sync
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.banking import ponto, services
from apps.banking.models import BankConnection
from apps.notifications.emails import bank_reminder

REMINDER_DAYS = 7


class Command(BaseCommand):
    help = "Importe les mouvements bancaires et rappelle les autorisations qui arrivent à échéance"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Affiche l'état des connexions sans appeler Ponto ni envoyer d'e-mail")

    def handle(self, *args, **options):
        if not ponto.is_configured():
            self.stdout.write("bank_sync : connexion bancaire non configurée (" + ", ".join(ponto.missing_settings()) + "), rien à faire.")
            return
        now = timezone.now()
        synced = reminded = 0
        for conn in BankConnection.objects.select_related("restaurant__owner"):
            name = conn.restaurant.name
            if options["dry_run"]:
                self.stdout.write(f"--- {name} : {conn.get_status_display()}, {conn.accounts.filter(is_active=True).count()} compte(s), dernière lecture {conn.last_sync_at or 'jamais'}")
                continue
            if conn.status == BankConnection.ACTIVE:
                try:
                    result = services.sync(conn)
                    synced += 1
                    self.stdout.write(f"{name} : {result['new_transactions']} nouveau(x) mouvement(s)")
                except services.BankError as exc:
                    self.stderr.write(f"{name} : {exc}")
                conn.refresh_from_db()
            # Rappels
            expirations = [a.authorization_expires_at for a in conn.accounts.filter(is_active=True) if a.authorization_expires_at]
            soon = min(expirations) if expirations else None
            kind = "reconnect" if conn.status != BankConnection.ACTIVE else ("expiring" if soon and soon - now <= timedelta(days=REMINDER_DAYS) else None)
            if kind and (conn.reminder_sent_at is None or now - conn.reminder_sent_at >= timedelta(days=REMINDER_DAYS)):
                bank_reminder(conn, kind, soon)
                conn.reminder_sent_at = now
                conn.save(update_fields=["reminder_sent_at"])
                reminded += 1
        if not options["dry_run"]:
            self.stdout.write(self.style.SUCCESS(f"bank_sync : {synced} connexion(s) synchronisée(s), {reminded} rappel(s) envoyé(s)."))
