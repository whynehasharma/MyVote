"""Phase 1 tests: Authentication, PBKDF2 compatibility, RBAC enforcement, state sync, and rate limiting."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.security.auth import (
    create_session_token,
    hash_password_pbkdf2,
    reset_revoked_tokens,
    verify_password_pbkdf2,
)
from app.security.rate_limit import rate_limiter
from app.services.state_store import state_store


@pytest.fixture(autouse=True)
def reset_state():
    state_store.reset_to_defaults()
    rate_limiter.reset()
    reset_revoked_tokens()
    yield
    state_store.reset_to_defaults()
    rate_limiter.reset()
    reset_revoked_tokens()


client = TestClient(app)


def _login(email: str, password: str) -> tuple[str, dict]:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    body = resp.json()
    return body["access_token"], body["user"]


def test_pbkdf2_matches_frontend_format():
    hashed = hash_password_pbkdf2("SecurePass123")
    assert hashed.startswith("pbkdf2$100000$")
    valid, needs_upgrade = verify_password_pbkdf2("SecurePass123", hashed)
    assert valid is True
    assert needs_upgrade is False
    bad, _ = verify_password_pbkdf2("WrongPass", hashed)
    assert bad is False


def test_health_endpoint():
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["service"] == "votebot-ai-service"


def test_auth_and_tampered_token_rejected():
    token, user = _login("voter@example.com", "voter")
    assert user["role"] == "voter"

    # Tamper token signature
    parts = token.split(".")
    tampered = f"{parts[0]}.{parts[1]}.invalid_signature"
    resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {tampered}"})
    assert resp.status_code == 401

    # Unauthenticated request rejected
    resp_unauth = client.get("/api/elections")
    assert resp_unauth.status_code == 401


def test_voter_cannot_access_admin_endpoints_or_admin_sync():
    voter_token, _ = _login("voter@example.com", "voter")
    headers = {"Authorization": f"Bearer {voter_token}"}

    # Voter cannot access admin stats
    resp_stats = client.get("/api/admin/stats", headers=headers)
    assert resp_stats.status_code == 403

    # Voter cannot overwrite elections/users via admin sync
    resp_sync = client.post(
        "/api/state/sync",
        json={"elections": []},
        headers=headers,
    )
    assert resp_sync.status_code == 403

    # Even if a forged token claims role='admin' for voter ID, server store enforces voter role!
    forged_claim_token = create_session_token(
        user_id="voter", email="voter@example.com", role="admin"
    )
    resp_forged = client.get(
        "/api/admin/stats",
        headers={"Authorization": f"Bearer {forged_claim_token}"},
    )
    assert resp_forged.status_code == 403


def test_admin_can_access_stats_and_sync_state():
    admin_token, _ = _login("admin@example.com", "admin")
    headers = {"Authorization": f"Bearer {admin_token}"}

    resp_stats = client.get("/api/admin/stats", headers=headers)
    assert resp_stats.status_code == 200
    stats = resp_stats.json()["statistics"]
    assert stats["elections"]["total"] == 1
    assert stats["users"]["total"] == 2

    # Admin syncs a new election
    resp_sync = client.post(
        "/api/state/sync",
        json={
            "elections": [
                {
                    "id": "el_board",
                    "title": "Board Election 2026",
                    "active": True,
                    "candidates": [
                        {"id": "c_a", "label": "Candidate A"},
                        {"id": "c_b", "label": "Candidate B"},
                    ],
                    "votes": {"c_a": 1, "c_b": 0},
                }
            ]
        },
        headers=headers,
    )
    assert resp_sync.status_code == 200
    assert resp_sync.json()["counts"]["elections"] == 1


def test_voter_ballot_sync_enforces_one_vote():
    voter_token, _ = _login("voter@example.com", "voter")
    headers = {"Authorization": f"Bearer {voter_token}"}

    r1 = client.post(
        "/api/state/vote-recorded",
        json={
            "election_id": "el_sample",
            "candidate_id": "c_1",
            "voted_election_ids": ["el_sample"],
        },
        headers=headers,
    )
    assert r1.status_code == 200

    # Duplicate vote rejected
    r2 = client.post(
        "/api/state/vote-recorded",
        json={
            "election_id": "el_sample",
            "candidate_id": "c_2",
            "voted_election_ids": ["el_sample"],
        },
        headers=headers,
    )
    assert r2.status_code == 409


def test_logout_revokes_token():
    voter_token, _ = _login("voter@example.com", "voter")
    headers = {"Authorization": f"Bearer {voter_token}"}

    assert client.get("/api/auth/me", headers=headers).status_code == 200
    assert client.post("/api/auth/logout", headers=headers).status_code == 200
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_rate_limiter_enforced(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "rate_limit_requests", 2)
    monkeypatch.setattr(cfg, "rate_limit_window_seconds", 60)

    r1 = client.post("/api/auth/login", json={"email": "voter@example.com", "password": "voter"})
    r2 = client.post("/api/auth/login", json={"email": "voter@example.com", "password": "voter"})
    r3 = client.post("/api/auth/login", json={"email": "voter@example.com", "password": "voter"})
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
