from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0009_accounting_vat"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="payment_status",
            field=models.CharField(blank=True, choices=[("en_attente", "Paiement en attente"), ("payee", "Payée en ligne"), ("remboursee", "Remboursée"), ("abandonnee", "Paiement abandonné")], db_index=True, default="", max_length=12),
        ),
    ]
