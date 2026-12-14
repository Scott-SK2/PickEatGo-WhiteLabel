"""Connexion bancaire (Ponto Connect) : autorisation, import, jetons, relevé, déconnexion, client HTTP."""
import base64
import hashlib
import io
import json
import ssl
import threading
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from django.core import mail
from django.core.management import call_command
from django.utils import timezone

from apps.accounts.models import User
from apps.banking import crypto, ponto, services
from apps.banking.models import BankAccount, BankAuthRequest, BankConnection, BankTransaction
from apps.restaurants.models import Restaurant

BASE = "/api/v1/banking/"


def tx(i, amount, day, **extra):
    return {"id": f"tx-{i:04d}", "type": "transaction", "attributes": {
        "amount": amount, "currency": "EUR", "executionDate": f"2026-11-{day:02d}T10:00:00.000Z", "valueDate": f"2026-11-{day:02d}T10:00:00.000Z",
        "description": extra.get("description", f"Mouvement {i}"), "counterpartName": extra.get("counterpart", "Fournisseur SA" if amount < 0 else "Client"),
        "counterpartReference": "BE36732915527881", "remittanceInformation": extra.get("communication", f"Facture {i}"),
        "remittanceInformationType": "unstructured", "bankTransactionCode": "PMNT-IRCT-ESCT", "additionalInformation": ""}}


class FakePonto:
    """Ponto en mémoire : mêmes méthodes que PontoClient, jetons à usage unique, compteur d'appels."""

    def __init__(self):
        self.calls = []
        self.valid_refresh = "refresh-1"
        self.valid_access = "access-1"
        self.counter = 1
        self.revoked = False
        self.integration_deleted = False
        self.fail_delete = False
        self.accounts_data = [{"id": "acc-1", "type": "account", "attributes": {
            "reference": "BE68539007547034", "referenceType": "IBAN", "description": "Compte à vue pro", "product": "Compte courant",
            "holderName": "Test Burger SRL", "currency": "EUR", "currentBalance": 1250.4, "availableBalance": 1200.4, "deprecated": False,
            "authorizationExpirationExpectedAt": "2027-02-01T10:00:00.000Z"},
            "meta": {"synchronizedAt": "2026-11-20T08:00:00.000Z", "availability": "available"},
            "relationships": {"financialInstitution": {"data": {"id": "inst-1", "type": "financialInstitution"}}}}]
        self.transactions = {"acc-1": [tx(3, -85.5, 19), tx(2, 420, 18), tx(1, -12.3, 17)]}     # du plus récent au plus ancien
        self.page_size = 2
        self.pages_read = 0

    def _tokens(self):
        self.counter += 1
        self.valid_refresh, self.valid_access = f"refresh-{self.counter}", f"access-{self.counter}"
        return {"access_token": self.valid_access, "refresh_token": self.valid_refresh, "expires_in": 1800, "scope": "offline_access ai name", "token_type": "bearer"}

    def _check(self, token):
        if token != self.valid_access:
            raise ponto.PontoError("Ponto a répondu 401", status=401, code="invalid_token")

    def authorization_url(self, state, code_verifier, language="fr"):
        self.calls.append(("authorize", state))
        return f"https://sandbox-authorization.myponto.com/oauth2/auth?state={state}&code_challenge={ponto.pkce_challenge(code_verifier)}&code_challenge_method=S256"

    def exchange_code(self, code, code_verifier):
        self.calls.append(("exchange", code))
        if code != "good-code":
            raise ponto.PontoError("Ponto a répondu 400 (invalid_grant)", status=400, code="invalid_grant")
        return self._tokens()

    def refresh(self, refresh_token):
        self.calls.append(("refresh", refresh_token))
        if refresh_token != self.valid_refresh or self.revoked:
            raise ponto.PontoError("Ponto a répondu 400 (invalid_grant)", status=400, code="invalid_grant")
        return self._tokens()

    def userinfo(self, token):
        self._check(token)
        return {"sub": "org-123", "name": "Test Burger SRL", "onboardingComplete": True}

    def accounts(self, token):
        self._check(token)
        self.calls.append(("accounts",))
        return self.accounts_data

    def financial_institution(self, token, institution_id):
        self._check(token)
        return {"id": institution_id, "attributes": {"name": "Banque Démo"}}

    def transaction_pages(self, token, account_id, max_pages=50):
        self._check(token)
        rows = self.transactions.get(account_id, [])
        for start in range(0, len(rows), self.page_size):
            self.pages_read += 1
            yield rows[start:start + self.page_size]

    def create_synchronization(self, token, account_id, subtype, customer_ip):
        self._check(token)
        self.calls.append(("synchronization", account_id, subtype, customer_ip))
        return {"data": {"id": "sync-1"}}

    def reauthorization_url(self, token, account_id):
        self._check(token)
        return f"https://authorize.myponto.com/organizations/org-123/accounts/{account_id}/reauthorization-requests/req-1"

    def revoke(self, refresh_token):
        self.calls.append(("revoke", refresh_token))
        self.revoked = True
        return {}

    def client_token(self):
        return "client-token"

    def delete_integration(self, organization_id):
        self.calls.append(("delete_integration", organization_id))
        if self.fail_delete:
            raise ponto.PontoError("Ponto a répondu 500", status=500)
        self.integration_deleted = True
        return {}


@pytest.fixture
def ponto_settings(settings, tmp_path):
    cert, key = tmp_path / "certificate.pem", tmp_path / "private_key.pem"
    cert.write_text("cert"); key.write_text("key")
    settings.PONTO_CLIENT_ID, settings.PONTO_CLIENT_SECRET = "client-id", "client-secret"
    settings.PONTO_CERT_PATH, settings.PONTO_KEY_PATH, settings.PONTO_KEY_PASSPHRASE = str(cert), str(key), "phrase"
    settings.PONTO_ENV, settings.PONTO_API_URL, settings.PONTO_AUTH_URL, settings.PONTO_REDIRECT_URI = "sandbox", "https://api.ibanity.com", "", ""
    settings.FRONTEND_URL = "https://resto.example.com"
    return settings


@pytest.fixture
def fake(monkeypatch, ponto_settings):
    f = FakePonto()
    monkeypatch.setattr(services, "PontoClient", lambda: f)
    return f


@pytest.fixture
def owner(api_client, restaurateur_user, restaurant):
    api_client.force_authenticate(restaurateur_user)
    return api_client


def connect(owner, fake, restaurant):
    """Parcours complet : demande d'autorisation puis retour de Ponto."""
    url = owner.post(BASE + "connect/", {"restaurant": str(restaurant.id)}, format="json").data["authorization_url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    r = owner.post(BASE + "callback/", {"state": state, "code": "good-code"}, format="json")
    assert r.status_code == 200, r.data
    return BankConnection.objects.get(restaurant=restaurant)


@pytest.mark.django_db
class TestAccess:
    def test_not_available_without_settings(self, owner, restaurant, settings):
        settings.PONTO_CLIENT_ID = ""
        r = owner.get(BASE, {"restaurant": str(restaurant.id)})
        assert r.status_code == 200 and r.data["available"] is False and r.data["connected"] is False
        assert owner.post(BASE + "connect/", {"restaurant": str(restaurant.id)}, format="json").status_code == 400

    def test_reserved_to_the_owner(self, api_client, restaurant, client_user, admin_user, fake):
        other = User.objects.create_user(email="autre@test.com", password="pass1234", first_name="A", last_name="B", role=User.RESTAURATEUR)
        assert api_client.get(BASE, {"restaurant": str(restaurant.id)}).status_code == 401
        for user in (client_user, other, admin_user):          # ni client, ni autre restaurateur, ni éditeur
            api_client.force_authenticate(user)
            for method, path in (("get", ""), ("post", "connect/"), ("post", "sync/"), ("get", "transactions/"), ("get", "statement/"), ("post", "disconnect/")):
                r = getattr(api_client, method)(BASE + path, {"restaurant": str(restaurant.id)})
                assert r.status_code == 403, (user.email, path)


@pytest.mark.django_db
class TestAuthorization:
    def test_connect_builds_a_pkce_authorization(self, owner, restaurant, fake):
        r = owner.post(BASE + "connect/", {"restaurant": str(restaurant.id)}, format="json")
        assert r.status_code == 200
        q = parse_qs(urlparse(r.data["authorization_url"]).query)
        req = BankAuthRequest.objects.get(state=q["state"][0])
        expected = base64.urlsafe_b64encode(hashlib.sha256(req.code_verifier.encode()).digest()).rstrip(b"=").decode()
        assert q["code_challenge"] == [expected] and q["code_challenge_method"] == ["S256"] and len(req.code_verifier) >= 43

    def test_callback_stores_an_encrypted_connection_and_imports(self, owner, restaurant, fake):
        conn = connect(owner, fake, restaurant)
        assert conn.status == "active" and conn.organization_id == "org-123" and conn.organization_name == "Test Burger SRL"
        assert "refresh-" not in conn.refresh_token_enc and crypto.decrypt(conn.refresh_token_enc) == fake.valid_refresh
        account = conn.accounts.get()
        assert account.reference == "BE68539007547034" and account.current_balance == Decimal("1250.40") and account.institution_name == "Banque Démo"
        assert BankTransaction.objects.filter(account=account).count() == 3
        state = owner.get(BASE, {"restaurant": str(restaurant.id)}).data
        assert state["connected"] is True and state["connection"]["accounts"][0]["current_balance"] == "1250.40"
        assert "token" not in json.dumps(state, default=str).lower()                # aucun jeton ne sort de l'API

    def test_callback_refuses_unknown_reused_expired_or_foreign_state(self, owner, api_client, restaurant, fake):
        url = owner.post(BASE + "connect/", {"restaurant": str(restaurant.id)}, format="json").data["authorization_url"]
        state = parse_qs(urlparse(url).query)["state"][0]
        assert owner.post(BASE + "callback/", {"state": "inconnu", "code": "good-code"}, format="json").status_code == 400
        assert owner.post(BASE + "callback/", {"state": state, "error": "access_denied"}, format="json").status_code == 400
        other = User.objects.create_user(email="autre@test.com", password="pass1234", first_name="A", last_name="B", role=User.RESTAURATEUR)
        api_client.force_authenticate(other)                                      # l'état appartient à celui qui a lancé la demande
        assert api_client.post(BASE + "callback/", {"state": state, "code": "good-code"}, format="json").status_code == 400
        api_client.force_authenticate(restaurant.owner)
        assert api_client.post(BASE + "callback/", {"state": state, "code": "good-code"}, format="json").status_code == 200
        assert api_client.post(BASE + "callback/", {"state": state, "code": "good-code"}, format="json").status_code == 400   # usage unique
        req = BankAuthRequest.objects.create(state="vieux", code_verifier="v" * 50, restaurant=restaurant, user=restaurant.owner)
        BankAuthRequest.objects.filter(pk=req.pk).update(created_at=timezone.now() - timedelta(minutes=30))
        assert api_client.post(BASE + "callback/", {"state": "vieux", "code": "good-code"}, format="json").status_code == 400

    def test_code_refused_by_ponto(self, owner, restaurant, fake):
        url = owner.post(BASE + "connect/", {"restaurant": str(restaurant.id)}, format="json").data["authorization_url"]
        state = parse_qs(urlparse(url).query)["state"][0]
        r = owner.post(BASE + "callback/", {"state": state, "code": "bad-code"}, format="json")
        assert r.status_code == 400 and not BankConnection.objects.exists()


@pytest.mark.django_db
class TestSync:
    def test_only_new_transactions_are_imported(self, owner, restaurant, fake):
        conn = connect(owner, fake, restaurant)
        fake.transactions["acc-1"].insert(0, tx(4, 99, 20))
        fake.accounts_data[0]["attributes"]["currentBalance"] = 1349.4
        r = owner.post(BASE + "sync/", {"restaurant": str(restaurant.id)}, format="json", HTTP_X_FORWARDED_FOR="203.0.113.7, 10.0.0.1")
        assert r.status_code == 200 and r.data["result"] == {"accounts": 1, "new_transactions": 1}
        assert BankTransaction.objects.count() == 4 and conn.accounts.get().current_balance == Decimal("1349.40")
        assert ("synchronization", "acc-1", "accountTransactions", "203.0.113.7") in fake.calls     # adresse du restaurateur, pas celle du proxy
        assert owner.post(BASE + "sync/", {"restaurant": str(restaurant.id)}, format="json").data["result"]["new_transactions"] == 0

    def test_newest_first_stops_at_the_first_known_page(self, owner, restaurant, fake):
        fake.transactions["acc-1"] = [tx(i, -1, 28 - i // 4) for i in range(40)]              # 20 pages, du plus récent au plus ancien
        conn = connect(owner, fake, restaurant)
        fake.pages_read = 0
        services.sync(conn, client=fake)
        assert fake.pages_read == 3                      # 2 pages pour voir l'ordre (même date), arrêt à la 3e, déjà connue — pas 20

    def test_oldest_first_list_is_read_entirely(self, owner, restaurant, fake):
        fake.transactions["acc-1"] = [tx(i, -1, 1 + i // 4) for i in range(40)]               # du plus ancien au plus récent
        conn = connect(owner, fake, restaurant)
        fake.transactions["acc-1"].append(tx(99, 50, 28))                                       # le nouveau arrive en fin de liste
        assert services.sync(conn, client=fake)["new_transactions"] == 1

    def test_account_removed_in_ponto_keeps_its_history(self, owner, restaurant, fake):
        conn = connect(owner, fake, restaurant)
        fake.accounts_data = []
        services.sync(conn, client=fake)
        assert conn.accounts.get().is_active is False and BankTransaction.objects.count() == 3

    def test_expired_access_token_is_renewed_with_a_single_use_refresh_token(self, owner, restaurant, fake):
        conn = connect(owner, fake, restaurant)
        BankConnection.objects.filter(pk=conn.pk).update(access_expires_at=timezone.now() - timedelta(minutes=1))
        used = fake.valid_refresh
        services.sync(conn, client=fake)
        conn.refresh_from_db()
        assert ("refresh", used) in fake.calls and crypto.decrypt(conn.refresh_token_enc) == fake.valid_refresh != used

    def test_access_token_rejected_by_ponto_is_renewed_once(self, owner, restaurant, fake):
        conn = connect(owner, fake, restaurant)
        fake.valid_access = "autre"                       # le jeton enregistré n'est plus accepté, alors qu'il n'est pas échu
        services.sync(conn, client=fake)
        assert [c for c in fake.calls if c[0] == "refresh"]

    def test_revoked_authorization_asks_to_reconnect_and_keeps_data(self, owner, restaurant, fake):
        conn = connect(owner, fake, restaurant)
        fake.revoked = True
        BankConnection.objects.filter(pk=conn.pk).update(access_expires_at=timezone.now() - timedelta(minutes=1))
        r = owner.post(BASE + "sync/", {"restaurant": str(restaurant.id)}, format="json")
        assert r.status_code == 409 and r.data["reconnect"] is True
        conn.refresh_from_db()
        assert conn.status == "expired" and BankTransaction.objects.count() == 3
        state = owner.get(BASE, {"restaurant": str(restaurant.id)}).data
        assert state["connection"]["needs_reconnect"] is True
        assert owner.get(BASE + "transactions/", {"restaurant": str(restaurant.id), "month": "2026-11"}).data["count"] == 3


@pytest.mark.django_db
class TestReauthorize:
    def test_link_for_an_account_of_the_connection(self, owner, restaurant, fake):
        conn = connect(owner, fake, restaurant)
        r = owner.post(BASE + "reauthorize/", {"restaurant": str(restaurant.id), "account": str(conn.accounts.get().id)}, format="json")
        assert r.status_code == 200 and r.data["redirect_url"].startswith("https://authorize.myponto.com/") and "acc-1" in r.data["redirect_url"]
        for bad in ("", "pas-un-uuid", "00000000-0000-4000-8000-000000000000"):
            assert owner.post(BASE + "reauthorize/", {"restaurant": str(restaurant.id), "account": bad}, format="json").status_code == 404

    def test_a_non_https_link_is_never_followed(self, owner, restaurant, fake, monkeypatch):
        conn = connect(owner, fake, restaurant)
        monkeypatch.setattr(fake, "reauthorization_url", lambda token, account_id: "http://ailleurs.example.com/piege")
        r = owner.post(BASE + "reauthorize/", {"restaurant": str(restaurant.id), "account": str(conn.accounts.get().id)}, format="json")
        assert r.status_code == 502 and "redirect_url" not in r.data


@pytest.mark.django_db
class TestTransactionsAndStatement:
    def test_filters_totals_and_isolation(self, owner, api_client, restaurant, fake):
        connect(owner, fake, restaurant)
        r = owner.get(BASE + "transactions/", {"restaurant": str(restaurant.id), "month": "2026-11"})
        assert r.data["count"] == 3 and r.data["totals"] == {"in": "420.00", "out": "-97.80", "net": "322.20"}
        assert [t["amount"] for t in r.data["results"]] == ["-85.50", "420.00", "-12.30"]            # du plus récent au plus ancien
        assert owner.get(BASE + "transactions/", {"restaurant": str(restaurant.id), "month": "2026-11", "direction": "in"}).data["count"] == 1
        assert owner.get(BASE + "transactions/", {"restaurant": str(restaurant.id), "from": "2026-11-18", "to": "2026-11-18"}).data["count"] == 1
        assert owner.get(BASE + "transactions/", {"restaurant": str(restaurant.id), "month": "2026-11", "q": "facture 3"}).data["count"] == 1
        assert owner.get(BASE + "transactions/", {"restaurant": str(restaurant.id), "month": "2026-10"}).data["count"] == 0
        # un autre restaurateur ne voit rien de ce restaurant, même en donnant l'identifiant du compte
        other = User.objects.create_user(email="autre@test.com", password="pass1234", first_name="A", last_name="B", role=User.RESTAURATEUR)
        api_client.force_authenticate(other)
        assert api_client.get(BASE + "transactions/", {"restaurant": str(restaurant.id), "account": str(BankAccount.objects.get().id)}).status_code == 403

    def test_pdf_statement(self, owner, restaurant, fake):
        from pypdf import PdfReader
        connect(owner, fake, restaurant)
        r = owner.get(BASE + "statement/", {"restaurant": str(restaurant.id), "month": "2026-11", "type": "pdf"})
        assert r.status_code == 200 and r["Content-Type"] == "application/pdf" and "mouvements-bancaires-2026-11-01-2026-11-30.pdf" in r["Content-Disposition"]
        text = " ".join(page.extract_text() for page in PdfReader(io.BytesIO(r.content)).pages)
        for expected in ("novembre 2026", "BE68539007547034", "420,00", "-85,50", "322,20", "Fournisseur SA", "ne remplace pas"):
            assert expected in text, expected
        summary = owner.get(BASE + "statement/", {"restaurant": str(restaurant.id), "month": "2026-11"}).data
        assert summary["label"] == "novembre 2026" and summary["totals"]["net"] == "322.20"


@pytest.mark.django_db
class TestDisconnect:
    def test_disconnect_revokes_deletes_the_integration_and_erases_local_data(self, owner, restaurant, fake):
        connect(owner, fake, restaurant)
        r = owner.post(BASE + "disconnect/", {"restaurant": str(restaurant.id)}, format="json")
        assert r.status_code == 200 and r.data["confirmed"] is True and r.data["connected"] is False
        assert fake.revoked and fake.integration_deleted and ("delete_integration", "org-123") in fake.calls
        assert not BankConnection.objects.exists() and not BankAccount.objects.exists() and not BankTransaction.objects.exists()

    def test_unconfirmed_deletion_is_said(self, owner, restaurant, fake):
        connect(owner, fake, restaurant)
        fake.fail_delete = True
        r = owner.post(BASE + "disconnect/", {"restaurant": str(restaurant.id)}, format="json")
        assert r.data["confirmed"] is False and "retirez-le aussi dans votre espace Ponto" in r.data["detail"] and not BankConnection.objects.exists()


@pytest.mark.django_db
class TestDailyCommand:
    def test_sync_and_single_reminder(self, owner, restaurant, fake, monkeypatch, settings):
        settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
        conn = connect(owner, fake, restaurant)
        fake.transactions["acc-1"].insert(0, tx(7, 10, 21))
        soon = (timezone.now() + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        fake.accounts_data[0]["attributes"]["authorizationExpirationExpectedAt"] = soon
        call_command("bank_sync")
        assert BankTransaction.objects.count() == 4
        assert len(mail.outbox) == 1 and "redemander votre accord" in mail.outbox[0].subject and mail.outbox[0].to == [restaurant.owner.email]
        call_command("bank_sync")
        assert len(mail.outbox) == 1                       # pas de second rappel avant une semaine

    def test_reconnect_reminder(self, owner, restaurant, fake, settings):
        settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
        conn = connect(owner, fake, restaurant)
        BankConnection.objects.filter(pk=conn.pk).update(status="expired")
        call_command("bank_sync")
        assert len(mail.outbox) == 1 and "doit être refaite" in mail.outbox[0].subject


def test_token_encryption(settings):
    settings.BANK_TOKEN_KEY = "cle-un"
    secret = crypto.encrypt("jeton-de-rafraichissement")
    assert secret != "jeton-de-rafraichissement" and crypto.decrypt(secret) == "jeton-de-rafraichissement"
    settings.BANK_TOKEN_KEY = "cle-deux"
    assert crypto.decrypt(secret) == "" and crypto.decrypt("") == "" and crypto.decrypt("n'importe quoi") == ""


class StubSession:
    """Remplace requests.Session : enregistre les appels et rejoue des réponses."""

    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        status, body = self.responses.pop(0)

        class R:
            status_code = status
            content = json.dumps(body).encode() if body is not None else b""
            def json(self_inner):
                return body
        return R()


class TestHttpClient:
    def test_token_request_uses_basic_auth_and_form(self, ponto_settings):
        s = StubSession([(200, {"access_token": "a", "refresh_token": "r", "expires_in": 1800})])
        ponto.PontoClient(session=s).exchange_code("le-code", "le-verificateur")
        method, url, kw = s.calls[0]
        assert (method, url) == ("POST", "https://api.ibanity.com/ponto-connect/oauth2/token")
        assert kw["headers"]["Authorization"] == "Basic " + base64.b64encode(b"client-id:client-secret").decode()
        assert kw["data"] == {"grant_type": "authorization_code", "code": "le-code", "client_id": "client-id",
                              "redirect_uri": "https://resto.example.com/dashboard/banque", "code_verifier": "le-verificateur"}

    def test_reauthorization_request(self, ponto_settings):
        s = StubSession([(201, {"data": {"type": "reauthorizationRequest", "id": "r1", "links": {"redirect": "https://authorize.myponto.com/x"}}})])
        assert ponto.PontoClient(session=s).reauthorization_url("jeton", "acc-9") == "https://authorize.myponto.com/x"
        method, url, kw = s.calls[0]
        assert (method, url) == ("POST", "https://api.ibanity.com/ponto-connect/accounts/acc-9/reauthorization-requests")
        assert kw["json"]["data"]["attributes"] == {"redirectUri": "https://resto.example.com/dashboard/banque"}

    def test_authorization_url(self, ponto_settings):
        url = ponto.PontoClient(session=StubSession([])).authorization_url("etat", "v" * 60)
        q = parse_qs(urlparse(url).query)
        assert url.startswith("https://sandbox-authorization.myponto.com/oauth2/auth?") and q["scope"] == ["ai offline_access name"]
        assert q["redirect_uri"] == ["https://resto.example.com/dashboard/banque"] and q["response_type"] == ["code"] and q["client_id"] == ["client-id"]
        ponto_settings.PONTO_ENV = "live"
        assert ponto.PontoClient(session=StubSession([])).authorization_url("e", "v" * 60).startswith("https://authorization.myponto.com/oauth2/auth?")

    def test_pagination_follows_next_but_never_leaves_the_api(self, ponto_settings):
        nxt = "https://api.ibanity.com/ponto-connect/accounts?page[after]=x"
        s = StubSession([(200, {"data": [{"id": "1"}], "links": {"next": nxt}}), (200, {"data": [{"id": "2"}], "links": {}})])
        assert [a["id"] for a in ponto.PontoClient(session=s).accounts("jeton")] == ["1", "2"]
        assert s.calls[1][1] == nxt and s.calls[0][2]["headers"]["Authorization"] == "Bearer jeton"
        s = StubSession([(200, {"data": [], "links": {"next": "https://ailleurs.example.com/vol"}})])
        with pytest.raises(ponto.PontoError):
            ponto.PontoClient(session=s).accounts("jeton")

    def test_errors_are_parsed(self, ponto_settings):
        s = StubSession([(400, {"error": "invalid_grant", "error_description": "expired"}), (403, {"errors": [{"code": "forbidden", "detail": "nope"}]})])
        client = ponto.PontoClient(session=s)
        with pytest.raises(ponto.PontoError) as e:
            client.refresh("vieux")
        assert e.value.code == "invalid_grant" and e.value.invalid_grant and e.value.status == 400
        with pytest.raises(ponto.PontoError) as e:
            client.userinfo("jeton")
        assert e.value.code == "forbidden" and not e.value.invalid_grant

    def test_missing_settings_are_named(self, ponto_settings):
        assert ponto.missing_settings() == [] and ponto.is_configured()
        ponto_settings.PONTO_CLIENT_SECRET = ""; ponto_settings.PONTO_KEY_PATH = "/nulle/part.pem"
        assert ponto.missing_settings() == ["PONTO_CLIENT_SECRET", "PONTO_KEY_PATH (fichier introuvable)"]
        ponto_settings.PONTO_CLIENT_SECRET = "s"; ponto_settings.PONTO_API_URL = "http://127.0.0.1:9"; ponto_settings.DEBUG = False
        assert "PONTO_API_URL (https obligatoire)" in ponto.missing_settings()             # jamais de trafic bancaire en clair hors développement

    def test_setup_hints_explain_a_missing_file(self, ponto_settings, settings, tmp_path):
        assert ponto.setup_hints() == []
        (tmp_path / "certificate.pem").write_text("x")
        settings.PONTO_CERT_PATH = f" {tmp_path}/ponto_certificate.pem "                     # espace collé par mégarde : ignoré
        hints = ponto.setup_hints()
        assert f"PONTO_CERT_PATH vaut « {tmp_path}/ponto_certificate.pem »" in hints[0]
        assert hints[1] == f"Fichiers présents dans {tmp_path} : certificate.pem, private_key.pem."          # le nom réel du fichier saute aux yeux
        settings.PONTO_CERT_PATH = "/dossier/absent/cert.pem"
        assert "n'existe pas sur le serveur" in ponto.setup_hints()[1]
        settings.PONTO_CERT_PATH = str(tmp_path / "certificate.pem")
        assert ponto.setup_hints() == [] and ponto.is_configured()

    def test_digest_of_an_empty_body_is_the_documented_value(self):
        # Valeur publiée dans la documentation d'Isabel (« Security → HTTP Signature ») : c'est le SHA-512 d'un corps
        # vide, celui de toutes les lectures (GET) et de la suppression d'intégration (DELETE).
        expected = "SHA-512=z4PhNX7vuL3xVChQ1m2AB9Yg5AULVxXcg/SpIdNs6c5H0NE8XYXysP+DGNKHfuwvY7kxvUdBeoGlODJ6+SfaPg=="
        assert ponto.body_digest(None) == ponto.body_digest("") == ponto.body_digest(b"") == expected
        assert ponto.body_digest("a=1") != expected

    def test_signed_token_request_covers_body_and_basic_authorization(self, ponto_settings, tmp_path):
        import requests
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        (tmp_path / "sig.key").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        ponto_settings.PONTO_SIGNATURE_CERT_ID, ponto_settings.PONTO_SIGNATURE_KEY_PATH = "cert-1", str(tmp_path / "sig.key")

        class Capture(requests.Session):
            def send(self, prepared, **kwargs):
                self.sent, self.kwargs = prepared, kwargs
                r = requests.Response(); r.status_code = 200; r._content = b'{"access_token": "a", "refresh_token": "r"}'
                return r
        s = Capture()
        ponto.PontoClient(session=s).refresh("jeton-de-rafraichissement")
        h = {k.lower(): v for k, v in s.sent.headers.items()}
        assert "refresh_token=jeton-de-rafraichissement" in s.sent.body
        assert h["digest"] == ponto.body_digest(s.sent.body) and h["host"] == "api.ibanity.com" and h["authorization"].startswith("Basic ")
        names = _check_signature(h, "post /ponto-connect/oauth2/token", key.public_key())
        assert names == ["(request-target)", "host", "digest", "(created)", "authorization"] and s.kwargs["timeout"] == ponto.TIMEOUT

    def test_signature_settings_go_together(self, ponto_settings, tmp_path):
        assert not ponto.signature_enabled() and ponto.PontoClient(session=StubSession([])).signer is None
        ponto_settings.PONTO_SIGNATURE_CERT_ID = "cert-1"
        assert ponto.missing_settings() == ["PONTO_SIGNATURE_KEY_PATH"]
        ponto_settings.PONTO_SIGNATURE_KEY_PATH = str(tmp_path / "absente.key")
        assert ponto.missing_settings() == ["PONTO_SIGNATURE_KEY_PATH (fichier introuvable)"]
        assert any("PONTO_SIGNATURE_KEY_PATH vaut" in h for h in ponto.setup_hints())
        (tmp_path / "absente.key").write_text("pas une clé")
        with pytest.raises(ponto.PontoError) as e:
            ponto.PontoClient(session=StubSession([]))
        assert e.value.code == "certificate"

    def test_setup_hints_never_echo_a_pasted_key(self, ponto_settings, settings):
        settings.PONTO_KEY_PATH = "-----BEGIN ENCRYPTED PRIVATE KEY-----\nMIISECRET\n-----END ENCRYPTED PRIVATE KEY-----"
        hints = ponto.setup_hints()
        assert len(hints) == 1 and "contient le contenu du fichier" in hints[0] and "MIISECRET" not in " ".join(hints)
        assert "MIISECRET" not in " ".join(ponto.missing_settings())


def _make_cert(cn, issuer=None, issuer_key=None, ca=False):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    import ipaddress
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.now(dt_timezone.utc)
    b = (x509.CertificateBuilder().subject_name(name).issuer_name(issuer.subject if issuer else name).public_key(key.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=1))
         .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
    if not ca:
        b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
    return b.sign(issuer_key or key, hashes.SHA256()), key


def _check_signature(headers, request_target, public_key):
    """Vérifie l'en-tête Signature comme le fait Isabel API Hub ; rend la liste des en-têtes signés."""
    import base64, re, time
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    parts = dict(re.findall(r'(\w+)="?([^",]+)"?', headers["signature"].split(',signature="')[0]))
    signature = base64.b64decode(headers["signature"].split(',signature="')[1].rstrip('"'))
    names = re.search(r'headers="([^"]+)"', headers["signature"]).group(1).split(" ")
    assert abs(int(parts["created"]) - time.time()) < 60
    values = {"(request-target)": request_target, "(created)": parts["created"]}
    signing_string = "\n".join(f"{n}: {values.get(n) or headers[n]}" for n in names)
    public_key.verify(signature, signing_string.encode(), padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256())    # lève si invalide
    return names


def test_client_certificate_with_passphrase_reaches_a_mutual_tls_server(ponto_settings, tmp_path):
    """Le point le plus délicat du client : présenter un certificat dont la clé privée est protégée par une phrase secrète."""
    from cryptography.hazmat.primitives import serialization
    pem = serialization.Encoding.PEM
    ca_cert, ca_key = _make_cert("CA de test", ca=True)
    srv_cert, srv_key = _make_cert("localhost", ca_cert, ca_key)
    cli_cert, cli_key = _make_cert("application de test", ca_cert, ca_key)
    files = {}
    for name, data in (("ca.pem", ca_cert.public_bytes(pem)), ("srv.pem", srv_cert.public_bytes(pem)), ("cli.pem", cli_cert.public_bytes(pem)),
                       ("srv.key", srv_key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())),
                       ("cli.key", cli_key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.BestAvailableEncryption(b"phrase-secrete")))):
        files[name] = tmp_path / name
        files[name].write_bytes(data)
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen["client"] = dict(x[0] for x in self.connection.getpeercert()["subject"])["commonName"]
            seen["path"], seen["headers"] = self.path, {k.lower(): v for k, v in self.headers.items()}
            body = json.dumps({"sub": "org", "name": "Org"}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)
        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(files["srv.pem"], files["srv.key"]); ctx.load_verify_locations(files["ca.pem"]); ctx.verify_mode = ssl.CERT_REQUIRED
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        ponto_settings.PONTO_API_URL = f"https://127.0.0.1:{server.server_port}"
        ponto_settings.PONTO_CERT_PATH, ponto_settings.PONTO_KEY_PATH = str(files["cli.pem"]), str(files["cli.key"])
        ponto_settings.PONTO_KEY_PASSPHRASE, ponto_settings.PONTO_CA_BUNDLE = "phrase-secrete", str(files["ca.pem"])
        assert ponto.PontoClient().userinfo("jeton") == {"sub": "org", "name": "Org"}
        assert seen["client"] == "application de test"
        assert "signature" not in seen["headers"] and "digest" not in seen["headers"]      # sans réglage de signature : requête inchangée

        # Signature HTTP (exigible en réel) : vérifiée sur la requête telle qu'elle arrive au serveur
        from cryptography.hazmat.primitives.asymmetric import rsa
        sig_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        (tmp_path / "sig.key").write_bytes(sig_key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.BestAvailableEncryption(b"phrase-de-signature")))
        ponto_settings.PONTO_SIGNATURE_CERT_ID, ponto_settings.PONTO_SIGNATURE_KEY_PATH = "62f02718-eeee-46e1-b5eb-e8fd6e799c2e", str(tmp_path / "sig.key")
        ponto_settings.PONTO_SIGNATURE_KEY_PASSPHRASE = "phrase-de-signature"
        assert ponto.signature_enabled() and ponto.is_configured()
        list(ponto.PontoClient().transaction_pages("jeton", "compte-1", max_pages=1))
        assert seen["path"].startswith("/ponto-connect/accounts/compte-1/transactions?page")
        signed = _check_signature(seen["headers"], f"get {seen['path']}", sig_key.public_key())
        assert signed[:5] == ["(request-target)", "host", "digest", "(created)", "authorization"]
        assert seen["headers"]["host"] == f"127.0.0.1:{server.server_port}" and seen["headers"]["digest"] == ponto.body_digest(b"")
        assert 'keyId="62f02718-eeee-46e1-b5eb-e8fd6e799c2e"' in seen["headers"]["signature"] and 'algorithm="hs2019"' in seen["headers"]["signature"]
        ponto_settings.PONTO_KEY_PASSPHRASE = "mauvaise"
        with pytest.raises(ponto.PontoError) as e:
            ponto.PontoClient()
        assert e.value.code == "certificate"
    finally:
        server.shutdown()
