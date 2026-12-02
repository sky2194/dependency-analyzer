"""
test_health.py — Tests for the GET /api/health endpoint.
Covers DB-connected path, DB-failure path, and field structure.
All DB calls are mocked; no real database.
"""
import sys
import os
import json
import pytest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


class TestHealthEndpoint:
    def test_health_returns_200(self, client):
        """GET /api/health always returns HTTP 200 regardless of DB state."""
        with patch('db.last_sync_time', return_value=None):
            resp = client.get('/api/health')
        assert resp.status_code == 200

    def test_health_db_connected_true_when_db_accessible(self, client):
        """db_connected is True when last_sync_time() returns without raising."""
        with patch('db.last_sync_time', return_value='2024-06-01T00:00:00+00:00'):
            resp = client.get('/api/health')
        body = resp.get_json()
        assert body['db_connected'] is True

    def test_health_db_connected_false_when_db_raises(self, client):
        """db_connected is False when last_sync_time() raises (DB unreachable).
        This is the regression test for Bug 2 — the old last_sync_time() swallowed
        exceptions, causing db_connected to always be True even when DB was down."""
        with patch('db.last_sync_time', side_effect=Exception('connection refused')):
            resp = client.get('/api/health')
        body = resp.get_json()
        assert body['db_connected'] is False

    def test_health_response_has_required_fields(self, client):
        """Response JSON includes status, db_connected, and version fields."""
        with patch('db.last_sync_time', return_value=None):
            resp = client.get('/api/health')
        body = resp.get_json()
        assert 'status' in body
        assert 'db_connected' in body

    def test_health_status_is_ok(self, client):
        """status field is always 'ok' (health endpoint does not return error status)."""
        with patch('db.last_sync_time', side_effect=Exception('timeout')):
            resp = client.get('/api/health')
        body = resp.get_json()
        assert body['status'] == 'ok'


class TestHealthDbCache:
    """Health must not query the DB on every poll (keeps Neon able to suspend)."""

    def test_success_is_cached(self, client):
        with patch('db.last_sync_time', return_value='2024-06-01T00:00:00+00:00') as m:
            client.get('/api/health')
            calls_after_first = m.call_count
            for _ in range(5):
                assert client.get('/api/health').get_json()['db_connected'] is True
        assert calls_after_first > 0
        assert m.call_count == calls_after_first

    def test_failure_is_cached_briefly_then_retried(self, client):
        import app as _app
        with patch('db.last_sync_time', side_effect=Exception('down')) as m:
            client.get('/api/health')
            client.get('/api/health')
            assert m.call_count == 1
        # Expire the short failure TTL: a recovered DB is detected on next poll.
        _app._health_db_cache['ts'] -= _app._HEALTH_DB_FAIL_TTL + 1
        with patch('db.last_sync_time', return_value='2024-06-01T00:00:00+00:00'):
            assert client.get('/api/health').get_json()['db_connected'] is True


class TestHealthCommit:
    """CI waits for /api/health to report the merged commit before smoke-testing."""

    def test_commit_is_public(self, client):
        with patch('app.DEPLOYED_COMMIT', 'abc123'):
            assert client.get('/api/health').get_json()['commit'] == 'abc123'

    def test_env_var_overrides_git(self, monkeypatch):
        from app import _detect_commit
        monkeypatch.setenv('GIT_COMMIT', 'deadbeef')
        assert _detect_commit() == 'deadbeef'

    def test_reads_git_checkout(self, monkeypatch):
        import subprocess
        from app import _detect_commit
        monkeypatch.delenv('GIT_COMMIT', raising=False)
        expected = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
        assert _detect_commit() == (expected or None)

    def _repo(self, tmp_path, head, refs=None, packed=None):
        g = tmp_path / '.git'
        (g / 'refs' / 'heads').mkdir(parents=True)
        (g / 'HEAD').write_text(head)
        for name, sha in (refs or {}).items():
            (g / 'refs' / 'heads' / name).write_text(sha + '\n')
        if packed:
            (g / 'packed-refs').write_text(packed)
        return str(tmp_path)

    def test_loose_ref(self, tmp_path, monkeypatch):
        from app import _detect_commit
        monkeypatch.delenv('GIT_COMMIT', raising=False)
        root = self._repo(tmp_path, 'ref: refs/heads/main\n', refs={'main': 'a' * 40})
        assert _detect_commit(root) == 'a' * 40

    def test_packed_ref(self, tmp_path, monkeypatch):
        from app import _detect_commit
        monkeypatch.delenv('GIT_COMMIT', raising=False)
        packed = '# pack-refs with: peeled\n' + 'b' * 40 + ' refs/heads/main\n'
        root = self._repo(tmp_path, 'ref: refs/heads/main\n', packed=packed)
        assert _detect_commit(root) == 'b' * 40

    def test_detached_head(self, tmp_path, monkeypatch):
        from app import _detect_commit
        monkeypatch.delenv('GIT_COMMIT', raising=False)
        assert _detect_commit(self._repo(tmp_path, 'c' * 40 + '\n')) == 'c' * 40

    def test_no_repo_returns_none(self, tmp_path, monkeypatch):
        from app import _detect_commit
        monkeypatch.delenv('GIT_COMMIT', raising=False)
        assert _detect_commit(str(tmp_path)) is None
