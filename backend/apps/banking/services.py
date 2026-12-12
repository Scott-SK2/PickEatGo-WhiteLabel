"""
banking/services.py — connexion, synchronisation et déconnexion de la banque d'un restaurant.

Règles tenues ici :
  - Les jetons sont chiffrés en base (crypto.py) et jamais renvoyés à l'interface.
  - Le jeton de rafraîchissement est à usage unique : son renouvellement se fait sous verrou de ligne, et le
    nouveau jeton est enregistré avant toute autre opération.
  - Une autorisation devenue invalide (révoquée dans Ponto, expirée) fait passer la connexion à « à reconnecter » :
    les mouvements déjà importés restent consultables.
  - La déconnexion supprime l'intégration côté Ponto (arrêt de la facturation) et toutes les données bancaires locales.
"""
import logging
import secrets
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .crypto import decrypt, encrypt
from .models import AUTH_REQUEST_LIFETIME, BankAccount, BankAuthRequest, BankConnection, BankTransaction
from .ponto import PontoClient, PontoError

log = logging.getLogger(__name__)

ACCESS_MARGIN = timedelta(seconds=90)       # un jeton d'accès à moins de 90 s de sa fin est renouvelé
FIRST_IMPORT_PAGES = 50                      # 100 mouvements par page : jusqu'à 5 000 mouvements au premier import
SYNC_PAGES = 50                              # borne haute ; l'import s'arrête bien avant quand la liste est triée du plus récent au plus ancien


class BankError(Exception):
    """Erreur présentable au restaurateur (message en français, sans détail technique)."""

    def __init__(self, message, reconnect=False):
        super().__init__(message)
        self.reconnect = reconnect


# ── Autorisation ──────────────────────────────────────────────────────────────
def start_authorization(restaurant, user, client=None):
    """Prépare la redirection vers Ponto et retourne son adresse."""
    client = client or PontoClient()
    BankAuthRequest.objects.filter(created_at__lt=timezone.now() - AUTH_REQUEST_LIFETIME).delete()
    req = BankAuthRequest.objects.create(state=secrets.token_urlsafe(32), code_verifier=secrets.token_urlsafe(64),
                                         restaurant=restaurant, user=user)
    return client.authorization_url(req.state, req.code_verifier)


def complete_authorization(user, state, code, client=None):
    """Retour de Ponto : échange le code contre les jetons, enregistre la connexion et importe les comptes."""
    req = BankAuthRequest.objects.select_related("restaurant").filter(state=state, user=user).first()
    if req is None or not req.is_valid:
        raise BankError("Cette demande de connexion a expiré ou a déjà été utilisée. Relancez « Connecter ma banque ».")
    req.used_at = timezone.now()
    req.save(update_fields=["used_at"])
    client = client or PontoClient()
    try:
        tokens = client.exchange_code(code, req.code_verifier)
        info = client.userinfo(tokens["access_token"])
    except (PontoError, KeyError) as exc:
        log.warning("Banque : échange du code refusé pour le restaurant %s : %s", req.restaurant_id, exc)
        raise BankError("Ponto n'a pas validé la connexion. Relancez « Connecter ma banque ».")
    now = timezone.now()
    conn, _ = BankConnection.objects.update_or_create(restaurant=req.restaurant, defaults={
        "organization_id": str(info.get("sub", ""))[:64], "organization_name": str(info.get("name", ""))[:200],
        "scope": str(tokens.get("scope", ""))[:120],
        "refresh_token_enc": encrypt(tokens.get("refresh_token", "")), "access_token_enc": encrypt(tokens["access_token"]),
        "access_expires_at": now + timedelta(seconds=int(tokens.get("expires_in") or 0)), "refreshed_at": now,
        "status": BankConnection.ACTIVE, "last_error": "", "connected_by": user, "reminder_sent_at": None,
    })
    try:
        sync(conn, client=client, first_import=True)
    except BankError as exc:                 # la connexion est établie ; l'import se refera à la prochaine synchronisation
        log.warning("Banque : premier import incomplet pour le restaurant %s : %s", conn.restaurant_id, exc)
    return conn


def _access_token(conn, client, force=False):
    """Jeton d'accès valable ; renouvelé sous verrou quand il arrive à échéance."""
    failure = None
    with transaction.atomic():
        locked = BankConnection.objects.select_for_update().get(pk=conn.pk)
        token = decrypt(locked.access_token_enc)
        if not force and token and locked.access_expires_at and locked.access_expires_at - timezone.now() > ACCESS_MARGIN:
            return token
        refresh_token = decrypt(locked.refresh_token_enc)
        if not refresh_token:
            _mark_expired(locked, "Jeton illisible ou absent.")
            failure = BankError("La connexion à votre banque doit être refaite.", reconnect=True)
        else:
            try:
                tokens = client.refresh(refresh_token)
            except PontoError as exc:
                if exc.invalid_grant or exc.status == 400:
                    _mark_expired(locked, str(exc))
                    failure = BankError("L'autorisation donnée à Ponto n'est plus valable. Reconnectez votre banque.", reconnect=True)
                else:
                    failure = BankError("Ponto ne répond pas pour le moment. Réessayez dans quelques minutes.")
            else:
                now = timezone.now()
                locked.refresh_token_enc = encrypt(tokens.get("refresh_token", "")) or locked.refresh_token_enc
                locked.access_token_enc = encrypt(tokens["access_token"])
                locked.access_expires_at = now + timedelta(seconds=int(tokens.get("expires_in") or 0))
                locked.refreshed_at, locked.status, locked.last_error = now, BankConnection.ACTIVE, ""
                locked.save(update_fields=["refresh_token_enc", "access_token_enc", "access_expires_at", "refreshed_at", "status", "last_error"])
                return tokens["access_token"]
    raise failure          # levée hors du bloc : l'état « à reconnecter » enregistré ci-dessus n'est pas annulé


def _mark_expired(conn, reason):
    conn.status, conn.last_error = BankConnection.EXPIRED, str(reason)[:300]
    conn.access_token_enc = ""
    conn.save(update_fields=["status", "last_error", "access_token_enc"])
    log.warning("Banque : connexion du restaurant %s à refaire (%s)", conn.restaurant_id, conn.last_error)


def _call(conn, client, fn):
    """Exécute un appel Ponto avec le jeton courant ; sur 401, renouvelle le jeton une fois et recommence."""
    token = _access_token(conn, client)
    try:
        return fn(token)
    except PontoError as exc:
        if exc.status != 401:
            raise
    return fn(_access_token(conn, client, force=True))


# ── Synchronisation ───────────────────────────────────────────────────────────
def _decimal(value):
    try:
        return None if value is None else Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None


def _dt(value):
    return parse_datetime(value) if isinstance(value, str) and value else None


def _date(value):
    dt = _dt(value)
    return dt.date() if dt else None


def _text(value, size):
    return str(value or "").strip()[:size]


def sync(conn, client=None, first_import=False, request_refresh_ip=None):
    """
    Relit les comptes et importe les nouveaux mouvements. Ponto relit lui-même les banques quatre fois par jour ;
    `request_refresh_ip` (adresse IP du restaurateur présent) lui demande une lecture immédiate en plus.
    Retourne {"accounts": n, "new_transactions": n}.
    """
    client = client or PontoClient()
    try:
        accounts = _call(conn, client, client.accounts)
        seen, created_total = set(), 0
        for raw in accounts:
            attrs, meta = raw.get("attributes") or {}, raw.get("meta") or {}
            account, _ = BankAccount.objects.update_or_create(connection=conn, ponto_id=str(raw.get("id", ""))[:64], defaults={
                "reference": _text(attrs.get("reference"), 64), "reference_type": _text(attrs.get("referenceType"), 20),
                "description": _text(attrs.get("description"), 200), "product": _text(attrs.get("product"), 120),
                "holder_name": _text(attrs.get("holderName"), 200), "currency": _text(attrs.get("currency"), 8) or "EUR",
                "current_balance": _decimal(attrs.get("currentBalance")), "available_balance": _decimal(attrs.get("availableBalance")),
                "synchronized_at": _dt(meta.get("synchronizedAt")), "authorization_expires_at": _dt(attrs.get("authorizationExpirationExpectedAt")),
                "availability": _text(meta.get("availability"), 30), "is_active": not attrs.get("deprecated", False),
            })
            seen.add(account.pk)
            if not account.institution_name:
                inst_id = (((raw.get("relationships") or {}).get("financialInstitution") or {}).get("data") or {}).get("id")
                if inst_id:
                    try:
                        inst = _call(conn, client, lambda t: client.financial_institution(t, inst_id))
                        account.institution_name = _text((inst.get("attributes") or {}).get("name"), 120)
                        account.save(update_fields=["institution_name"])
                    except PontoError:
                        pass                        # le nom de la banque est un confort d'affichage
            if request_refresh_ip:
                for subtype in ("accountDetails", "accountTransactions"):
                    try:
                        _call(conn, client, lambda t: client.create_synchronization(t, account.ponto_id, subtype, request_refresh_ip))
                    except PontoError as exc:       # quota atteint, banque indisponible : on importe ce que Ponto a déjà
                        log.info("Banque : lecture immédiate refusée (%s) : %s", subtype, exc)
            created_total += _import_transactions(conn, client, account, FIRST_IMPORT_PAGES if first_import else SYNC_PAGES)
        conn.accounts.exclude(pk__in=seen).update(is_active=False)      # compte retiré de l'autorisation dans Ponto : l'historique reste
    except PontoError as exc:
        conn.last_error = str(exc)[:300]
        conn.save(update_fields=["last_error"])
        log.warning("Banque : synchronisation échouée pour le restaurant %s : %s", conn.restaurant_id, exc)
        raise BankError("Ponto ne répond pas pour le moment. Les mouvements déjà importés restent affichés.")
    conn.last_sync_at, conn.last_error = timezone.now(), ""
    conn.save(update_fields=["last_sync_at", "last_error"])
    return {"accounts": len(seen), "new_transactions": created_total}


def _tx_dates(page):
    dates = (_dt((t.get("attributes") or {}).get("executionDate") or (t.get("attributes") or {}).get("valueDate")) for t in page)
    return [d for d in dates if d]


def _import_transactions(conn, client, account, max_pages):
    """
    Importe les mouvements inconnus d'un compte. Si la liste arrive du plus récent au plus ancien, on s'arrête à
    la première page entièrement connue ; sinon on la parcourt en entier (dans la limite de `max_pages`).
    """
    created, newest_first, first_date = 0, None, None
    token = _access_token(conn, client)
    for page in client.transaction_pages(token, account.ponto_id, max_pages=max_pages):
        if not page:
            break
        if newest_first is None:                 # ordre de la liste : la documentation ne le précise pas, on l'observe
            dates = _tx_dates(page)
            if dates:
                first_date = first_date or dates[0]
                if dates[-1] != first_date:
                    newest_first = first_date > dates[-1]
        ids = [str(t.get("id", ""))[:64] for t in page]
        known = set(BankTransaction.objects.filter(account=account, ponto_id__in=ids).values_list("ponto_id", flat=True))
        rows = []
        for raw in page:
            pid = str(raw.get("id", ""))[:64]
            a = raw.get("attributes") or {}
            amount = _decimal(a.get("amount"))
            if not pid or pid in known or amount is None:
                continue
            rows.append(BankTransaction(
                account=account, ponto_id=pid, amount=amount, currency=_text(a.get("currency"), 8) or account.currency,
                value_date=_date(a.get("valueDate")), execution_date=_date(a.get("executionDate")),
                description=_text(a.get("description"), 300), counterpart_name=_text(a.get("counterpartName"), 200),
                counterpart_reference=_text(a.get("counterpartReference"), 64),
                remittance_information=_text(a.get("remittanceInformation"), 300),
                remittance_information_type=_text(a.get("remittanceInformationType"), 30),
                bank_transaction_code=_text(a.get("bankTransactionCode"), 40),
                additional_information=_text(a.get("additionalInformation"), 300),
            ))
            known.add(pid)
        if rows:
            BankTransaction.objects.bulk_create(rows, ignore_conflicts=True)
            created += len(rows)
        elif newest_first:
            break                                # liste du plus récent au plus ancien, page déjà connue : le reste l'est aussi
    return created


def reauthorization_url(conn, account, client=None):
    """Lien Ponto pour renouveler l'accord de la banque sur un compte (demandé périodiquement par les banques)."""
    client = client or PontoClient()
    try:
        url = _call(conn, client, lambda t: client.reauthorization_url(t, account.ponto_id))
    except PontoError as exc:
        log.warning("Banque : demande de renouvellement refusée pour le restaurant %s : %s", conn.restaurant_id, exc)
        raise BankError("Ponto n'a pas pu préparer le renouvellement. Vous pouvez aussi le faire depuis votre espace Ponto.")
    if not url.startswith("https://") and not (settings.DEBUG and url.startswith("http://")):
        raise BankError("Ponto n'a pas pu préparer le renouvellement. Vous pouvez aussi le faire depuis votre espace Ponto.")
    return url


# ── Déconnexion ───────────────────────────────────────────────────────────────
def disconnect(conn, client=None):
    """
    Coupe le lien avec Ponto et efface les données bancaires locales.
    Retourne True si Ponto a confirmé la suppression de l'intégration (sinon le restaurateur doit la retirer dans Ponto).
    """
    confirmed = False
    try:
        client = client or PontoClient()
        refresh_token = decrypt(conn.refresh_token_enc)
        if refresh_token:
            try:
                client.revoke(refresh_token)
            except PontoError as exc:
                log.info("Banque : révocation du jeton refusée : %s", exc)
        if conn.organization_id:
            client.delete_integration(conn.organization_id)
            confirmed = True
    except PontoError as exc:
        log.warning("Banque : suppression de l'intégration Ponto non confirmée pour le restaurant %s : %s", conn.restaurant_id, exc)
    conn.delete()                                # comptes et mouvements suivent (CASCADE)
    return confirmed
