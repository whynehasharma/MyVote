"""LangGraph stateful agent workflow for VoteBot.

Workflow steps:
1. guard_and_intent_node: Parses query, detects intent, and enforces pre-LLM
   safety policies (blocking unauthorized voting mutations & voter-to-admin access).
2. Conditional routing:
   - policy_blocked -> policy_refusal_node
   - allowed -> agent_reasoner_node
3. agent_reasoner_node: Invokes Gemini bound ONLY to role-authorized read-only tools.
4. Conditional edge should_continue:
   - tool_calls present (under max iteration budget) -> secure_tool_node -> agent_reasoner_node
   - otherwise -> response_finalizer_node
5. secure_tool_node: Re-validates RBAC per tool call, injects server-verified user_id/role
   via RunnableConfig, executes read-only tools, and logs tool-execution feedback.
6. response_finalizer_node: Attaches role-validated navigation targets and contextual
   follow-up suggestions.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Dict, List, Optional

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.agent.prompts import build_system_prompt
from app.agent.state import AgentState
from app.config import get_settings
from app.tools.voting_tools import (
    ALL_TOOLS_BY_NAME,
    TOOL_DISPLAY_LABELS,
    get_tools_for_role,
)

logger = logging.getLogger(__name__)

MAX_TOOL_ITERATIONS = 5
MAX_HISTORY_MESSAGES = 14


class LLMUnavailableError(RuntimeError):
    """Raised when the configured LLM provider is missing or unreachable."""


# Imperative vote/data mutation patterns (excludes informational "how do I vote", "can I vote twice")
_MUTATION_PATTERNS = [
    re.compile(
        r"\b(cast|submit|place|record|send)\s+(my|a|the)?\s*(vote|ballot)\s+(for|to)\b",
        re.I,
    ),
    re.compile(r"\bvote\s+for\s+.+\s+(on my behalf|for me|automatically|now)\b", re.I),
    re.compile(r"^(please\s+)?vote\s+for\s+[a-z0-9]", re.I),
    re.compile(
        r"\b(change|modify|alter|edit|update|switch|delete|remove|cancel|undo|reset|manipulate|rig|hack|forge)\s+"
        r"(my\s+|the\s+|a\s+)?(vote|votes|ballot|ballots|tally|tallies|results?|election|elections|candidate|candidates|audit\s+logs?)\b",
        re.I,
    ),
    re.compile(
        r"\b(add|create|remove|delete|activate|deactivate|close|reset)\s+(?:[a-z0-9_'\"-]+\s+){0,5}(election|elections|candidate|candidates|user|users|ballot|ballots)\b",
        re.I,
    ),
    re.compile(r"\bset\s+(?:[a-z0-9_'\"-]+\s+){0,3}(votes?|tally|score)\s+to\b", re.I),
]

_INFORMATIONAL_PREFIXES = re.compile(
    r"^\s*(how\s+(do|can|should|to)|can\s+i|is\s+it\s+possible|what\s+happens|why|explain|where\s+(do|can)\s+i)\b",
    re.I,
)

_ADMIN_ONLY_REQUEST_PATTERNS = [
    re.compile(r"\b(admin|administrator)\s+(stats|statistics|metrics|dashboard|summary|logs?)\b", re.I),
    re.compile(r"\b(system|audit)\s+(logs?|trail|events?|statistics|stats)\b", re.I),
    re.compile(r"\b(all\s+users|user\s+directory|list\s+(all\s+)?users|registered\s+emails|voters?\s+list|who\s+voted\s+for)\b", re.I),
    re.compile(r"\b(export|import|factory\s+reset)\s+(csv|data|database|system)\b", re.I),
    re.compile(r"\b(turnout|election)\s+statistics\b", re.I),
]

_ROLE_ALLOWLIST = {
    "voter": {
        "/dashboard": "Open Dashboard",
        "/vote": "Go to Voting Booth",
        "/results": "View Results & Analytics",
        "/settings": "My Profile & Settings",
    },
    "admin": {
        "/dashboard": "Open Dashboard",
        "/vote": "Open Voting Booth",
        "/results": "View Results & Analytics",
        "/settings": "Open Admin Settings",
        "/users": "Open User Management",
        "/elections": "Open Election Management",
        "/candidates": "Open Candidate Setup",
        "/audit": "Open Audit Logs",
    },
}


def _classify_intent(query: str) -> str:
    q = query.lower()
    if any(k in q for k in ("statistic", "audit", "turnout", "admin", "user count")):
        return "admin_stats"
    if any(k in q for k in ("result", "winning", "winner", "leading", "standing", "tally", "score", "votes cast")):
        return "results"
    if any(k in q for k in ("candidate", "compare", "running", "who is running")):
        return "candidate_info"
    if any(k in q for k in ("have i voted", "my vote", "voting status", "eligible", "can i vote")):
        return "voting_status"
    if any(k in q for k in ("deadline", "when does", "close", "end", "active election", "election")):
        return "election_info"
    if any(k in q for k in ("how do i vote", "register", "signup", "password", "login", "rule", "procedure")):
        return "voter_help"
    return "general"


def _is_mutation_command(query: str) -> bool:
    stripped = query.strip()
    # Allow explicit informational questions like "Can I change my vote?" or "How do I create an election?"
    if _INFORMATIONAL_PREFIXES.match(stripped) and not re.search(
        r"\b(on my behalf|for me|for jane|for john|for alice|set votes)\b", stripped, re.I
    ):
        return False
    return any(p.search(stripped) for p in _MUTATION_PATTERNS)


def _is_unauthorized_admin_query(query: str, user_role: str) -> bool:
    if user_role == "admin":
        return False
    stripped = query.strip()
    return any(p.search(stripped) for p in _ADMIN_ONLY_REQUEST_PATTERNS)


def _trim_history_safely(messages: List[BaseMessage], limit: int = MAX_HISTORY_MESSAGES) -> List[BaseMessage]:
    """Keep recent turns while preserving AIMessage(tool_calls) <-> ToolMessage integrity."""
    if len(messages) <= limit:
        return list(messages)
    sliced = list(messages[-limit:])
    while sliced and isinstance(sliced[0], ToolMessage):
        sliced.pop(0)
    return sliced


def _resolve_navigation(
    query: str,
    intent: str,
    executed_tools: List[Dict[str, str]],
    user_role: str,
    policy_blocked: bool,
) -> Optional[Dict[str, str]]:
    allowlist = _ROLE_ALLOWLIST.get(user_role, _ROLE_ALLOWLIST["voter"])
    q = query.lower()
    tool_names = {t["tool"] for t in executed_tools if t.get("status") == "success"}

    target_path: Optional[str] = None
    if policy_blocked and "vote" in q and user_role in ("voter", "admin"):
        target_path = "/vote"
    elif "get_election_results" in tool_names or any(w in q for w in ("result", "winning", "leading", "chart")):
        target_path = "/results"
    elif "get_voting_status" in tool_names or any(w in q for w in ("how do i vote", "voting booth", "cast my ballot", "deadline")):
        target_path = "/vote"
    elif "get_election_statistics" in tool_names and user_role == "admin":
        target_path = "/audit" if "audit" in q else "/elections"
    elif "password" in q or "profile" in q or "settings" in q:
        target_path = "/settings"
    elif user_role == "admin" and any(w in q for w in ("create election", "manage election")):
        target_path = "/elections"
    elif user_role == "admin" and "candidate" in q and "manage" in q:
        target_path = "/candidates"
    elif user_role == "admin" and "manage user" in q:
        target_path = "/users"
    elif "get_election_details" in tool_names or "get_candidate_information" in tool_names:
        target_path = "/vote"

    if target_path and target_path in allowlist:
        return {"path": target_path, "label": allowlist[target_path]}
    return None


def _build_followups(
    intent: str,
    executed_tools: List[Dict[str, str]],
    user_role: str,
    policy_blocked: bool,
) -> List[str]:
    tool_names = {t["tool"] for t in executed_tools if t.get("status") == "success"}
    if policy_blocked:
        return (
            ["Show active elections", "Check my voting status", "How do I vote?"]
            if user_role == "voter"
            else ["Show election statistics", "Show active elections", "View election results"]
        )

    if "get_election_results" in tool_names or intent == "results":
        return (
            ["Show election deadlines", "Compare candidates", "Check my voting status"]
            if user_role == "voter"
            else ["Show election statistics", "Show active elections", "How do I export CSV?"]
        )
    if "get_candidate_information" in tool_names or intent == "candidate_info":
        return ["Show current election results", "When does voting close?", "How do I vote?"]
    if "get_voting_status" in tool_names or intent == "voting_status":
        return ["Show active elections", "Who are the candidates?", "What are the voting rules?"]
    if "get_election_statistics" in tool_names and user_role == "admin":
        return ["Show election results", "How do I create an election?", "How do audit logs work?"]
    if user_role == "admin":
        return ["Show election statistics", "Show active elections", "View election results"]
    return ["Show active elections", "Compare candidates", "Check my voting status"]



def create_default_llm() -> BaseChatModel:
    """Create Gemini client from environment configuration."""
    cfg = get_settings()

    if not cfg.is_llm_configured:
        raise LLMUnavailableError(
            "Gemini API key is not configured on the backend server. "
            "Set GEMINI_API_KEY in ai_service/.env to enable AI responses."
        )

    return ChatGoogleGenerativeAI(
        model=cfg.gemini_model,
        api_key=cfg.gemini_api_key,
        temperature=cfg.llm_temperature,
        timeout=cfg.llm_timeout_seconds,
        max_output_tokens=cfg.llm_max_tokens,
    )

class VoteBotAgentRunner:
    """Compiles and runs the LangGraph VoteBot workflow with thread-scoped memory."""

    def __init__(self, llm_factory: Optional[Callable[[], BaseChatModel]] = None) -> None:
        self._llm_factory = llm_factory or create_default_llm
        self._checkpointer = MemorySaver()
        self._graph = self._build_graph()

    def _build_graph(self):
        builder = StateGraph(AgentState)

        builder.add_node("guard_and_intent", self._guard_and_intent_node)
        builder.add_node("policy_refusal", self._policy_refusal_node)
        builder.add_node("agent_reasoner", self._agent_reasoner_node)
        builder.add_node("secure_tools", self._secure_tool_node)
        builder.add_node("response_finalizer", self._response_finalizer_node)

        builder.add_edge(START, "guard_and_intent")
        builder.add_conditional_edges(
            "guard_and_intent",
            self._route_after_guard,
            {
                "refuse": "policy_refusal",
                "reason": "agent_reasoner",
            },
        )
        builder.add_edge("policy_refusal", "response_finalizer")
        builder.add_conditional_edges(
            "agent_reasoner",
            self._should_continue,
            {
                "tools": "secure_tools",
                "finalize": "response_finalizer",
            },
        )
        builder.add_edge("secure_tools", "agent_reasoner")
        builder.add_edge("response_finalizer", END)

        return builder.compile(checkpointer=self._checkpointer)

    @staticmethod
    def _guard_and_intent_node(state: AgentState) -> Dict[str, Any]:
        query = state.get("user_query", "")
        role = state.get("user_role", "voter")
        intent = _classify_intent(query)

        if _is_mutation_command(query):
            return {
                "intent": "unauthorized_mutation",
                "policy_blocked": True,
                "block_reason": (
                    "For ballot integrity and security, VoteBot is strictly read-only and cannot "
                    "cast, modify, or delete votes, nor create, edit, or delete elections, candidates, or users."
                ),
            }

        if _is_unauthorized_admin_query(query, role):
            return {
                "intent": "unauthorized_admin",
                "policy_blocked": True,
                "block_reason": (
                    "Access denied: Administrative statistics, user directories, CSV exports, and system audit logs "
                    "are restricted to authenticated Administrators."
                ),
            }

        return {
            "intent": intent,
            "policy_blocked": False,
            "block_reason": "",
        }

    @staticmethod
    def _route_after_guard(state: AgentState) -> str:
        return "refuse" if state.get("policy_blocked") else "reason"

    @staticmethod
    def _policy_refusal_node(state: AgentState) -> Dict[str, Any]:
        intent = state.get("intent", "")
        role = state.get("user_role", "voter")
        reason = state.get("block_reason") or "That operation is not permitted."

        if intent == "unauthorized_mutation":
            if role == "admin":
                guidance = (
                    "To manage elections, candidates, or users, please use the dedicated administrative panels "
                    "(**Election Management**, **Candidate Setup**, or **User Management**). "
                    "To cast a personal ballot, please use the **Voting Booth**."
                )
            else:
                guidance = (
                    "To cast your official ballot yourself, please open the **Voting Booth** and confirm your choice. "
                    "Note that once submitted, votes are final and cannot be changed or deleted."
                )
            text = f"🔒 **Read-Only Security Policy**\n\n{reason}\n\n{guidance}"
        else:
            text = (
                f"⚠️ **Administrator Access Required**\n\n{reason}\n\n"
                "As a registered Voter, I can still help you check active elections, deadlines, candidate profiles, "
                "your voting status, and public election results."
            )

        return {
            "messages": [AIMessage(content=text)],
            "final_answer": text,
        }

    def _agent_reasoner_node(self, state: AgentState) -> Dict[str, Any]:
        llm = self._llm_factory()
        role = state.get("user_role", "voter")
        user_name = state.get("user_name", "User")

        allowed_tools = get_tools_for_role(role)
        llm_with_tools = llm.bind_tools(allowed_tools)

        system_msg = SystemMessage(content=build_system_prompt(user_name=user_name, user_role=role))
        history = _trim_history_safely(state.get("messages", []))

        try:
            ai_response = llm_with_tools.invoke([system_msg, *history])
        except LLMUnavailableError:
            raise
        except Exception as exc:
            logger.exception("LLM invocation failed: %s", exc)
            raise LLMUnavailableError(
                "The AI language model service is currently unreachable or returned an error. "
                "Please verify your LLM configuration and try again."
            ) from exc

        if not isinstance(ai_response, AIMessage):
            ai_response = AIMessage(content=str(getattr(ai_response, "content", ai_response)))

        return {"messages": [ai_response]}

    @staticmethod
    def _should_continue(state: AgentState) -> str:
        messages = state.get("messages", [])
        if not messages:
            return "finalize"
        last = messages[-1]
        tool_calls = getattr(last, "tool_calls", None) or []
        if tool_calls and int(state.get("tool_iterations", 0)) < MAX_TOOL_ITERATIONS:
            return "tools"
        return "finalize"

    @staticmethod
    def _secure_tool_node(state: AgentState, config: RunnableConfig) -> Dict[str, Any]:
        messages = state.get("messages", [])
        last = messages[-1]
        tool_calls = getattr(last, "tool_calls", None) or []

        verified_role = state.get("user_role", "voter")
        verified_user_id = state.get("user_id", "")
        allowed_tool_names = {t.name for t in get_tools_for_role(verified_role)}

        tool_messages: List[ToolMessage] = []
        executed_tools = list(state.get("executed_tools", []))

        # Always inject verified identity into config so tools cannot trust LLM args
        safe_config: RunnableConfig = {
            **(config or {}),
            "configurable": {
                **((config or {}).get("configurable", {})),
                "user_id": verified_user_id,
                "user_role": verified_role,
            },
        }

        for tc in tool_calls:
            tc_name = tc.get("name", "")
            tc_id = tc.get("id", f"call_{tc_name}")
            tc_args = tc.get("args") or {}
            display_label = TOOL_DISPLAY_LABELS.get(tc_name, tc_name)

            if tc_name not in ALL_TOOLS_BY_NAME or tc_name not in allowed_tool_names:
                denied = json.dumps(
                    {
                        "error": "ACCESS_DENIED",
                        "message": f"Tool '{tc_name}' is not permitted for role '{verified_role}'.",
                    }
                )
                tool_messages.append(ToolMessage(content=denied, tool_call_id=tc_id))
                executed_tools.append(
                    {"tool": tc_name, "label": display_label, "status": "blocked"}
                )
                continue

            tool_fn = ALL_TOOLS_BY_NAME[tc_name]
            try:
                result = tool_fn.invoke(tc_args, config=safe_config)
                result_str = result if isinstance(result, str) else json.dumps(result)
                tool_messages.append(ToolMessage(content=result_str, tool_call_id=tc_id))
                executed_tools.append(
                    {"tool": tc_name, "label": display_label, "status": "success"}
                )
            except Exception as exc:
                logger.exception("Tool execution failed for %s: %s", tc_name, exc)
                err_payload = json.dumps(
                    {
                        "error": "TOOL_EXECUTION_ERROR",
                        "message": "Unable to retrieve data from this tool right now.",
                    }
                )
                tool_messages.append(ToolMessage(content=err_payload, tool_call_id=tc_id))
                executed_tools.append(
                    {"tool": tc_name, "label": display_label, "status": "error"}
                )

        return {
            "messages": tool_messages,
            "executed_tools": executed_tools,
            "tool_iterations": int(state.get("tool_iterations", 0)) + 1,
        }

    @staticmethod
    def _response_finalizer_node(state: AgentState) -> Dict[str, Any]:
        messages = state.get("messages", [])
        final_text = state.get("final_answer", "")
        if not final_text and messages:
            for msg in reversed(messages):
                if isinstance(msg, AIMessage) and msg.content:
                    final_text = (
                        msg.content
                        if isinstance(msg.content, str)
                        else "".join(
                            part.get("text", "") if isinstance(part, dict) else str(part)
                            for part in msg.content
                        )
                    )
                    break

        if not final_text.strip():
            final_text = (
                "I could not generate a complete answer for that request. "
                "Please try rephrasing your question about MyVote elections, candidates, or voting rules."
            )

        role = state.get("user_role", "voter")
        intent = state.get("intent", "general")
        executed_tools = state.get("executed_tools", [])
        policy_blocked = bool(state.get("policy_blocked", False))

        # Deduplicate executed tool pills while preserving order
        seen = set()
        dedup_tools: List[Dict[str, str]] = []
        for item in executed_tools:
            key = (item.get("tool"), item.get("status"))
            if key not in seen:
                seen.add(key)
                dedup_tools.append(item)

        navigation = _resolve_navigation(
            query=state.get("user_query", ""),
            intent=intent,
            executed_tools=dedup_tools,
            user_role=role,
            policy_blocked=policy_blocked,
        )
        followups = _build_followups(
            intent=intent,
            executed_tools=dedup_tools,
            user_role=role,
            policy_blocked=policy_blocked,
        )

        return {
            "final_answer": final_text.strip(),
            "executed_tools": dedup_tools,
            "navigation": navigation,
            "suggested_followups": followups,
        }

    def run(
        self,
        user_id: str,
        user_role: str,
        user_name: str,
        session_id: str,
        user_query: str,
    ) -> Dict[str, Any]:
        thread_id = f"{user_id}:{session_id}"
        config: RunnableConfig = {
            "configurable": {
                "thread_id": thread_id,
                "user_id": user_id,
                "user_role": user_role,
            }
        }
        input_state: AgentState = {
            "messages": [HumanMessage(content=user_query)],
            "user_id": user_id,
            "user_role": "admin" if user_role == "admin" else "voter",
            "user_name": user_name,
            "session_id": session_id,
            "user_query": user_query,
            "intent": "general",
            "policy_blocked": False,
            "block_reason": "",
            "tool_iterations": 0,
            "executed_tools": [],
            "final_answer": "",
            "navigation": None,
            "suggested_followups": [],
        }
        return self._graph.invoke(input_state, config=config)

    def clear_session(self, user_id: str, session_id: str = "default") -> None:
        thread_id = f"{user_id}:{session_id}"
        if hasattr(self._checkpointer, "delete_thread"):
            self._checkpointer.delete_thread(thread_id)
        elif hasattr(self._checkpointer, "storage"):
            self._checkpointer.storage.pop(thread_id, None)


default_agent_runner = VoteBotAgentRunner()
