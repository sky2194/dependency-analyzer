"""Regression tests for health-token, rate-limit and CORS hardening."""
import pytest
from unittest.mock import patch

PRIVATE_KEYS = {'allowed_origins', 'rate_limit', 'nvd_api_key_configured'}


class TestHealthInternalToken:
    def test_empty_header_does_not_unlock_when_token_unset(self, client, monkeypatch):
        monkeypatch.delenv('INTERNAL_TOKEN', raising=False)
        body = client.get('/api/health', headers={'X-Internal-Token': ''}).get_json()
        assert not PRIVATE_KEYS & body.keys()

    def test_missing_header_does_not_unlock_when_token_unset(self, client, monkeypatch):
        monkeypatch.delenv('INTERNAL_TOKEN', raising=False)
        assert not PRIVATE_KEYS & client.get('/api/health').get_json().keys()

    def test_wrong_token_rejected(self, client, monkeypatch):
        monkeypatch.setenv('INTERNAL_TOKEN', 's3cret')
        body = client.get('/api/health', headers={'X-Internal-Token': 'nope'}).get_json()
        assert not PRIVATE_KEYS & body.keys()

    def test_correct_token_unlocks(self, client, monkeypatch):
        monkeypatch.setenv('INTERNAL_TOKEN', 's3cret')
        body = client.get('/api/health', headers={'X-Internal-Token': 's3cret'}).get_json()
        assert PRIVATE_KEYS <= body.keys()


class TestClientId:
    def _cid(self, xff=None, remote='10.0.0.1'):
        from app import app, get_client_id
        headers = {'X-Forwarded-For': xff} if xff is not None else {}
        with app.test_request_context(headers=headers, environ_base={'REMOTE_ADDR': remote}):
            return get_client_id()

    def test_uses_hop_added_by_proxy_not_spoofed_one(self):
        assert self._cid('6.6.6.6, 203.0.113.9') == '203.0.113.9'

    def test_single_hop(self):
        assert self._cid('203.0.113.9') == '203.0.113.9'

    def test_falls_back_to_remote_addr(self):
        assert self._cid() == '10.0.0.1'

    def test_spoofed_ips_are_still_rate_limited(self, client):
        from app import RATE_LIMIT
        statuses = []
        for i in range(RATE_LIMIT + 5):
            r = client.post('/api/scan', json={},
                            headers={'X-Forwarded-For': f'1.2.3.{i}, 198.51.100.7'})
            statuses.append(r.status_code)
        assert 429 in statuses


class TestRateLimiterPrune:
    def test_idle_clients_are_pruned(self):
        from app import RateLimiter, RATE_WINDOW
        rl = RateLimiter()
        with patch('app.time.time', return_value=1000.0):
            for i in range(50):
                rl.is_allowed(f'c{i}')
        with patch('app.time.time', return_value=1000.0 + RATE_WINDOW + 1):
            rl.is_allowed('fresh')
        assert set(rl._store) == {'fresh'}


class TestCorsOrigins:
    @pytest.mark.parametrize('origin', [
        'https://dependency-analyzer-git-main-sky2194s-projects.vercel.app',
        'https://dependency-analyzer-abc123xyz-sky2194s-projects.vercel.app',
    ])
    def test_project_previews_allowed(self, origin):
        from app import is_origin_allowed
        assert is_origin_allowed(origin)

    @pytest.mark.parametrize('origin', [
        'https://evil.vercel.app',
        'https://dependency-analyzer-x-otherteam.vercel.app',
        'http://dependency-analyzer-git-main-sky2194s-projects.vercel.app',
        'https://dependency-analyzer-git-main-sky2194s-projects.vercel.app.evil.com',
    ])
    def test_other_vercel_sites_rejected(self, origin):
        from app import is_origin_allowed
        assert not is_origin_allowed(origin)

    def test_configured_origins_still_allowed(self):
        from app import is_origin_allowed, ALLOWED_ORIGINS
        assert all(is_origin_allowed(o) for o in ALLOWED_ORIGINS if o != '*')
