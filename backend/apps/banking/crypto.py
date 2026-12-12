"""
banking/crypto.py — chiffrement des jetons bancaires au repos.

Un jeton de rafraîchissement Ponto donne accès aux comptes bancaires du restaurateur : il n'est jamais stocké
en clair. La clé vient de BANK_TOKEN_KEY (recommandé) ou, à défaut, est dérivée de SECRET_KEY. Changer la clé
rend les connexions existantes illisibles : les restaurateurs concernés doivent simplement se reconnecter.
"""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _fernet():
    secret = (getattr(settings, "BANK_TOKEN_KEY", "") or settings.SECRET_KEY).encode()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"pickeatgo-bank-tokens:" + secret).digest()))


def encrypt(value):
    return _fernet().encrypt(value.encode()).decode() if value else ""


def decrypt(value):
    """Retourne "" si la valeur est vide ou illisible (clé changée)."""
    if not value:
        return ""
    try:
        return _fernet().decrypt(value.encode()).decode()
    except (InvalidToken, ValueError):
        return ""
