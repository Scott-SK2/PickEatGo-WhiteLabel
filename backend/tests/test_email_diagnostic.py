"""E-mail de test de la console éditeur : envoi synchrone, cause et correction en cas d'échec."""
import smtplib
import socket
import ssl

import pytest
from django.core import mail

from apps.notifications import diagnostic

URL = "/api/v1/branding/instance/test-email/"
SMTP = "django.core.mail.backends.smtp.EmailBackend"


@pytest.fixture
def smtp_settings(settings):
    settings.EMAIL_BACKEND = SMTP
    settings.EMAIL_HOST = "smtp.example.test"
    settings.EMAIL_PORT = 587
    settings.EMAIL_USE_TLS = True
    settings.EMAIL_USE_SSL = False
    settings.EMAIL_HOST_USER = "identifiant"
    settings.EMAIL_HOST_PASSWORD = "cle-secrete"
    settings.DEFAULT_FROM_EMAIL = "Resto <no-reply@example.test>"
    return settings


def fail_with(monkeypatch, exc):
    def boom(self, *a, **k):
        raise exc
    monkeypatch.setattr("django.core.mail.message.EmailMessage.send", boom)


@pytest.mark.django_db
class TestEndpoint:
    def test_reserved_to_admin(self, api_client, restaurateur_user):
        assert api_client.post(URL).status_code == 401
        api_client.force_authenticate(restaurateur_user)
        assert api_client.post(URL).status_code == 403

    def test_not_configured(self, api_client, admin_user, settings):
        settings.EMAIL_HOST = ""
        settings.EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
        api_client.force_authenticate(admin_user)
        r = api_client.post(URL)
        assert r.status_code == 200 and r.data["ok"] is False
        assert "Aucun serveur d'envoi" in r.data["cause"] and "EMAIL_HOST" in r.data["remedy"]

    def test_success_goes_to_the_admin(self, api_client, admin_user, smtp_settings, monkeypatch):
        sent = []
        monkeypatch.setattr("django.core.mail.message.EmailMessage.send", lambda self, fail_silently=False: sent.append(self) or 1)
        api_client.force_authenticate(admin_user)
        r = api_client.post(URL)
        assert r.status_code == 200 and r.data["ok"] is True and r.data["to"] == admin_user.email
        assert sent[0].to == [admin_user.email] and sent[0].from_email.endswith("<no-reply@example.test>")   # même adresse que les vrais e-mails
        assert "accepté" in r.data["cause"]

    def test_custom_recipient_and_invalid_address(self, api_client, admin_user, smtp_settings, monkeypatch):
        monkeypatch.setattr("django.core.mail.message.EmailMessage.send", lambda self, fail_silently=False: 1)
        api_client.force_authenticate(admin_user)
        assert api_client.post(URL, {"to": "autre@example.test"}, format="json").data["to"] == "autre@example.test"
        assert api_client.post(URL, {"to": "pas-une-adresse"}, format="json").status_code == 400

    def test_blocked_port_points_to_2525(self, api_client, admin_user, smtp_settings, monkeypatch):
        fail_with(monkeypatch, TimeoutError("timed out"))
        api_client.force_authenticate(admin_user)
        r = api_client.post(URL)
        assert r.status_code == 200 and r.data["ok"] is False
        assert "ne répond pas sur le port 587" in r.data["cause"]
        assert "EMAIL_PORT=2525" in r.data["remedy"] and "TimeoutError" in r.data["error"]

    def test_no_secret_in_the_answer(self, api_client, admin_user, smtp_settings, monkeypatch):
        fail_with(monkeypatch, smtplib.SMTPAuthenticationError(535, b"5.7.8 Authentication failed"))
        api_client.force_authenticate(admin_user)
        r = api_client.post(URL)
        assert "cle-secrete" not in str(r.data) and "identifiant" not in str(r.data["config"])
        assert r.data["config"] == {"configured": True, "host": "smtp.example.test", "port": 587, "security": "STARTTLS",
                                    "user_set": True, "password_set": True, "from_email": "Resto <no-reply@example.test>"}

    def test_instance_info_exposes_the_email_settings(self, api_client, admin_user, single_mode, smtp_settings):
        api_client.force_authenticate(admin_user)
        email = api_client.get("/api/v1/branding/instance/").data["services"]["email"]
        assert email["host"] == "smtp.example.test" and email["port"] == 587 and "password" not in "".join(k for k in email if k != "password_set")


class TestExplain:
    CFG = {"host": "smtp.example.test", "port": 587, "from_email": "no-reply@example.test"}

    @pytest.mark.parametrize("exc, cause, remedy", [
        (smtplib.SMTPAuthenticationError(535, b"Authentication failed"), "refuse l'identifiant", "clé SMTP"),
        (smtplib.SMTPSenderRefused(550, b"Sender not allowed", "no-reply@example.test"), "550 Sender not allowed", "DEFAULT_FROM_EMAIL"),
        (smtplib.SMTPDataError(554, b"Rejected"), "554 Rejected", "expéditeur"),
        (socket.gaierror(-2, "Name or service not known"), "introuvable", "EMAIL_HOST"),
        (ssl.SSLError("wrong version number"), "connexion chiffrée", "EMAIL_USE_SSL"),
        (TimeoutError("timed out"), "ne répond pas sur le port 587", "EMAIL_PORT=2525"),
        (ConnectionRefusedError(111, "Connection refused"), "ne répond pas", "2525"),
        (OSError(101, "Network is unreachable"), "ne répond pas", "2525"),
        (smtplib.SMTPServerDisconnected("Connection unexpectedly closed"), "ne répond pas", "2525"),
        (smtplib.SMTPNotSupportedError("STARTTLS extension not supported"), "répondu par une erreur", "EMAIL_HOST"),
        (ValueError("?"), "ValueError", "EMAIL_HOST"),
    ])
    def test_each_failure_has_a_cause_and_a_remedy(self, exc, cause, remedy):
        got_cause, got_remedy = diagnostic.explain(exc, self.CFG)
        assert cause in got_cause and remedy in got_remedy

    def test_unblocked_port_does_not_blame_the_host(self):
        cause, remedy = diagnostic.explain(TimeoutError(), {**self.CFG, "port": 2525})
        assert "port 2525" in cause and "Render" not in remedy


def test_ssl_and_starttls_are_exclusive(settings):
    """Port 465 : EMAIL_USE_SSL=True ne doit pas laisser STARTTLS actif (Django refuse les deux)."""
    import importlib, os
    from unittest import mock
    import pickeatgo.settings as base
    with mock.patch.dict(os.environ, {"EMAIL_USE_SSL": "True", "EMAIL_USE_TLS": "True"}):
        reloaded = importlib.reload(base)
        assert reloaded.EMAIL_USE_SSL is True and reloaded.EMAIL_USE_TLS is False
    importlib.reload(base)
