"""Read-only LangChain tools adapted to MyVote's actual schema and RBAC rules.

Security properties:
- Every tool is strictly read-only. Zero tools exist to cast, modify, or delete
  votes, elections, candidates, or user accounts.
- Verified user identity (`user_id`, `user_role`) is injected through LangGraph
  RunnableConfig (`configurable`) and is NOT part of the LLM-callable schema,
  preventing prompt-injection spoofing of user IDs or roles.
- Administrative statistics (`get_election_statistics`) enforce `user_role == 'admin'`
  both in tool binding and inside the tool body.
"""

from __future__ import annotations

import json
from typing import Any, List, Optional

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool

from app.rag.retriever import knowledge_retriever
from app.services.state_store import state_store

TOOL_DISPLAY_LABELS = {
    "get_election_details": "Election Details",
    "get_candidate_information": "Candidate Profiles",
    "get_election_results": "Election Results",
    "get_voting_status": "Voting Status",
    "get_voter_information": "Account & Eligibility",
    "get_election_statistics": "Admin Statistics",
    "retrieve_voting_documentation": "MyVote Policy Guide",
}


def _cfg_identity(config: RunnableConfig) -> tuple[str, str]:
    configurable = (config or {}).get("configurable", {})
    user_id = str(configurable.get("user_id", ""))
    user_role = str(configurable.get("user_role", "voter"))
    return user_id, user_role


@tool
def get_election_details(election_query: Optional[str] = None) -> str:
    """Retrieve verified election details including title, active/closed status,
    scheduled closing time, countdown, candidate count, and candidate names.

    Args:
        election_query: Optional filter such as 'active', 'closed', 'all', or
            part of an election title or ID.
    """
    elections = state_store.get_elections_snapshot(election_query=election_query)
    if not elections:
        return json.dumps(
            {
                "found": False,
                "message": "No elections matched that query in the current MyVote state.",
                "elections": [],
            }
        )
    return json.dumps({"found": True, "count": len(elections), "elections": elections})


@tool
def get_candidate_information(
    election_query: Optional[str] = None,
    candidate_query: Optional[str] = None,
) -> str:
    """Retrieve verified candidate records and ballot positions for factual lookup
    or neutral, unbiased candidate comparison.

    Only returns stored fields (id, label, ballot_position, election metadata,
    and current vote count/share). Do not invent biographies or policies not stored.

    Args:
        election_query: Optional election title, ID, or 'active'/'closed'.
        candidate_query: Optional candidate name/affiliation substring or ID.
    """
    candidates = state_store.get_candidate_details(
        election_query=election_query, candidate_query=candidate_query
    )
    if not candidates:
        return json.dumps(
            {
                "found": False,
                "message": "No candidates matched that query in the stored elections.",
                "candidates": [],
            }
        )
    return json.dumps(
        {
            "found": True,
            "count": len(candidates),
            "note": "Only verified stored fields are returned; do not invent unstored bios or platforms.",
            "candidates": candidates,
        }
    )


@tool
def get_election_results(election_query: Optional[str] = None) -> str:
    """Retrieve live or final vote counts, percentage shares, total ballots cast,
    and current leading candidate(s) for one or more elections.

    Args:
        election_query: Optional election title, ID, or 'active'/'closed'.
    """
    results = state_store.get_election_results(election_query=election_query)
    if not results:
        return json.dumps(
            {
                "found": False,
                "message": "No elections matched that query for results.",
                "results": [],
            }
        )
    return json.dumps({"found": True, "count": len(results), "results": results})


@tool
def get_voting_status(
    config: RunnableConfig,
    election_query: Optional[str] = None,
) -> str:
    """Check whether the currently authenticated user has already voted, is
    eligible to vote, and whether ballots are currently open.

    Args:
        election_query: Optional election title, ID, or 'active'/'closed'.
    """
    user_id, _ = _cfg_identity(config)
    if not user_id:
        return json.dumps({"error": "Authenticated user context unavailable."})
    status_data = state_store.get_voting_status_for_user(
        user_id=user_id, election_query=election_query
    )
    return json.dumps(status_data)


@tool
def get_voter_information(config: RunnableConfig) -> str:
    """Retrieve the authenticated user's own non-sensitive profile summary
    (display name, role, account status, eligibility, and remaining open elections).
    Never exposes passwords, tokens, or other users' private records.
    """
    user_id, _ = _cfg_identity(config)
    if not user_id:
        return json.dumps({"error": "Authenticated user context unavailable."})
    info = state_store.get_voter_self_info(user_id=user_id)
    return json.dumps(info)


@tool
def get_election_statistics(config: RunnableConfig) -> str:
    """Retrieve aggregated administrative statistics across elections, total
    ballots cast, registered user role counts, and audit event summaries.
    STRICTLY restricted to authenticated administrators.
    """
    _, user_role = _cfg_identity(config)
    if user_role != "admin":
        return json.dumps(
            {
                "error": "ACCESS_DENIED",
                "message": "Administrator privileges are required to access election statistics and audit summaries.",
            }
        )
    stats = state_store.get_admin_statistics()
    return json.dumps(stats)


@tool
def retrieve_voting_documentation(config: RunnableConfig, query: str) -> str:
    """Search verified MyVote documentation for voting procedures, one-vote rules,
    eligibility guidelines, password/security rules, and role-appropriate guides.

    Args:
        query: Natural language question about MyVote rules or procedures.
    """
    _, user_role = _cfg_identity(config)
    docs = knowledge_retriever.retrieve(query=query, user_role=user_role, k=3)
    snippets = [
        {
            "topic": d.metadata.get("topic", "general"),
            "content": d.page_content,
        }
        for d in docs
    ]
    return json.dumps({"snippets": snippets})


ALL_TOOLS_BY_NAME: dict[str, BaseTool] = {
    "get_election_details": get_election_details,
    "get_candidate_information": get_candidate_information,
    "get_election_results": get_election_results,
    "get_voting_status": get_voting_status,
    "get_voter_information": get_voter_information,
    "get_election_statistics": get_election_statistics,
    "retrieve_voting_documentation": retrieve_voting_documentation,
}


def get_tools_for_role(user_role: str) -> List[BaseTool]:
    """Return strictly the tools authorized for the verified user role."""
    base_tools: List[BaseTool] = [
        get_election_details,
        get_candidate_information,
        get_election_results,
        get_voting_status,
        get_voter_information,
        retrieve_voting_documentation,
    ]
    if user_role == "admin":
        base_tools.append(get_election_statistics)
    return base_tools
