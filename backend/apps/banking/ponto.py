"""
banking/ponto.py — client de l'API Ponto Connect (Isabel API Hub).

Documentation : https://documentation.isabel.eu/ponto-connect/2/
  - Transport : TLS avec authentification mutuelle (certificat client généré dans le portail développeur).
    Le certificat détermine l'environnement : bac à sable ou réel. Même adresse d'API dans les deux cas.
  - Autorisation : OAuth2 « authorization code » avec PKCE ; jeton d'accès valable 30 min, jeton de
    rafraîchissement à usage unique (un nouveau est rendu à chaque échange), expiré après 90 jours sans usage.
  - Réponses au format JSON:API, pagination par curseur (links.next).
  - Signature HTTP des requêtes (en-têtes Digest et Signature, RSASSA-PSS) : facultative, activée par les trois
    réglages PONTO_SIGNATURE_*. Elle n'est pas exigée dans le bac à sable. En réel, la page « Security » la demande
    pour les applications en production, alors que la page « Go Live » de Ponto Connect ne réclame un certificat
    de signature que pour créer des paiements (ce que cette application ne fait pas) : à confirmer avec Isabel.

Ce module ne connaît ni la base ni les restaurants : il parle à Ponto et lève PontoError.
"""
import base64
import hashlib
import ssl
import time
from urllib.parse import urlencode, urlsplit

import requests
from django.conf import settings
from requests.adapters import HTTPAdapter

TIMEOUT = 20
PAGE_LIMIT = 100
SCOPE = "ai offline_access name"      # ai : lecture des comptes ; offline_access : jeton de rafraîchissement ; name : nom de l'organisation
AUTH_URLS = {
    "sandbox": "https://sandbox-authorization.myponto.com/oauth2/auth",
    "live": "https://authorization.myponto.com/oauth2/auth",
}


class PontoError(Exception):
    """Erreur renvoyée par Ponto ou échec de connexion. `invalid_grant` : l'autorisation n'est plus valable."""

    def __init__(self, message, status=None, code=""):
        super().__init__(message)
        self.status = status
        self.code = code

    @property
    def invalid_grant(self):
        return self.code in ("invalid_grant", "invalid_token") or self.status == 401


def config():
    """Réglages lus dans l'environnement — aucun secret n'est exposé par cette fonction en dehors du module."""
    api_url = (getattr(settings, "PONTO_API_URL", "") or "https://api.ibanity.com").rstrip("/")
    env = (getattr(settings, "PONTO_ENV", "") or "sandbox").lower()
    return {
        "client_id": (getattr(settings, "PONTO_CLIENT_ID", "") or "").strip(),
        "client_secret": (getattr(settings, "PONTO_CLIENT_SECRET", "") or "").strip(),
        "cert_path": (getattr(settings, "PONTO_CERT_PATH", "") or "").strip().strip("\"'"),      # espace ou guillemets collés par mégarde
        "key_path": (getattr(settings, "PONTO_KEY_PATH", "") or "").strip().strip("\"'"),      # espace ou guillemets collés par mégarde
        "key_passphrase": getattr(settings, "PONTO_KEY_PASSPHRASE", "") or "",
        "ca_bundle": getattr(settings, "PONTO_CA_BUNDLE", "") or "",
        "api_url": api_url,
        "auth_url": getattr(settings, "PONTO_AUTH_URL", "") or AUTH_URLS.get(env, AUTH_URLS["sandbox"]),
        "env": env if env in AUTH_URLS else "sandbox",
        "signature_cert_id": (getattr(settings, "PONTO_SIGNATURE_CERT_ID", "") or "").strip(),
        "signature_key_path": (getattr(settings, "PONTO_SIGNATURE_KEY_PATH", "") or "").strip().strip("\"'"),
        "signature_key_passphrase": getattr(settings, "PONTO_SIGNATURE_KEY_PASSPHRASE", "") or "",
        "redirect_uri": getattr(settings, "PONTO_REDIRECT_URI", "") or f"{settings.FRONTEND_URL.rstrip('/')}/dashboard/banque",
    }


def missing_settings():
    """Noms des réglages manquants pour que la connexion bancaire fonctionne ([] : prête)."""
    import os
    c = config()
    missing = [name for name, key in (("PONTO_CLIENT_ID", "client_id"), ("PONTO_CLIENT_SECRET", "client_secret")) if not c[key]]
    plain_http = c["api_url"].startswith("http://")          # faux serveur Ponto des tests, en DEBUG seulement
    if plain_http and not settings.DEBUG:
        missing.append("PONTO_API_URL (https obligatoire)")
    if not plain_http:
        for name, key in (("PONTO_CERT_PATH", "cert_path"), ("PONTO_KEY_PATH", "key_path")):
            if not c[key]:
                missing.append(name)
            elif not os.path.isfile(c[key]):
                missing.append(f"{name} (fichier introuvable)")
    if c["signature_cert_id"] or c["signature_key_path"]:        # signature : tout ou rien
        if not c["signature_cert_id"]:
            missing.append("PONTO_SIGNATURE_CERT_ID")
        if not c["signature_key_path"]:
            missing.append("PONTO_SIGNATURE_KEY_PATH")
        elif not os.path.isfile(c["signature_key_path"]):
            missing.append("PONTO_SIGNATURE_KEY_PATH (fichier introuvable)")
    return missing


def signature_enabled():
    c = config()
    return bool(c["signature_cert_id"] and c["signature_key_path"])


def setup_hints():
    """
    Aide au réglage pour la fiche d'instance : pourquoi un fichier de certificat est introuvable.
    N'expose que des chemins et des noms de fichiers, jamais un contenu.
    """
    import os
    c, hints, folders = config(), [], []
    if c["api_url"].startswith("http://"):
        return hints
    for name, key, example in (("PONTO_CERT_PATH", "cert_path", "certificate.pem"), ("PONTO_KEY_PATH", "key_path", "private_key.pem"),
                               ("PONTO_SIGNATURE_KEY_PATH", "signature_key_path", "signature_private_key.pem")):
        value = c[key]
        if not value or os.path.isfile(value):
            continue
        if "-----BEGIN" in value or "\n" in value or len(value) > 200:
            hints.append(f"{name} contient le contenu du fichier. Elle doit contenir son chemin, par exemple /etc/secrets/{example} ; "
                         "le contenu, lui, va dans un Secret File.")
            continue
        hints.append(f"{name} vaut « {value} » : aucun fichier à cet endroit.")
        folder = os.path.dirname(value) or "."
        if folder not in folders:
            folders.append(folder)
    for folder in folders:
        try:
            names = sorted(n for n in os.listdir(folder) if os.path.isfile(os.path.join(folder, n)))
        except OSError:
            hints.append(f"Le dossier {folder} n'existe pas sur le serveur : aucun Secret File n'est enregistré, ou le chemin est mal écrit.")
            continue
        hints.append(f"Fichiers présents dans {folder} : {', '.join(names[:12])}." if names else f"Le dossier {folder} est vide : aucun Secret File n'y est enregistré.")
    return hints


def is_configured():
    return not missing_settings()


class _ClientCertAdapter(HTTPAdapter):
    """Certificat client avec clé privée protégée par une phrase secrète (requests ne sait pas la transmettre seul)."""

    def __init__(self, cert_path, key_path, passphrase, ca_bundle=""):
        self._context = ssl.create_default_context(cafile=ca_bundle or None)
        self._context.load_cert_chain(cert_path, key_path, password=passphrase or None)
        super().__init__()

    def init_poolmanager(self, *args, **kwargs):
        kwargs["ssl_context"] = self._context
        return super().init_poolmanager(*args, **kwargs)

    def proxy_manager_for(self, *args, **kwargs):
        kwargs["ssl_context"] = self._context
        return super().proxy_manager_for(*args, **kwargs)


def body_digest(raw):
    """En-tête Digest : SHA-512 du corps brut, en base64 (chaîne vide pour une requête sans corps)."""
    if raw is None:
        raw = b""
    if isinstance(raw, str):
        raw = raw.encode()
    return "SHA-512=" + base64.b64encode(hashlib.sha512(raw).digest()).decode()


class _Signer:
    """
    Signature HTTP d'Isabel API Hub (documentation « Security → HTTP Signature ») : RSASSA-PSS, SHA-256, MGF1 SHA-256,
    sel de 32 octets. Sont signés : (request-target), host, digest, (created), puis authorization et les en-têtes
    ibanity-* s'ils sont présents.
    """

    def __init__(self, cert_id, key_path, passphrase):
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        try:
            with open(key_path, "rb") as fh:
                self._key = load_pem_private_key(fh.read(), password=passphrase.encode() if passphrase else None)
        except (OSError, ValueError, TypeError) as exc:
            raise PontoError(f"Clé de signature Ponto illisible : {type(exc).__name__} (chemin ou phrase secrète à vérifier).", code="certificate")
        self._cert_id = cert_id

    def sign(self, prepared, now=None):
        """Ajoute Digest et Signature à une requête préparée (requests.PreparedRequest)."""
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        created = int(now if now is not None else time.time())
        host = urlsplit(prepared.url).netloc
        prepared.headers["Host"] = host
        prepared.headers["Digest"] = body_digest(prepared.body)
        lines = [("(request-target)", f"{prepared.method.lower()} {prepared.path_url}"), ("host", host),
                 ("digest", prepared.headers["Digest"]), ("(created)", str(created))]
        if prepared.headers.get("Authorization"):
            lines.append(("authorization", prepared.headers["Authorization"]))
        lines += [(k.lower(), v) for k, v in prepared.headers.items() if k.lower().startswith("ibanity-")]
        signing_string = "\n".join(f"{k}: {v}" for k, v in lines)
        raw = self._key.sign(signing_string.encode(), padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256())
        prepared.headers["Signature"] = (f'keyId="{self._cert_id}",created={created},algorithm="hs2019",'
                                         f'headers="{" ".join(k for k, _ in lines)}",signature="{base64.b64encode(raw).decode()}"')
        return prepared


def pkce_challenge(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


class PontoClient:
    def __init__(self, session=None):
        self.cfg = config()
        self.session = session or self._build_session()
        c = self.cfg
        self.signer = _Signer(c["signature_cert_id"], c["signature_key_path"], c["signature_key_passphrase"]) if c["signature_cert_id"] and c["signature_key_path"] else None

    def _build_session(self):
        s = requests.Session()
        c = self.cfg
        if c["api_url"].startswith("https://"):
            try:
                s.mount(c["api_url"], _ClientCertAdapter(c["cert_path"], c["key_path"], c["key_passphrase"], c["ca_bundle"]))
            except (OSError, ssl.SSLError) as exc:
                raise PontoError(f"Certificat Ponto illisible : {type(exc).__name__} (chemins ou phrase secrète à vérifier).", code="certificate")
        return s

    # ── transport ──
    def _request(self, method, path_or_url, *, token=None, basic=False, form=None, json=None, params=None):
        url = path_or_url if path_or_url.startswith("http") else f"{self.cfg['api_url']}{path_or_url}"
        if not url.startswith(self.cfg["api_url"] + "/"):
            raise PontoError("Adresse hors de l'API Ponto refusée.", code="bad_url")      # liens de pagination : jamais vers un autre hôte
        headers = {"Accept": "application/vnd.api+json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if basic:
            raw = f"{self.cfg['client_id']}:{self.cfg['client_secret']}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
        if json is not None:
            headers["Content-Type"] = "application/vnd.api+json"
        try:
            if self.signer:
                # Même enchaînement que session.request, avec la signature posée sur la requête telle qu'elle part
                prepared = self.session.prepare_request(requests.Request(method, url, headers=headers, data=form, json=json, params=params))
                self.signer.sign(prepared)
                resp = self.session.send(prepared, timeout=TIMEOUT, **self.session.merge_environment_settings(prepared.url, {}, None, None, None))
            else:
                resp = self.session.request(method, url, headers=headers, data=form, json=json, params=params, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise PontoError(f"Ponto injoignable : {type(exc).__name__}.", code="network")
        if resp.status_code >= 400:
            code, detail = "", ""
            try:
                body = resp.json()
                if isinstance(body, dict) and body.get("errors"):
                    first = body["errors"][0]
                    code, detail = str(first.get("code", "")), str(first.get("detail", ""))
                elif isinstance(body, dict):
                    code, detail = str(body.get("error", "")), str(body.get("error_description", ""))
            except ValueError:
                pass
            raise PontoError(f"Ponto a répondu {resp.status_code}" + (f" ({code})" if code else "") + (f" : {detail[:160]}" if detail else ""),
                             status=resp.status_code, code=code)
        if not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError:
            raise PontoError("Réponse de Ponto illisible.", status=resp.status_code, code="bad_response")

    def _pages(self, path, token, max_pages=50):
        """Parcourt une liste paginée ; s'arrête quand l'appelant n'itère plus."""
        url, params = path, {"page[limit]": PAGE_LIMIT}
        for _ in range(max_pages):
            body = self._request("GET", url, token=token, params=params)
            yield body.get("data") or []
            url, params = (body.get("links") or {}).get("next"), None
            if not url:
                return

    # ── OAuth2 ──
    def authorization_url(self, state, code_verifier, language="fr"):
        query = {
            "client_id": self.cfg["client_id"], "redirect_uri": self.cfg["redirect_uri"], "response_type": "code",
            "scope": SCOPE, "state": state, "code_challenge": pkce_challenge(code_verifier),
            "code_challenge_method": "S256", "language": language,
        }
        return f"{self.cfg['auth_url']}?{urlencode(query)}"

    def exchange_code(self, code, code_verifier):
        return self._request("POST", "/ponto-connect/oauth2/token", basic=True, form={
            "grant_type": "authorization_code", "code": code, "client_id": self.cfg["client_id"],
            "redirect_uri": self.cfg["redirect_uri"], "code_verifier": code_verifier,
        })

    def refresh(self, refresh_token):
        return self._request("POST", "/ponto-connect/oauth2/token", basic=True, form={
            "grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": self.cfg["client_id"],
        })

    def client_token(self):
        return self._request("POST", "/ponto-connect/oauth2/token", basic=True, form={"grant_type": "client_credentials"})["access_token"]

    def revoke(self, refresh_token):
        return self._request("POST", "/ponto-connect/oauth2/revoke", basic=True, form={"token": refresh_token})

    def delete_integration(self, organization_id):
        """Supprime l'intégration côté Ponto : c'est ce qui arrête la facturation des comptes liés."""
        return self._request("DELETE", f"/ponto-connect/organizations/{organization_id}/integration", token=self.client_token())

    # ── données ──
    def userinfo(self, token):
        return self._request("GET", "/ponto-connect/userinfo", token=token)

    def accounts(self, token):
        return [a for page in self._pages("/ponto-connect/accounts", token) for a in page]

    def transaction_pages(self, token, account_id, max_pages=50):
        return self._pages(f"/ponto-connect/accounts/{account_id}/transactions", token, max_pages=max_pages)

    def financial_institution(self, token, institution_id):
        return self._request("GET", f"/ponto-connect/financial-institutions/{institution_id}", token=token).get("data") or {}

    def reauthorization_url(self, token, account_id):
        """Adresse Ponto où le titulaire renouvelle l'accord de sa banque pour ce compte ; il revient ensuite sur redirect_uri."""
        body = self._request("POST", f"/ponto-connect/accounts/{account_id}/reauthorization-requests", token=token, json={"data": {
            "type": "reauthorizationRequest", "attributes": {"redirectUri": self.cfg["redirect_uri"]}}})
        data = body.get("data") or body
        return ((data.get("links") or {}).get("redirect")) or ""

    def create_synchronization(self, token, account_id, subtype, customer_ip):
        """Demande à Ponto de relire la banque maintenant (le restaurateur est devant l'écran : son adresse IP est exigée)."""
        return self._request("POST", "/ponto-connect/synchronizations", token=token, json={"data": {"type": "synchronization", "attributes": {
            "resourceType": "account", "resourceId": account_id, "subtype": subtype, "customerIpAddress": customer_ip}}})
