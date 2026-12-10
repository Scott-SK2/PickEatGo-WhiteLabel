"""Tests mot de passe (changement, réinitialisation) et e-mails transactionnels."""
import re
import pytest
from decimal import Decimal
from django.core import mail
from django.utils import timezone
from apps.menus.models import Category, MenuItem


@pytest.mark.django_db
class TestPassword:
    def test_change_password(self, api_client, client_user):
        api_client.force_authenticate(client_user)
        r = api_client.post("/api/v1/auth/change-password/", {"old_password": "wrong", "new_password": "newpass123"}, format="json")
        assert r.status_code == 400
        r = api_client.post("/api/v1/auth/change-password/", {"old_password": "pass1234", "new_password": "newpass123"}, format="json")
        assert r.status_code == 200
        client_user.refresh_from_db()
        assert client_user.check_password("newpass123")

    def test_reset_flow(self, api_client, client_user, settings):
        settings.FRONTEND_URL = "https://app.test"
        r = api_client.post("/api/v1/auth/password-reset/", {"email": "nobody@test.com"}, format="json")
        assert r.status_code == 200 and len(mail.outbox) == 0          # même réponse, pas d'e-mail
        r = api_client.post("/api/v1/auth/password-reset/", {"email": client_user.email.upper()}, format="json")
        assert r.status_code == 200 and len(mail.outbox) == 1
        link = re.search(r"https://app\.test/reset\?uid=([^&]+)&token=(\S+)", mail.outbox[0].body)
        assert link, mail.outbox[0].body
        uid, token = link.group(1), link.group(2)
        assert api_client.post("/api/v1/auth/password-reset/confirm/", {"uid": uid, "token": "bad", "new_password": "resetpass1"}, format="json").status_code == 400
        r = api_client.post("/api/v1/auth/password-reset/confirm/", {"uid": uid, "token": token, "new_password": "resetpass1"}, format="json")
        assert r.status_code == 200
        client_user.refresh_from_db()
        assert client_user.check_password("resetpass1")
        # Le lien ne sert qu'une fois
        assert api_client.post("/api/v1/auth/password-reset/confirm/", {"uid": uid, "token": token, "new_password": "again1234"}, format="json").status_code == 400


@pytest.mark.django_db
class TestTransactionalEmails:
    def test_confirmation_and_ready_emails(self, api_client, client_user, restaurant, settings):
        settings.EMAIL_SYNC = True
        cat = Category.objects.create(restaurant=restaurant, name="Plats")
        dish = MenuItem.objects.create(category=cat, name="Burger", price=Decimal("9.50"))
        api_client.force_authenticate(client_user)
        r = api_client.post("/api/v1/orders/", {"restaurant": str(restaurant.id), "order_type": "emporter", "pickup_slot": "23:59",
                                                 "pickup_date": timezone.localdate().isoformat(),
                                                 "items": [{"menu_item_id": str(dish.id), "qty": 2}]}, format="json")
        assert r.status_code == 201
        assert len(mail.outbox) == 1 and "enregistrée" in mail.outbox[0].subject and "2× Burger" in mail.outbox[0].body
        assert mail.outbox[0].to == [client_user.email]
        api_client.force_authenticate(restaurant.owner)
        for _ in range(3):
            api_client.patch(f"/api/v1/orders/{r.data['id']}/advance/", {}, format="json")
        assert len(mail.outbox) == 2 and "prête" in mail.outbox[1].subject


@pytest.mark.django_db
class TestCreateAdmin:
    def test_creates_then_idempotent(self, monkeypatch, django_user_model):
        from django.core.management import call_command
        monkeypatch.setenv("ADMIN_EMAIL", "Boss@Test.com"); monkeypatch.setenv("ADMIN_PASSWORD", "supersecret1")
        call_command("create_admin"); call_command("create_admin")
        u = django_user_model.objects.get(email="boss@test.com")
        assert u.role == "admin" and u.is_superuser and u.check_password("supersecret1")
        assert django_user_model.objects.filter(role="admin").count() == 1

    def test_reset_password_flag(self, monkeypatch, django_user_model):
        from django.core.management import call_command
        django_user_model.objects.create_superuser(email="boss@test.com", password="oldpass123", first_name="B", last_name="T")
        monkeypatch.setenv("ADMIN_EMAIL", "boss@test.com"); monkeypatch.setenv("ADMIN_PASSWORD", "newpass456")
        call_command("create_admin")
        assert django_user_model.objects.get(email="boss@test.com").check_password("oldpass123")   # sans le drapeau : inchangé
        monkeypatch.setenv("ADMIN_RESET_PASSWORD", "1")
        call_command("create_admin")
        assert django_user_model.objects.get(email="boss@test.com").check_password("newpass456")


@pytest.mark.django_db
class TestAdminResetPassword:
    """Console éditeur : « Réinitialiser le mot de passe » sur la fiche d'un utilisateur."""

    def test_admin_generates_temporary_password_and_closes_sessions(self, api_client, admin_user, client_user):
        # Session ouverte du client (jeton de rafraîchissement émis par une connexion)
        r = api_client.post("/api/v1/auth/login/", {"email": client_user.email, "password": "pass1234"}, format="json")
        assert r.status_code == 200
        old_refresh = r.data["refresh"]
        api_client.force_authenticate(admin_user)
        r = api_client.post(f"/api/v1/auth/users/{client_user.id}/reset-password/")
        assert r.status_code == 200, r.data
        temp = r.data["temporary_password"]
        assert r.data["email"] == client_user.email
        assert len(temp) == 14 and temp.count("-") == 2 and not any(c in temp for c in "0O1lI")
        client_user.refresh_from_db()
        assert client_user.check_password(temp) and not client_user.check_password("pass1234")
        # L'ancienne session ne peut plus se renouveler, le nouveau mot de passe permet de se connecter
        api_client.force_authenticate(None)
        assert api_client.post("/api/v1/auth/refresh/", {"refresh": old_refresh}, format="json").status_code == 401
        assert api_client.post("/api/v1/auth/login/", {"email": client_user.email, "password": temp}, format="json").status_code == 200
        # Deux générations successives donnent des mots de passe différents
        api_client.force_authenticate(admin_user)
        assert api_client.post(f"/api/v1/auth/users/{client_user.id}/reset-password/").data["temporary_password"] != temp

    def test_only_admin(self, api_client, restaurateur_user, client_user):
        assert api_client.post(f"/api/v1/auth/users/{client_user.id}/reset-password/").status_code == 401
        api_client.force_authenticate(restaurateur_user)
        assert api_client.post(f"/api/v1/auth/users/{client_user.id}/reset-password/").status_code == 403
        client_user.refresh_from_db()
        assert client_user.check_password("pass1234")


@pytest.mark.django_db
class TestRegisterMessages:
    """Inscription : les refus sont formulés pour un client, sans vocabulaire technique."""
    PAYLOAD = {"email": "nouveau@test.com", "first_name": "Léa", "last_name": "Martin", "phone": "+32470000000",
               "password": "motdepasse1", "password2": "motdepasse1", "role": "client"}

    def test_existing_email(self, api_client, client_user):
        r = api_client.post("/api/v1/auth/register/", {**self.PAYLOAD, "email": "CLIENT@test.com"}, format="json")   # déjà pris, casse différente
        assert r.status_code == 400
        message = " ".join(r.data["email"])
        assert "Un compte existe déjà avec cette adresse e-mail" in message and "Mot de passe oublié" in message
        assert "objet" not in message and "champ" not in message

    def test_short_password_invalid_email_and_missing_phone(self, api_client):
        r = api_client.post("/api/v1/auth/register/", {**self.PAYLOAD, "email": "pas-une-adresse", "password": "court", "password2": "court", "phone": ""}, format="json")
        assert r.status_code == 400
        assert r.data["password"] == ["Le mot de passe doit contenir au moins 8 caractères."]
        assert r.data["email"] == ["Cette adresse e-mail n'est pas valide."]
        assert r.data["phone"] == ["Indiquez votre numéro de téléphone."]

    def test_registration_still_works(self, api_client):
        r = api_client.post("/api/v1/auth/register/", self.PAYLOAD, format="json")
        assert r.status_code == 201 and r.data["user"]["email"] == "nouveau@test.com"


@pytest.mark.django_db
def test_email_failure_is_logged_not_silent(client_user, settings, caplog, monkeypatch):
    """Un envoi refusé par le serveur SMTP laisse une trace lisible dans le journal (console éditeur → Instance)."""
    import smtplib
    from apps.notifications import emails
    settings.EMAIL_SYNC = True

    def refuse(*args, **kwargs):
        raise smtplib.SMTPAuthenticationError(535, b"Authentication failed")
    monkeypatch.setattr(emails, "send_mail", refuse)
    with caplog.at_level("WARNING"):
        emails._send("Réinitialisation", "corps", client_user.email)          # ne lève pas : l'appelant n'est jamais bloqué
    assert "E-mail non envoyé à client@test.com" in caplog.text and "SMTPAuthenticationError" in caplog.text



@pytest.mark.django_db
class TestAdminChangesEmail:
    """Console éditeur : corriger l'adresse e-mail d'un compte (adresse mal saisie ou inexistante)."""

    def url(self, user):
        return f"/api/v1/auth/users/{user.id}/"

    def test_admin_only(self, api_client, restaurateur_user, client_user):
        api_client.force_authenticate(restaurateur_user)
        assert api_client.patch(self.url(client_user), {"email": "nouveau@example.com"}, format="json").status_code == 403
        client_user.refresh_from_db()
        assert client_user.email != "nouveau@example.com"

    def test_new_address_becomes_the_login(self, api_client, admin_user, restaurateur_user):
        old = restaurateur_user.email
        restaurateur_user.set_password("Mot-De-Passe-9"); restaurateur_user.save()
        api_client.force_authenticate(admin_user)
        r = api_client.patch(self.url(restaurateur_user), {"email": "  resto.corrige@example.com "}, format="json")
        assert r.status_code == 200 and r.data["email"] == "resto.corrige@example.com"
        api_client.force_authenticate(None)
        login = lambda e: api_client.post("/api/v1/auth/login/", {"email": e, "password": "Mot-De-Passe-9"}, format="json").status_code
        assert login("resto.corrige@example.com") == 200 and login(old) == 401      # le mot de passe, lui, ne change pas

    def test_address_of_another_account_is_refused(self, api_client, admin_user, restaurateur_user, client_user):
        api_client.force_authenticate(admin_user)
        for taken in (client_user.email, client_user.email.upper()):
            r = api_client.patch(self.url(restaurateur_user), {"email": taken}, format="json")
            assert r.status_code == 400 and "Un autre compte utilise déjà cette adresse" in str(r.data["email"])
        # réenregistrer sa propre adresse (changement de casse) reste permis
        assert api_client.patch(self.url(restaurateur_user), {"email": restaurateur_user.email.upper()}, format="json").status_code == 200

    def test_invalid_address_is_refused(self, api_client, admin_user, client_user):
        api_client.force_authenticate(admin_user)
        assert api_client.patch(self.url(client_user), {"email": "pas-une-adresse"}, format="json").status_code == 400
