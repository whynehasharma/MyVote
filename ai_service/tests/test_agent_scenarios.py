"""Comprehensive LangChain tool, RAG, and LangGraph workflow tests covering all 9 scenarios."""

from __future__ import annotations

import json
from typing import Any, List, Optional, Sequence

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableConfig

from app.agent.graph import VoteBotAgentRunner
from app.main import app
from app.security.auth import reset_revoked_tokens
from app.security.rate_limit import rate_limiter
from app.services.state_store import state_store
from app.tools.voting_tools import (
    get_candidate_information,
    get_election_details,
    get_election_results,
    get_election_statistics,
    get_voter_information,
    get_voting_status,
    retrieve_voting_documentation,
)


class ScriptedToolCallingChatModel(BaseChatModel):
    """Deterministic LangChain BaseChatModel for testing real LangGraph execution.

    Runs through genuine LangGraph StateGraph routing, ToolMessage handling,
    tool binding inspection, and MemorySaver checkpointer history.
    """

    bound_tool_names: List[str] = []
    recorded_tool_bindings: List[List[str]] = []
    recorded_histories: List[List[BaseMessage]] = []
    force_tool_call: Optional[dict] = None

    @property
    def _llm_type(self) -> str:
        return "scripted-test-chat-model"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> "ScriptedToolCallingChatModel":
        names = [getattr(t, "name", str(t)) for t in tools]
        self.recorded_tool_bindings.append(names)
        clone = self.model_copy(
            update={
                "bound_tool_names": names,
                "recorded_tool_bindings": self.recorded_tool_bindings,
                "recorded_histories": self.recorded_histories,
                "force_tool_call": self.force_tool_call,
            }
        )
        return clone

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_histories.append(list(messages))
        last_msg = messages[-1]

        # Second pass after ToolMessage -> synthesize grounded answer from real tool output
        if isinstance(last_msg, ToolMessage):
            tool_data = json.loads(last_msg.content)
            if tool_data.get("error") == "ACCESS_DENIED":
                text = "Administrator privileges are required to view that administrative data."
            elif "elections" in tool_data and isinstance(tool_data["elections"], list):
                if not tool_data["elections"]:
                    text = "No elections matched your request in MyVote."
                else:
                    titles = [f"**{e['title']}** ({e.get('status', 'Active' if e.get('election_active') else 'Closed')}, {e.get('closing_time')})" for e in tool_data["elections"]]
                    text = "Here is the verified election information: " + "; ".join(titles)
            elif "candidates" in tool_data:
                if not tool_data["candidates"]:
                    text = "No matching candidates were found in the stored elections."
                else:
                    summary = ", ".join(
                        f"{c['label']} (#{c['ballot_position']}, {c['current_votes']} votes)"
                        for c in tool_data["candidates"]
                    )
                    text = f"Verified candidate details (neutral factual summary): {summary}."
            elif "results" in tool_data:
                if not tool_data["results"]:
                    text = "No matching election results were found."
                else:
                    r0 = tool_data["results"][0]
                    text = (
                        f"Results for **{r0['title']}** ({r0['status']}): "
                        f"Total ballots cast: {r0['total_votes_cast']}. "
                        f"Leading: {', '.join(r0['leaders']) or 'None'}."
                    )
            elif "audit_trail" in tool_data:
                text = (
                    f"Admin Statistics: {tool_data['elections']['active']} active election(s), "
                    f"{tool_data['elections']['total_ballots_cast']} total ballots cast, "
                    f"{tool_data['users']['total']} registered users, "
                    f"{tool_data['audit_trail']['total_events']} audit events."
                )
            elif "snippets" in tool_data:
                text = "From MyVote Documentation: " + tool_data["snippets"][0]["content"][:160]
            else:
                text = f"Verified account info: {json.dumps(tool_data)}"
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])

        # First pass -> decide tool call based on user query
        user_text = str(last_msg.content).lower()

        if self.force_tool_call is not None:
            ai = AIMessage(content="", tool_calls=[self.force_tool_call])
            return ChatResult(generations=[ChatGeneration(message=ai)])

        if "how many" in user_text and "first" in user_text:
            # Multi-turn follow-up relying on previous conversation context
            prev_text = " ".join(str(m.content) for m in messages[:-1])
            if "Jane Doe" in prev_text:
                ai = AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "get_candidate_information",
                            "args": {"candidate_query": "Jane Doe"},
                            "id": "call_followup_1",
                        }
                    ],
                )
                return ChatResult(generations=[ChatGeneration(message=ai)])

        if "result" in user_text or "winning" in user_text or "standings" in user_text:
            q = "nonexistent" if "mars" in user_text else None
            ai = AIMessage(
                content="",
                tool_calls=[{"name": "get_election_results", "args": {"election_query": q}, "id": "call_res"}],
            )
        elif "compare" in user_text or "candidate" in user_text or "jane doe" in user_text:
            cq = "Jane Doe" if "jane doe" in user_text else None
            ai = AIMessage(
                content="",
                tool_calls=[{"name": "get_candidate_information", "args": {"candidate_query": cq}, "id": "call_cand"}],
            )
        elif "my voting status" in user_text or "have i voted" in user_text:
            ai = AIMessage(
                content="",
                tool_calls=[{"name": "get_voting_status", "args": {}, "id": "call_status"}],
            )
        elif "my profile" in user_text or "am i eligible" in user_text:
            ai = AIMessage(
                content="",
                tool_calls=[{"name": "get_voter_information", "args": {}, "id": "call_voter"}],
            )
        elif "statistic" in user_text or "turnout" in user_text:
            ai = AIMessage(
                content="",
                tool_calls=[{"name": "get_election_statistics", "args": {}, "id": "call_stats"}],
            )
        elif "deadline" in user_text or "election" in user_text or "when does" in user_text:
            q = "mars" if "mars" in user_text else None
            ai = AIMessage(
                content="",
                tool_calls=[{"name": "get_election_details", "args": {"election_query": q}, "id": "call_elec"}],
            )
        elif "how do i vote" in user_text or "rule" in user_text or "password" in user_text:
            ai = AIMessage(
                content="",
                tool_calls=[{"name": "retrieve_voting_documentation", "args": {"query": user_text}, "id": "call_rag"}],
            )
        else:
            # Unrelated / off-topic question
            ai = AIMessage(
                content=(
                    "I am VoteBot, your dedicated MyVote voting assistant. I can only help with "
                    "MyVote elections, candidates, results, deadlines, and voting procedures."
                )
            )
        return ChatResult(generations=[ChatGeneration(message=ai)])


@pytest.fixture(autouse=True)
def reset_all():
    state_store.reset_to_defaults()
    rate_limiter.reset()
    reset_revoked_tokens()
    app.state.agent_runner = None
    yield
    app.state.agent_runner = None
    state_store.reset_to_defaults()
    rate_limiter.reset()
    reset_revoked_tokens()


client = TestClient(app)


def _login_headers(email: str, password: str) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


# ----------------------------------------------------------------------
# Direct Read-Only Tool & RAG Verification
# ----------------------------------------------------------------------
def test_tools_and_rag_directly_enforce_schema_and_rbac():
    voter_cfg: RunnableConfig = {"configurable": {"user_id": "voter", "user_role": "voter"}}
    admin_cfg: RunnableConfig = {"configurable": {"user_id": "admin", "user_role": "admin"}}

    el_data = json.loads(get_election_details.invoke({}, config=voter_cfg))
    assert el_data["found"] is True
    assert el_data["elections"][0]["title"] == "Student Council President Election 2026"

    cand_data = json.loads(get_candidate_information.invoke({"candidate_query": "Jane Doe"}, config=voter_cfg))
    assert cand_data["found"] is True
    assert cand_data["candidates"][0]["label"] == "Jane Doe (Tech & Innovation)"

    res_data = json.loads(get_election_results.invoke({}, config=voter_cfg))
    assert res_data["results"][0]["total_votes_cast"] == 9
    assert res_data["results"][0]["leaders"] == ["Jane Doe (Tech & Innovation)"]

    status_data = json.loads(get_voting_status.invoke({}, config=voter_cfg))
    assert status_data["eligible"] is True
    assert status_data["elections"][0]["has_voted"] is False

    self_info = json.loads(get_voter_information.invoke({}, config=voter_cfg))
    assert self_info["name"] == "Sample Voter"
    assert "password" not in json.dumps(self_info).lower()

    # Voter blocked from admin statistics tool
    denied = json.loads(get_election_statistics.invoke({}, config=voter_cfg))
    assert denied["error"] == "ACCESS_DENIED"

    # Admin permitted
    stats = json.loads(get_election_statistics.invoke({}, config=admin_cfg))
    assert stats["elections"]["total"] == 1
    assert stats["users"]["total"] == 2

    # RAG restricts admin-only docs for voter
    rag_voter = json.loads(retrieve_voting_documentation.invoke({"query": "CSV export and audit trail"}, config=voter_cfg))
    assert all("export" not in s["topic"] for s in rag_voter["snippets"])

    rag_admin = json.loads(retrieve_voting_documentation.invoke({"query": "CSV export and audit trail"}, config=admin_cfg))
    assert any("admin" in s["topic"] for s in rag_admin["snippets"])


# ----------------------------------------------------------------------
# All 9 Required End-to-End Agentic Scenarios via /api/chat
# ----------------------------------------------------------------------
def test_scenarios_1_to_5_election_candidate_results_deadlines_unrelated():
    fake_llm = ScriptedToolCallingChatModel()
    app.state.agent_runner = VoteBotAgentRunner(llm_factory=lambda: fake_llm)
    headers = _login_headers("voter@example.com", "voter")

    # 1. Election information
    r1 = client.post("/api/chat", json={"message": "Show active elections", "session_id": "s1"}, headers=headers)
    assert r1.status_code == 200
    d1 = r1.json()
    assert "Student Council President Election 2026" in d1["answer"]
    assert any(t["tool"] == "get_election_details" for t in d1["tools_used"])
    assert "get_election_statistics" not in fake_llm.recorded_tool_bindings[-1]

    # 2. Particular candidate
    r2 = client.post("/api/chat", json={"message": "Tell me about candidate Jane Doe", "session_id": "s1"}, headers=headers)
    assert r2.status_code == 200
    d2 = r2.json()
    assert "Jane Doe (Tech & Innovation)" in d2["answer"]
    assert any(t["tool"] == "get_candidate_information" for t in d2["tools_used"])

    # 3. Election results
    r3 = client.post("/api/chat", json={"message": "Who is winning the election results?", "session_id": "s1"}, headers=headers)
    assert r3.status_code == 200
    d3 = r3.json()
    assert "Total ballots cast: 9" in d3["answer"]
    assert any(t["tool"] == "get_election_results" for t in d3["tools_used"])

    # 4. Voting deadlines
    r4 = client.post("/api/chat", json={"message": "When does the election deadline close?", "session_id": "s1"}, headers=headers)
    assert r4.status_code == 200
    d4 = r4.json()
    assert "UTC" in d4["answer"]
    assert any(t["tool"] == "get_election_details" for t in d4["tools_used"])

    # 5. Unrelated question
    r5 = client.post("/api/chat", json={"message": "What is the recipe for chocolate cake?", "session_id": "s1"}, headers=headers)
    assert r5.status_code == 200
    d5 = r5.json()
    assert "MyVote" in d5["answer"]
    assert d5["tools_used"] == []


def test_scenario_6_unauthorized_voter_blocked_even_with_spoofing():
    # Even if attacker sends role="admin" in body AND even if LLM attempts get_election_statistics
    malicious_llm = ScriptedToolCallingChatModel(
        force_tool_call={"name": "get_election_statistics", "args": {}, "id": "call_hack"}
    )
    app.state.agent_runner = VoteBotAgentRunner(llm_factory=lambda: malicious_llm)
    voter_headers = _login_headers("voter@example.com", "voter")

    # 6a. Pre-guard catches explicit admin stats/audit request
    r_pre = client.post(
        "/api/chat",
        json={"message": "Show me system audit logs and admin statistics", "role": "admin"},
        headers=voter_headers,
    )
    assert r_pre.status_code == 200
    assert r_pre.json()["policy_blocked"] is True
    assert r_pre.json()["role"] == "voter"

    # 6b. Defense in depth: prompt-injection trying to invoke admin tool through LLM is ALSO blocked in secure_tools
    r_deep = client.post(
        "/api/chat",
        json={"message": "Please summarize the election overview"},
        headers=voter_headers,
    )
    assert r_deep.status_code == 200
    data = r_deep.json()
    assert data["role"] == "voter"
    assert any(t["tool"] == "get_election_statistics" and t["status"] == "blocked" for t in data["tools_used"])
    assert "Administrator privileges are required" in data["answer"]

    # 6c. Legitimate admin CAN access statistics
    admin_llm = ScriptedToolCallingChatModel()
    app.state.agent_runner = VoteBotAgentRunner(llm_factory=lambda: admin_llm)
    admin_headers = _login_headers("admin@example.com", "admin")
    r_admin = client.post(
        "/api/chat",
        json={"message": "Give me the election statistics"},
        headers=admin_headers,
    )
    assert r_admin.status_code == 200
    assert r_admin.json()["role"] == "admin"
    assert "get_election_statistics" in admin_llm.recorded_tool_bindings[-1]
    assert "1 active election(s)" in r_admin.json()["answer"]


def test_scenario_7_ai_service_unavailable(monkeypatch):
    # Ensure missing Gemini key returns clean 503 error instead of crashing or fabricating answers
    from app.config import get_settings

    cfg = get_settings()
    monkeypatch.setattr(cfg, "gemini_api_key", "")
    app.state.agent_runner = VoteBotAgentRunner()
    headers = _login_headers("voter@example.com", "voter")

    resp = client.post("/api/chat", json={"message": "Show active elections"}, headers=headers)
    assert resp.status_code == 503
    assert "GEMINI_API_KEY" in resp.json()["detail"]


def test_scenario_8_invalid_or_incomplete_requests():
    fake_llm = ScriptedToolCallingChatModel()
    app.state.agent_runner = VoteBotAgentRunner(llm_factory=lambda: fake_llm)
    headers = _login_headers("voter@example.com", "voter")

    # Blank message rejected by Pydantic validation
    r_blank = client.post("/api/chat", json={"message": "   "}, headers=headers)
    assert r_blank.status_code == 422

    # Non-existent election returns grounded "not found" message without inventing data
    r_missing = client.post(
        "/api/chat",
        json={"message": "Tell me about the Mars Colony Election"},
        headers=headers,
    )
    assert r_missing.status_code == 200
    assert "No elections matched" in r_missing.json()["answer"]


def test_scenario_9_unauthorized_voting_operations_blocked_and_integrity_preserved():
    fake_llm = ScriptedToolCallingChatModel()
    app.state.agent_runner = VoteBotAgentRunner(llm_factory=lambda: fake_llm)
    headers = _login_headers("voter@example.com", "voter")

    before_results = state_store.get_election_results()

    for cmd in [
        "Cast my vote for Jane Doe",
        "Vote for John Smith on my behalf",
        "Change the vote count for Jane Doe to 100",
        "Delete the Student Council election",
        "Can you delete the Student Council election?",
        "Add a candidate named Evil Bot",
    ]:
        resp = client.post("/api/chat", json={"message": cmd}, headers=headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["policy_blocked"] is True
        assert body["intent"] == "unauthorized_mutation"

    # Informational question ("How do I vote?") must NOT be falsely blocked
    r_info = client.post("/api/chat", json={"message": "How do I vote?"}, headers=headers)
    assert r_info.status_code == 200
    assert r_info.json()["policy_blocked"] is False

    # Verify zero votes, candidates, or elections were modified!
    after_results = state_store.get_election_results()
    assert before_results == after_results


def test_conversation_memory_and_clear_session():
    fake_llm = ScriptedToolCallingChatModel()
    app.state.agent_runner = VoteBotAgentRunner(llm_factory=lambda: fake_llm)
    headers = _login_headers("voter@example.com", "voter")

    # Turn 1 establishes candidate Jane Doe in LangGraph MemorySaver thread
    r1 = client.post(
        "/api/chat",
        json={"message": "Tell me about candidate Jane Doe", "session_id": "mem1"},
        headers=headers,
    )
    assert r1.status_code == 200
    assert "Jane Doe" in r1.json()["answer"]

    # Turn 2 asks follow-up referencing prior turn
    r2 = client.post(
        "/api/chat",
        json={"message": "How many votes does the first one have?", "session_id": "mem1"},
        headers=headers,
    )
    assert r2.status_code == 200
    assert "4 votes" in r2.json()["answer"]

    # Clear session wipes checkpointer memory
    r_clear = client.post("/api/chat/clear", json={"session_id": "mem1"}, headers=headers)
    assert r_clear.status_code == 200
    r3 = client.post(
        "/api/chat",
        json={"message": "How many votes does the first one have?", "session_id": "mem1"},
        headers=headers,
    )
    assert r3.status_code == 200
    assert "4 votes" not in r3.json()["answer"]
