"""FastAPI application entry point for VoteBot AI Service."""

from __future__ import annotations

import logging
import time
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware

from app.agent.graph import LLMUnavailableError, default_agent_runner
from app.config import get_settings
from app.models.schemas import (
    AdminStateSyncRequest,
    ChatRequest,
    ChatResponse,
    ClearSessionRequest,
    LoginRequest,
    PasswordUpdateRequest,
    ProfileUpdateRequest,
    SignupRequest,
    VoterSessionSyncRequest,
    VoterVoteSyncRequest,
)
from app.security.auth import (
    AuthenticatedUser,
    create_session_token,
    get_current_user,
    require_admin,
    revoke_token_jti,
)
from app.security.rate_limit import enforce_rate_limit
from app.services.state_store import state_store

logger = logging.getLogger(__name__)
settings = get_settings()

app = FastAPI(
    title="MyVote VoteBot Agentic AI Service",
    version="1.0.0",
    description="Read-only LangChain & LangGraph conversational assistant API for MyVote.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


# ----------------------------------------------------------------------
# Health & Service Availability
# ----------------------------------------------------------------------
@app.get("/api/health")
def health_check() -> dict:
    cfg = get_settings()
    return {
        "status": "ok",
        "service": "votebot-ai-service",
        "llm_configured": cfg.is_llm_configured,
        "model": cfg.gemini_model,
        "timestamp": int(time.time() * 1000),
    }


# ----------------------------------------------------------------------
# Authentication & Session Endpoints (PBKDF2 + HMAC Bearer Tokens)
# ----------------------------------------------------------------------
@app.post("/api/auth/login")
def auth_login(payload: LoginRequest, request: Request) -> dict:
    enforce_rate_limit(request, scope="auth_login")
    user = state_store.authenticate_user(email=payload.email, password=payload.password)
    token = create_session_token(
        user_id=user["id"], email=user["email"], role=user["role"]
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": user,
    }


@app.post("/api/auth/signup", status_code=status.HTTP_201_CREATED)
def auth_signup(payload: SignupRequest, request: Request) -> dict:
    enforce_rate_limit(request, scope="auth_signup")
    user = state_store.register_user(
        name=payload.name,
        email=payload.email,
        password=payload.password,
        role=payload.role,
        user_id=payload.id,
    )
    token = create_session_token(
        user_id=user["id"], email=user["email"], role=user["role"]
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": user,
    }


@app.post("/api/auth/logout")
def auth_logout(current_user: AuthenticatedUser = Depends(get_current_user)) -> dict:
    revoke_token_jti(current_user.jti)
    return {"status": "logged_out"}


@app.get("/api/auth/me")
def auth_me(current_user: AuthenticatedUser = Depends(get_current_user)) -> dict:
    return {
        "id": current_user.id,
        "name": current_user.name,
        "email": current_user.email,
        "role": current_user.role,
        "status": current_user.status,
    }


@app.post("/api/auth/change-password")
def auth_change_password(
    payload: PasswordUpdateRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict:
    enforce_rate_limit(request, scope="auth_pw", subject=current_user.id)
    target_id = payload.target_user_id or current_user.id
    state_store.update_user_password(
        target_user_id=target_id,
        new_password=payload.new_password,
        current_password=payload.current_password,
        actor_role=current_user.role,
        actor_id=current_user.id,
        actor_email=current_user.email,
    )
    return {"status": "password_updated"}


@app.put("/api/auth/profile")
def auth_update_profile(
    payload: ProfileUpdateRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict:
    updated = state_store.update_user_profile(
        user_id=current_user.id,
        name=payload.name,
        email=payload.email,
        actor_role=current_user.role,
    )
    return {"user": updated}


# ----------------------------------------------------------------------
# Validated Minimal State Synchronization
# ----------------------------------------------------------------------
@app.post("/api/state/sync")
def sync_admin_state(
    payload: AdminStateSyncRequest,
    request: Request,
    admin_user: AuthenticatedUser = Depends(require_admin),
) -> dict:
    """Admin-only sanitized state synchronization from frontend localStorage."""
    enforce_rate_limit(request, scope="state_sync", subject=admin_user.id)
    counts = state_store.sync_admin_state(payload=payload, actor_user_id=admin_user.id)
    return {"status": "synced", "counts": counts}


@app.post("/api/state/voter-sync")
def sync_voter_session(
    payload: VoterSessionSyncRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict:
    """Allow an authenticated user to sync only their own voted election IDs."""
    enforce_rate_limit(request, scope="voter_sync", subject=current_user.id)
    voted = state_store.sync_voter_session_votes(
        user_id=current_user.id, voted_election_ids=payload.voted_election_ids
    )
    return {"status": "synced", "voted_election_ids": voted}


@app.post("/api/state/vote-recorded")
def sync_cast_vote(
    payload: VoterVoteSyncRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict:
    """Mirror a voter's ballot cast in React UI using strict one-vote backend rules."""
    enforce_rate_limit(request, scope="vote_sync", subject=current_user.id)
    result = state_store.record_voter_ballot(
        user_id=current_user.id,
        user_email=current_user.email,
        election_id=payload.election_id,
        candidate_id=payload.candidate_id,
        voted_election_ids=payload.voted_election_ids,
    )
    return {"status": "recorded", **result}


@app.post("/api/admin/reset")
def admin_reset_state(
    admin_user: AuthenticatedUser = Depends(require_admin),
) -> dict:
    state_store.reset_to_defaults()
    return {"status": "reset_to_defaults", "actor": admin_user.id}


# ----------------------------------------------------------------------
# Read-Only Election, Results, Voting Status & Admin Stats Endpoints
# ----------------------------------------------------------------------
@app.get("/api/elections")
def list_elections(
    active_only: bool = Query(default=False),
    q: Optional[str] = Query(default=None, max_length=120),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict:
    elections = state_store.get_elections_snapshot(
        active_only=active_only, election_query=q
    )
    return {"elections": elections, "viewer_role": current_user.role}


@app.get("/api/results")
def list_results(
    q: Optional[str] = Query(default=None, max_length=120),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict:
    results = state_store.get_election_results(election_query=q)
    return {"results": results, "viewer_role": current_user.role}


@app.get("/api/voting-status")
def get_my_voting_status(
    q: Optional[str] = Query(default=None, max_length=120),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict:
    return state_store.get_voting_status_for_user(
        user_id=current_user.id, election_query=q
    )


@app.get("/api/admin/stats")
def get_admin_stats(
    admin_user: AuthenticatedUser = Depends(require_admin),
) -> dict:
    return {
        "requested_by": admin_user.id,
        "statistics": state_store.get_admin_statistics(),
    }


# ----------------------------------------------------------------------
# VoteBot LangGraph Conversational AI Endpoints
# ----------------------------------------------------------------------
@app.post("/api/chat", response_model=ChatResponse)
def chat_with_votebot(
    payload: ChatRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> ChatResponse:
    """Execute the stateful LangGraph VoteBot agent for an authenticated user."""
    enforce_rate_limit(request, scope="chat", subject=current_user.id)

    runner = getattr(app.state, "agent_runner", None) or default_agent_runner
    try:
        result = runner.run(
            user_id=current_user.id,
            user_role=current_user.role,
            user_name=current_user.name,
            session_id=payload.session_id or "default",
            user_query=payload.message,
        )
    except LLMUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("Unexpected error in VoteBot chat handler: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="VoteBot encountered an internal error while processing your request.",
        ) from exc

    return ChatResponse(
        answer=result["final_answer"],
        session_id=payload.session_id or "default",
        intent=result.get("intent", "general"),
        role="admin" if current_user.role == "admin" else "voter",
        tools_used=result.get("executed_tools", []),
        navigation=result.get("navigation"),
        suggested_followups=result.get("suggested_followups", []),
        policy_blocked=bool(result.get("policy_blocked", False)),
        timestamp=int(time.time() * 1000),
    )


@app.post("/api/chat/clear")
def clear_votebot_session(
    payload: ClearSessionRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict:
    """Clear LangGraph MemorySaver thread state for the authenticated user's session."""
    runner = getattr(app.state, "agent_runner", None) or default_agent_runner
    runner.clear_session(
        user_id=current_user.id, session_id=payload.session_id or "default"
    )
    return {"status": "cleared", "session_id": payload.session_id or "default"}
