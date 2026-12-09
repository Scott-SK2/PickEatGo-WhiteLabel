"""Limites de débit : navigation anonyme large, essais de connexion plafonnés à part."""
import pytest
from django.conf import settings
from django.core.cache import cache
from rest_framework.throttling import ScopedRateThrottle


@pytest.fixture(autouse=True)
def clean_counters():
    cache.clear()
    yield
    cache.clear()


def test_rates():
    rates = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
    assert rates["anon"] == "600/hour"            # plusieurs clients derrière la même adresse IP
    assert rates["auth"] == "100/hour"            # les essais de mots de passe ne profitent pas du relèvement


@pytest.mark.django_db
class TestAuthScope:
    @pytest.fixture
    def tight(self, monkeypatch):
        monkeypatch.setitem(ScopedRateThrottle.THROTTLE_RATES, "auth", "3/hour")

    def test_login_attempts_are_capped_on_their_own(self, api_client, client_user, tight):
        codes = [api_client.post("/api/v1/auth/login/", {"email": client_user.email, "password": "faux"}, format="json").status_code for _ in range(4)]
        assert codes == [401, 401, 401, 429]
        # la navigation anonyme, elle, n'est pas touchée par ce plafond
        assert api_client.get("/api/v1/restaurants/").status_code == 200

    def test_register_and_reset_confirm_share_the_cap(self, api_client, tight):
        for _ in range(2):
            assert api_client.post("/api/v1/auth/register/", {}, format="json").status_code == 400
        assert api_client.post("/api/v1/auth/password-reset/confirm/", {"uid": "x", "token": "y", "new_password": "abcdefgh"}, format="json").status_code == 400
        assert api_client.post("/api/v1/auth/login/", {"email": "a@b.be", "password": "x"}, format="json").status_code == 429

    def test_browsing_does_not_consume_login_attempts(self, api_client, client_user, tight):
        for _ in range(6):
            assert api_client.get("/api/v1/restaurants/").status_code == 200
        assert api_client.post("/api/v1/auth/login/", {"email": client_user.email, "password": "faux"}, format="json").status_code == 401
