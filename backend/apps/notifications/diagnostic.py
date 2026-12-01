"""
notifications/diagnostic.py — e-mail de test et explication des échecs d'envoi.

Les e-mails de l'application partent en arrière-plan : un échec ne bloque jamais une commande, mais il
passe inaperçu. Ce module envoie un message de façon synchrone et traduit l'erreur du serveur d'envoi
en une cause et une correction lisibles (console éditeur → Instance → « Envoyer un e-mail de test »).
"""
import smtplib
import socket
import ssl

from django.conf import settings
from django.core.mail import EmailMessage, get_connection

# Ports d'envoi que Render bloque sur ses services web gratuits (25 l'est sur toutes les offres).
RENDER_BLOCKED_PORTS = (25, 465, 587)
TEST_TIMEOUT = 10          # secondes : le test est synchrone, il ne doit pas retenir le serveur plus longtemps

VARS = "EMAIL_HOST, EMAIL_PORT, EMAIL_HOST_USER, EMAIL_HOST_PASSWORD et DEFAULT_FROM_EMAIL"


def email_config():
    """Réglages d'envoi sans aucun secret (ni identifiant ni mot de passe)."""
    host = getattr(settings, "EMAIL_HOST", "") or ""
    use_ssl = bool(getattr(settings, "EMAIL_USE_SSL", False))
    use_tls = bool(getattr(settings, "EMAIL_USE_TLS", False))
    return {
        "configured": bool(host) and settings.EMAIL_BACKEND.endswith("smtp.EmailBackend"),
        "host": host,
        "port": int(getattr(settings, "EMAIL_PORT", 0) or 0),
        "security": "SSL" if use_ssl else ("STARTTLS" if use_tls else "aucune"),
        "user_set": bool(getattr(settings, "EMAIL_HOST_USER", "")),
        "password_set": bool(getattr(settings, "EMAIL_HOST_PASSWORD", "")),
        "from_email": getattr(settings, "DEFAULT_FROM_EMAIL", ""),
    }


def _smtp_text(exc):
    """Texte renvoyé par le serveur d'envoi, sans octets bruts."""
    raw = getattr(exc, "smtp_error", None)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    code = getattr(exc, "smtp_code", None)
    text = (raw or str(exc) or type(exc).__name__).strip()
    return f"{code} {text}" if code and str(code) not in text else text


def explain(exc, cfg=None):
    """(cause, correction) pour une erreur d'envoi."""
    cfg = cfg or email_config()
    host, port, sender = cfg["host"], cfg["port"], cfg["from_email"]

    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return ("Le serveur d'envoi refuse l'identifiant ou le mot de passe.",
                "EMAIL_HOST_USER doit être l'identifiant SMTP et EMAIL_HOST_PASSWORD la clé SMTP, tels que votre "
                "fournisseur les affiche (Brevo : « SMTP et API », onglet SMTP). Ce n'est ni l'adresse ou le mot de "
                "passe de votre compte, ni une clé API. Corrigez les variables du service puis redéployez.")
    if isinstance(exc, (smtplib.SMTPSenderRefused, smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError)):
        return (f"Le serveur d'envoi a refusé le message : {_smtp_text(exc)[:200]}",
                f"L'adresse d'expédition DEFAULT_FROM_EMAIL ({sender}) doit appartenir à un domaine ou à un expéditeur "
                "validé chez votre fournisseur d'envoi.")
    if isinstance(exc, socket.gaierror):
        return (f"Le serveur d'envoi « {host} » est introuvable.",
                "Vérifiez la variable EMAIL_HOST : recopiez le nom du serveur SMTP indiqué par votre fournisseur, "
                "sans espace ni « https:// ».")
    if isinstance(exc, ssl.SSLError):
        return ("La connexion chiffrée avec le serveur d'envoi a échoué.",
                "Ports 587 et 2525 : EMAIL_USE_TLS=True. Port 465 : EMAIL_USE_SSL=True (et EMAIL_USE_TLS=False).")
    unreachable = (TimeoutError, socket.timeout, ConnectionError, smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected)
    # smtplib.SMTPException hérite d'OSError : les erreurs de protocole sont écartées avant de conclure « injoignable »
    if isinstance(exc, unreachable) or (isinstance(exc, OSError) and not isinstance(exc, smtplib.SMTPException)):
        cause = f"Le serveur d'envoi {host} ne répond pas sur le port {port}."
        if port in RENDER_BLOCKED_PORTS:
            return (cause,
                    "Render bloque les ports 25, 465 et 587 sur ses services web gratuits. Mettez EMAIL_PORT=2525 "
                    "(accepté par Brevo, en gardant EMAIL_USE_TLS=True) dans les variables du service, ou passez le "
                    "service web sur une offre payante.")
        return (cause, "Vérifiez EMAIL_HOST et EMAIL_PORT auprès de votre fournisseur d'envoi.")
    if isinstance(exc, smtplib.SMTPException):
        return (f"Le serveur d'envoi a répondu par une erreur : {_smtp_text(exc)[:200]}",
                f"Vérifiez {VARS} dans les variables du service.")
    return (f"Envoi impossible : {type(exc).__name__}.", f"Vérifiez {VARS} dans les variables du service.")


def send_test_email(to, app_name="PickEatGo", from_email=None):
    """
    Envoie un e-mail de test de façon synchrone, avec le même expéditeur que les vrais messages.
    Retourne {ok, to, cause, remedy, error, config} — jamais d'exception : c'est un diagnostic.
    """
    cfg = email_config()
    result = {"ok": False, "to": to, "cause": "", "remedy": "", "error": "", "config": cfg}
    if not cfg["configured"]:
        result["cause"] = "Aucun serveur d'envoi n'est configuré : les e-mails sont seulement écrits dans les journaux du service."
        result["remedy"] = f"Renseignez {VARS} dans les variables du service, puis redéployez."
        return result
    try:
        connection = get_connection(timeout=min(int(getattr(settings, "EMAIL_TIMEOUT", TEST_TIMEOUT) or TEST_TIMEOUT), TEST_TIMEOUT))
        EmailMessage(
            subject=f"[{app_name}] E-mail de test",
            body=(f"Ceci est un e-mail de test envoyé depuis la console {app_name}.\n\n"
                  "Si vous le lisez, l'envoi des e-mails fonctionne : réinitialisation de mot de passe, "
                  "confirmations de commande et rapports partent normalement.\n"),
            from_email=from_email or settings.DEFAULT_FROM_EMAIL, to=[to], connection=connection,
        ).send(fail_silently=False)
    except Exception as exc:      # diagnostic : toute erreur devient une explication
        result["error"] = f"{type(exc).__name__}: {_smtp_text(exc)}"[:300]
        result["cause"], result["remedy"] = explain(exc, cfg)
        return result
    result["ok"] = True
    result["cause"] = f"Message accepté par le serveur d'envoi pour {to}."
    result["remedy"] = ("S'il n'arrive pas dans les deux minutes, regardez les courriers indésirables, puis le journal "
                        "d'envoi de votre fournisseur (Brevo : Transactionnel → Logs) : un expéditeur non validé y est signalé.")
    return result
