"""Pydantic schemas for request/response validation."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        clean = v.strip().lower()
        if not _EMAIL_RE.match(clean):
            raise ValueError("Please provide a valid email address.")
        return clean


class SignupRequest(BaseModel):
    id: Optional[str] = Field(default=None, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=8, max_length=256)
    role: Literal["voter", "admin"] = "voter"

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        clean = v.strip()
        if not clean:
            raise ValueError("Full name is required.")
        return clean

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        clean = v.strip().lower()
        if not _EMAIL_RE.match(clean):
            raise ValueError("Please provide a valid email address.")
        return clean


class PasswordUpdateRequest(BaseModel):
    current_password: Optional[str] = Field(default=None, max_length=256)
    new_password: str = Field(..., min_length=8, max_length=256)
    target_user_id: Optional[str] = Field(default=None, max_length=64)


class ProfileUpdateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    email: Optional[str] = Field(default=None, max_length=254)

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        clean = v.strip()
        if not clean:
            raise ValueError("Name cannot be empty.")
        return clean


class CandidatePayload(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    label: str = Field(..., min_length=1, max_length=200)


class ElectionPayload(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=200)
    active: bool = False
    ends: Optional[int] = None
    candidates: List[CandidatePayload] = Field(default_factory=list)
    votes: Dict[str, int] = Field(default_factory=dict)
    createdAt: Optional[int] = None

    @field_validator("votes")
    @classmethod
    def validate_votes(cls, v: Dict[str, int]) -> Dict[str, int]:
        sanitized: Dict[str, int] = {}
        for cid, count in v.items():
            sanitized[str(cid)] = max(0, int(count))
        return sanitized


class AdminUserSyncItem(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    email: str = Field(..., min_length=3, max_length=254)
    role: Literal["voter", "admin"] = "voter"
    status: str = Field(default="active", max_length=32)
    createdAt: Optional[int] = None
    passwordHash: Optional[str] = Field(default=None, max_length=512)


class AuditSummaryItem(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    time: int
    action: str = Field(..., min_length=1, max_length=64)
    user: Optional[str] = Field(default=None, max_length=254)
    meta: Dict[str, Any] = Field(default_factory=dict)


class AdminStateSyncRequest(BaseModel):
    elections: List[ElectionPayload] = Field(default_factory=list)
    users: Optional[List[AdminUserSyncItem]] = None
    audit_logs: Optional[List[AuditSummaryItem]] = None
    voted_election_ids: Optional[List[str]] = None


class VoterVoteSyncRequest(BaseModel):
    election_id: str = Field(..., min_length=1, max_length=64)
    candidate_id: str = Field(..., min_length=1, max_length=64)
    voted_election_ids: List[str] = Field(default_factory=list)


class VoterSessionSyncRequest(BaseModel):
    voted_election_ids: List[str] = Field(default_factory=list)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=1000)
    session_id: Optional[str] = Field(default="default", max_length=64)

    @field_validator("message")
    @classmethod
    def validate_message(cls, v: str) -> str:
        clean = v.strip()
        if not clean:
            raise ValueError("Message cannot be empty.")
        return clean

    @field_validator("session_id")
    @classmethod
    def validate_session_id(cls, v: Optional[str]) -> str:
        if not v:
            return "default"
        clean = v.strip()
        if not _SESSION_ID_RE.match(clean):
            return "default"
        return clean


class ToolExecutionFeedback(BaseModel):
    tool: str
    label: str
    status: Literal["success", "blocked", "error"] = "success"


class NavigationTarget(BaseModel):
    path: str
    label: str


class ChatResponse(BaseModel):
    answer: str
    session_id: str
    intent: str
    role: Literal["voter", "admin"]
    tools_used: List[ToolExecutionFeedback] = Field(default_factory=list)
    navigation: Optional[NavigationTarget] = None
    suggested_followups: List[str] = Field(default_factory=list)
    policy_blocked: bool = False
    timestamp: int


class ClearSessionRequest(BaseModel):
    session_id: Optional[str] = Field(default="default", max_length=64)
