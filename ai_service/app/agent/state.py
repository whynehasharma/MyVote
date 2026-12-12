"""LangGraph state definition for VoteBot."""

from __future__ import annotations

from typing import Annotated, Dict, List, Literal, Optional
from typing_extensions import TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


class AgentState(TypedDict):
    messages: Annotated[List[BaseMessage], add_messages]
    user_id: str
    user_role: Literal["voter", "admin"]
    user_name: str
    session_id: str
    user_query: str
    intent: str
    policy_blocked: bool
    block_reason: str
    tool_iterations: int
    executed_tools: List[Dict[str, str]]
    final_answer: str
    navigation: Optional[Dict[str, str]]
    suggested_followups: List[str]
