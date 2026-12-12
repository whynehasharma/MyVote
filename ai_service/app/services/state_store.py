"""Thread-safe in-memory state store mirroring MyVote's localStorage schema.

Preserves localStorage as the primary frontend persistence without introducing an
extra database while enforcing server-side verification, PBKDF2 auth, and RBAC.
"""

from __future__ import annotations

import copy
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status

from app.models.schemas import (
    AdminStateSyncRequest,
    ElectionPayload,
)
from app.security.auth import hash_password_pbkdf2, verify_password_pbkdf2


def _now_ms() -> int:
    return int(time.time() * 1000)


def _format_ms(ts_ms: Optional[int]) -> Optional[str]:
    if not ts_ms:
        return None
    return datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC"
    )


def _format_remaining(ends_ms: Optional[int], now_ms: Optional[int] = None) -> Optional[str]:
    if not ends_ms:
        return None
    now = now_ms or _now_ms()
    left = ends_ms - now
    if left <= 0:
        return "Closed"
    days = left // 86_400_000
    hrs = (left % 86_400_000) // 3_600_000
    mins = (left % 3_600_000) // 60_000
    secs = (left % 60_000) // 1000
    parts = []
    if days > 0:
        parts.append(f"{days}d")
    parts.append(f"{hrs}h {mins}m {secs}s")
    return "Ends in " + " ".join(parts)


class VotingStateStore:
    """In-memory synchronized mirror of MyVote users, elections, votes, and audit logs."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._users: List[Dict[str, Any]] = []
        self._elections: List[Dict[str, Any]] = []
        self._audit_logs: List[Dict[str, Any]] = []
        self._user_votes: Dict[str, set[str]] = {}
        self.reset_to_defaults()

    def reset_to_defaults(self) -> None:
        with self._lock:
            now = _now_ms()
            self._users = [
                {
                    "id": "admin",
                    "name": "Administrator",
                    "email": "admin@example.com",
                    "role": "admin",
                    "password": hash_password_pbkdf2("admin"),
                    "status": "active",
                    "createdAt": now,
                },
                {
                    "id": "voter",
                    "name": "Sample Voter",
                    "email": "voter@example.com",
                    "role": "voter",
                    "password": hash_password_pbkdf2("voter"),
                    "status": "active",
                    "createdAt": now,
                },
            ]
            self._elections = [
                {
                    "id": "el_sample",
                    "title": "Student Council President Election 2026",
                    "active": True,
                    "ends": now + 3 * 24 * 60 * 60 * 1000,
                    "candidates": [
                        {"id": "c_1", "label": "Jane Doe (Tech & Innovation)"},
                        {"id": "c_2", "label": "John Smith (Campus Culture)"},
                        {"id": "c_3", "label": "Alice Walker (Student Welfare)"},
                    ],
                    "votes": {"c_1": 4, "c_2": 3, "c_3": 2},
                    "createdAt": now,
                }
            ]
            self._audit_logs = [
                {
                    "id": "a_init",
                    "time": now,
                    "user": "system",
                    "action": "system_initialized",
                    "meta": {"version": "2.0-react"},
                }
            ]
            self._user_votes = {}

    @staticmethod
    def _sanitize_user_public(user: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": user["id"],
            "name": user["name"],
            "email": user["email"],
            "role": user["role"],
            "status": user.get("status", "active"),
            "createdAt": user.get("createdAt"),
        }

    def _append_audit(self, action: str, meta: Dict[str, Any], user_email: str = "system") -> None:
        entry = {
            "id": f"a_{uuid.uuid4().hex[:10]}",
            "time": _now_ms(),
            "user": user_email,
            "action": action,
            "meta": meta,
        }
        self._audit_logs = [entry, *self._audit_logs][:1000]

    def _auto_close_expired_unlocked(self) -> None:
        now = _now_ms()
        for el in self._elections:
            if el.get("active") and el.get("ends") and int(el["ends"]) <= now:
                el["active"] = False
                self._append_audit(
                    "election_auto_close",
                    {"id": el["id"], "title": el["title"]},
                    "system",
                )

    # ------------------------------------------------------------------
    # Authentication & User Registry Methods
    # ------------------------------------------------------------------
    def get_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for user in self._users:
                if user["id"] == user_id:
                    return self._sanitize_user_public(user)
            return None

    def authenticate_user(self, email: str, password: str) -> Dict[str, Any]:
        clean_email = email.strip().lower()
        with self._lock:
            target = next(
                (u for u in self._users if u["email"].strip().lower() == clean_email),
                None,
            )
            if not target:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid email or password.",
                )

            valid, needs_upgrade = verify_password_pbkdf2(password, target.get("password", ""))
            if not valid:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid email or password.",
                )

            if target.get("status", "active") != "active":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Account is suspended or inactive.",
                )

            if needs_upgrade:
                target["password"] = hash_password_pbkdf2(password)

            self._append_audit("ai_session_login", {"email": target["email"]}, target["email"])
            return self._sanitize_user_public(target)

    def register_user(
        self,
        name: str,
        email: str,
        password: str,
        role: str = "voter",
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        clean_email = email.strip().lower()
        clean_role = "admin" if role == "admin" else "voter"
        with self._lock:
            if any(u["email"].strip().lower() == clean_email for u in self._users):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This email address is already registered.",
                )

            new_user = {
                "id": user_id or f"u_{uuid.uuid4().hex[:10]}",
                "name": name.strip(),
                "email": email.strip(),
                "role": clean_role,
                "password": hash_password_pbkdf2(password),
                "status": "active",
                "createdAt": _now_ms(),
            }
            self._users.append(new_user)
            self._append_audit(
                "signup",
                {"email": new_user["email"], "role": new_user["role"]},
                new_user["email"],
            )
            return self._sanitize_user_public(new_user)

    def update_user_password(
        self,
        target_user_id: str,
        new_password: str,
        current_password: Optional[str] = None,
        actor_role: str = "voter",
        actor_id: str = "",
        actor_email: str = "system",
    ) -> None:
        with self._lock:
            user = next((u for u in self._users if u["id"] == target_user_id), None)
            if not user:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="User not found.",
                )

            is_admin_bypass = actor_role == "admin" and actor_id != target_user_id
            if not is_admin_bypass:
                if actor_id != target_user_id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Cannot change another user's password.",
                    )
                if not current_password:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Current password is required.",
                    )
                valid, _ = verify_password_pbkdf2(current_password, user.get("password", ""))
                if not valid:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Current password is incorrect.",
                    )

            user["password"] = hash_password_pbkdf2(new_password)
            self._append_audit(
                "change_password",
                {"targetUserId": target_user_id, "adminBypass": is_admin_bypass},
                actor_email,
            )

    def update_user_profile(
        self,
        user_id: str,
        name: str,
        email: Optional[str],
        actor_role: str,
    ) -> Dict[str, Any]:
        with self._lock:
            user = next((u for u in self._users if u["id"] == user_id), None)
            if not user:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="User not found.",
                )

            user["name"] = name.strip()
            if email and actor_role == "admin":
                clean_email = email.strip().lower()
                if any(
                    u["email"].strip().lower() == clean_email and u["id"] != user_id
                    for u in self._users
                ):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Email is already registered to another account.",
                    )
                user["email"] = email.strip()

            self._append_audit(
                "update_profile", {"userId": user_id}, user["email"]
            )
            return self._sanitize_user_public(user)

    # ------------------------------------------------------------------
    # State Synchronization (Validated & Role-Gated)
    # ------------------------------------------------------------------
    def sync_admin_state(
        self, payload: AdminStateSyncRequest, actor_user_id: str
    ) -> Dict[str, int]:
        with self._lock:
            synced_elections: List[Dict[str, Any]] = []
            for el in payload.elections:
                synced_elections.append(
                    {
                        "id": el.id,
                        "title": el.title.strip(),
                        "active": bool(el.active),
                        "ends": el.ends,
                        "candidates": [
                            {"id": c.id, "label": c.label.strip()} for c in el.candidates
                        ],
                        "votes": dict(el.votes),
                        "createdAt": el.createdAt or _now_ms(),
                    }
                )
            self._elections = synced_elections
            self._auto_close_expired_unlocked()

            if payload.users is not None:
                existing_by_id = {u["id"]: u for u in self._users}
                existing_by_email = {
                    u["email"].strip().lower(): u for u in self._users
                }
                updated_users: List[Dict[str, Any]] = []
                for item in payload.users:
                    prev = existing_by_id.get(item.id) or existing_by_email.get(
                        item.email.strip().lower()
                    )
                    pw_value = None
                    if item.passwordHash and item.passwordHash.startswith("pbkdf2$"):
                        pw_value = item.passwordHash
                    elif prev:
                        pw_value = prev.get("password")
                    else:
                        # Fallback hash only for legacy un-hashed default accounts
                        if item.email.strip().lower() == "admin@example.com":
                            pw_value = hash_password_pbkdf2("admin")
                        elif item.email.strip().lower() == "voter@example.com":
                            pw_value = hash_password_pbkdf2("voter")
                        else:
                            pw_value = ""

                    updated_users.append(
                        {
                            "id": item.id,
                            "name": item.name.strip(),
                            "email": item.email.strip(),
                            "role": "admin" if item.role == "admin" else "voter",
                            "status": item.status or "active",
                            "createdAt": item.createdAt or (prev.get("createdAt") if prev else _now_ms()),
                            "password": pw_value,
                        }
                    )
                if updated_users:
                    self._users = updated_users

            if payload.audit_logs is not None:
                self._audit_logs = [
                    {
                        "id": entry.id,
                        "time": entry.time,
                        "action": entry.action,
                        "user": entry.user or "system",
                        "meta": dict(entry.meta or {}),
                    }
                    for entry in payload.audit_logs[:1000]
                ]

            if payload.voted_election_ids is not None:
                known_ids = {e["id"] for e in self._elections}
                self._user_votes[actor_user_id] = {
                    eid for eid in payload.voted_election_ids if eid in known_ids
                }

            return {
                "elections": len(self._elections),
                "users": len(self._users),
                "audit_logs": len(self._audit_logs),
            }

    def sync_voter_session_votes(
        self, user_id: str, voted_election_ids: List[str]
    ) -> List[str]:
        with self._lock:
            known_ids = {e["id"] for e in self._elections}
            existing = self._user_votes.get(user_id, set())
            merged = existing | {eid for eid in voted_election_ids if eid in known_ids}
            self._user_votes[user_id] = merged
            return sorted(merged)

    def record_voter_ballot(
        self,
        user_id: str,
        user_email: str,
        election_id: str,
        candidate_id: str,
        voted_election_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Validate and mirror a voter's cast ballot using the exact MyVote invariants."""
        with self._lock:
            self._auto_close_expired_unlocked()
            election = next((e for e in self._elections if e["id"] == election_id), None)
            if not election:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Election not found.",
                )
            if not election.get("active"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="This election is not currently active.",
                )
            if election.get("ends") and int(election["ends"]) <= _now_ms():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="This election has closed.",
                )
            if not any(c["id"] == candidate_id for c in election.get("candidates", [])):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Selected candidate was not found in this election.",
                )

            voted_set = self._user_votes.setdefault(user_id, set())
            if election_id in voted_set:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="You have already voted in this election.",
                )

            votes = election.setdefault("votes", {})
            votes[candidate_id] = int(votes.get(candidate_id, 0)) + 1
            voted_set.add(election_id)

            if voted_election_ids:
                known_ids = {e["id"] for e in self._elections}
                voted_set.update(eid for eid in voted_election_ids if eid in known_ids)

            self._append_audit(
                "vote",
                {"election": election_id, "electionTitle": election["title"]},
                user_email,
            )
            return {
                "election_id": election_id,
                "recorded": True,
                "total_ballots": sum(int(v) for v in votes.values()),
            }

    # ------------------------------------------------------------------
    # Read-Only Query Methods (Used by REST Endpoints & LangChain Tools)
    # ------------------------------------------------------------------
    def _filter_elections(
        self, elections: List[Dict[str, Any]], query: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        if not query or not query.strip():
            return elections
        q = query.strip().lower()
        if q in {"active", "open", "ongoing", "current"}:
            return [e for e in elections if e.get("active")]
        if q in {"closed", "past", "ended", "completed", "inactive"}:
            return [e for e in elections if not e.get("active")]
        if q in {"all", "*"}:
            return elections
        matched = [
            e
            for e in elections
            if q in e["title"].lower() or q == e["id"].lower()
        ]
        return matched

    def get_elections_snapshot(
        self, active_only: bool = False, election_query: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        with self._lock:
            self._auto_close_expired_unlocked()
            now = _now_ms()
            items = list(self._elections)
            if active_only:
                items = [e for e in items if e.get("active")]
            if election_query:
                items = self._filter_elections(items, election_query)

            results: List[Dict[str, Any]] = []
            for el in items:
                ends = el.get("ends")
                total_votes = sum(int(v) for v in el.get("votes", {}).values())
                results.append(
                    {
                        "id": el["id"],
                        "title": el["title"],
                        "status": "Active" if el.get("active") else "Closed",
                        "active": bool(el.get("active")),
                        "closing_time": _format_ms(ends) if ends else "No scheduled deadline",
                        "countdown": _format_remaining(ends, now) if ends else None,
                        "candidate_count": len(el.get("candidates", [])),
                        "candidates": [
                            {"id": c["id"], "label": c["label"], "ballot_position": idx + 1}
                            for idx, c in enumerate(el.get("candidates", []))
                        ],
                        "total_votes_cast": total_votes,
                        "created_at": _format_ms(el.get("createdAt")),
                    }
                )
            return results

    def get_candidate_details(
        self,
        election_query: Optional[str] = None,
        candidate_query: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        with self._lock:
            self._auto_close_expired_unlocked()
            elections = self._filter_elections(list(self._elections), election_query)
            if not elections and election_query:
                # Try scanning all elections in case query referred to candidate only
                elections = list(self._elections)

            cq = (candidate_query or "").strip().lower()
            matches: List[Dict[str, Any]] = []

            for el in elections:
                votes_map = el.get("votes", {})
                total_votes = sum(int(v) for v in votes_map.values())
                candidates = el.get("candidates", [])
                for idx, cand in enumerate(candidates):
                    if cq and cq not in cand["label"].lower() and cq != cand["id"].lower():
                        continue
                    v_count = int(votes_map.get(cand["id"], 0))
                    pct = round((v_count / total_votes) * 100, 1) if total_votes > 0 else 0.0
                    matches.append(
                        {
                            "candidate_id": cand["id"],
                            "label": cand["label"],
                            "ballot_position": idx + 1,
                            "election_id": el["id"],
                            "election_title": el["title"],
                            "election_active": bool(el.get("active")),
                            "current_votes": v_count,
                            "vote_share_percent": pct,
                        }
                    )
            return matches

    def get_election_results(self, election_query: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            self._auto_close_expired_unlocked()
            elections = self._filter_elections(list(self._elections), election_query)
            results: List[Dict[str, Any]] = []

            for el in elections:
                votes_map = el.get("votes", {})
                candidates = el.get("candidates", [])
                total_votes = sum(int(v) for v in votes_map.values())

                standings = []
                max_votes = -1
                for c in candidates:
                    count = int(votes_map.get(c["id"], 0))
                    if count > max_votes:
                        max_votes = count
                    pct = round((count / total_votes) * 100, 1) if total_votes > 0 else 0.0
                    standings.append(
                        {
                            "candidate_id": c["id"],
                            "label": c["label"],
                            "votes": count,
                            "percentage": pct,
                        }
                    )

                standings_sorted = sorted(standings, key=lambda x: x["votes"], reverse=True)
                leaders = (
                    [s["label"] for s in standings_sorted if s["votes"] == max_votes and max_votes > 0]
                    if max_votes > 0
                    else []
                )

                results.append(
                    {
                        "election_id": el["id"],
                        "title": el["title"],
                        "status": "Active" if el.get("active") else "Closed",
                        "closing_time": _format_ms(el.get("ends")) if el.get("ends") else None,
                        "total_votes_cast": total_votes,
                        "leaders": leaders,
                        "is_tie": len(leaders) > 1,
                        "standings": standings_sorted,
                    }
                )
            return results

    def get_voting_status_for_user(
        self, user_id: str, election_query: Optional[str] = None
    ) -> Dict[str, Any]:
        with self._lock:
            self._auto_close_expired_unlocked()
            user = next((u for u in self._users if u["id"] == user_id), None)
            if not user:
                return {"eligible": False, "reason": "User record not found.", "elections": []}

            is_active_account = user.get("status", "active") == "active"
            voted_set = self._user_votes.get(user_id, set())
            elections = self._filter_elections(list(self._elections), election_query)
            now = _now_ms()

            statuses = []
            for el in elections:
                already_voted = el["id"] in voted_set
                has_candidates = len(el.get("candidates", [])) > 0
                expired = bool(el.get("ends") and int(el["ends"]) <= now)
                is_open = bool(el.get("active")) and not expired

                can_vote = is_active_account and is_open and not already_voted and has_candidates
                if already_voted:
                    reason = "You have already cast your ballot in this election (one vote per user enforced)."
                elif expired:
                    reason = "This election's closing deadline has passed."
                elif not el.get("active"):
                    reason = "This election is currently closed/inactive."
                elif not has_candidates:
                    reason = "No candidates have been registered for this election yet."
                elif not is_active_account:
                    reason = "Your account status is not active."
                else:
                    reason = "Eligible and open for voting."

                statuses.append(
                    {
                        "election_id": el["id"],
                        "title": el["title"],
                        "election_active": bool(el.get("active")),
                        "has_voted": already_voted,
                        "can_vote": can_vote,
                        "reason": reason,
                        "closing_time": _format_ms(el.get("ends")) if el.get("ends") else "No scheduled deadline",
                        "countdown": _format_remaining(el.get("ends"), now) if el.get("ends") else None,
                    }
                )

            return {
                "account_status": user.get("status", "active"),
                "role": user["role"],
                "eligible": is_active_account,
                "elections": statuses,
            }

    def get_voter_self_info(self, user_id: str) -> Dict[str, Any]:
        """Return ONLY the authenticated user's own non-secret profile & eligibility."""
        with self._lock:
            self._auto_close_expired_unlocked()
            user = next((u for u in self._users if u["id"] == user_id), None)
            if not user:
                return {"found": False}

            voted_ids = sorted(self._user_votes.get(user_id, set()))
            active_elections = [e for e in self._elections if e.get("active")]
            pending_active = [
                {"id": e["id"], "title": e["title"]}
                for e in active_elections
                if e["id"] not in voted_ids
            ]

            return {
                "found": True,
                "name": user["name"],
                "role": user["role"],
                "status": user.get("status", "active"),
                "registered_at": _format_ms(user.get("createdAt")),
                "eligible_to_vote": user.get("status", "active") == "active",
                "elections_voted_count": len(voted_ids),
                "open_elections_remaining": pending_active,
            }

    def get_admin_statistics(self) -> Dict[str, Any]:
        """Return aggregated system metrics for administrators without exposing raw PII/passwords."""
        with self._lock:
            self._auto_close_expired_unlocked()
            total_elections = len(self._elections)
            active_elections = sum(1 for e in self._elections if e.get("active"))
            closed_elections = total_elections - active_elections
            total_candidates = sum(len(e.get("candidates", [])) for e in self._elections)
            total_ballots = sum(
                sum(int(v) for v in e.get("votes", {}).values())
                for e in self._elections
            )

            admin_users = sum(1 for u in self._users if u.get("role") == "admin")
            voter_users = sum(1 for u in self._users if u.get("role") == "voter")
            active_users = sum(1 for u in self._users if u.get("status", "active") == "active")

            action_counts: Dict[str, int] = {}
            for entry in self._audit_logs:
                act = entry.get("action", "unknown")
                action_counts[act] = action_counts.get(act, 0) + 1

            recent_audit_events = [
                {
                    "action": entry.get("action"),
                    "time": _format_ms(entry.get("time")),
                }
                for entry in self._audit_logs[:8]
            ]

            election_breakdown = [
                {
                    "id": e["id"],
                    "title": e["title"],
                    "active": bool(e.get("active")),
                    "candidates": len(e.get("candidates", [])),
                    "votes_cast": sum(int(v) for v in e.get("votes", {}).values()),
                    "closing_time": _format_ms(e.get("ends")) if e.get("ends") else None,
                }
                for e in self._elections
            ]

            return {
                "elections": {
                    "total": total_elections,
                    "active": active_elections,
                    "closed": closed_elections,
                    "total_candidates": total_candidates,
                    "total_ballots_cast": total_ballots,
                    "breakdown": election_breakdown,
                },
                "users": {
                    "total": len(self._users),
                    "admins": admin_users,
                    "voters": voter_users,
                    "active_accounts": active_users,
                },
                "audit_trail": {
                    "total_events": len(self._audit_logs),
                    "retention_limit": 1000,
                    "action_breakdown": action_counts,
                    "recent_events": recent_audit_events,
                },
            }


state_store = VotingStateStore()
