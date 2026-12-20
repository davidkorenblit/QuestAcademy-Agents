"""Shared LangGraph ReAct specialist builder with Tool & Skill Isolation."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from tools import get_langchain_tools

REPO_ROOT = Path(__file__).resolve().parents[3]
STAGE3_DIR = REPO_ROOT / "your_solution" / "stage3-agents"


def load_skill_prompt(agent_folder: str) -> str:
    """Load an agent's isolated specification/prompt from stage3-agents/<folder>/agent.md."""
    path = STAGE3_DIR / agent_folder / "agent.md"
    return path.read_text(encoding="utf-8")


def _extract_json(text: str) -> Any:
    """Extract a JSON object or array from an LLM response (handles fenced code blocks)."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Fallback: find outermost { ... } or [ ... ]
        for opener, closer in (("{", "}"), ("[", "]")):
            start = cleaned.find(opener)
            end = cleaned.rfind(closer)
            if start != -1 and end > start:
                return json.loads(cleaned[start : end + 1])
        raise


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and "text" in block:
                parts.append(str(block["text"]))
        return "\n".join(parts)
    return str(content)


def build_specialist_graph(
    system_prompt: str,
    tool_names: list[str],
    model_name: str | None = None,
    temperature: float = 0.1,
):
    """Build a compiled LangGraph StateGraph bound ONLY to this agent's isolated tools."""
    load_dotenv(REPO_ROOT / ".env")
    chosen_model = model_name or os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
    api_key = os.getenv("GEMINI_API_KEY")

    tools = get_langchain_tools(tool_names)
    llm = ChatGoogleGenerativeAI(
        model=chosen_model,
        google_api_key=api_key,
        temperature=temperature,
    ).bind_tools(tools)

    def agent_node(state: MessagesState) -> dict[str, Any]:
        messages = [SystemMessage(content=system_prompt), *state["messages"]]
        response = llm.invoke(messages)
        return {"messages": [response]}

    graph = StateGraph(MessagesState)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", ToolNode(tools))
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    return graph.compile()


def invoke_specialist(
    agent_folder: str,
    tool_names: list[str],
    payload: dict[str, Any],
    model_name: str | None = None,
    recursion_limit: int = 16,
) -> dict[str, Any]:
    """Run one specialist agent on a structured JSON payload and return parsed JSON + metadata."""
    system_prompt = load_skill_prompt(agent_folder)
    app = build_specialist_graph(
        system_prompt=system_prompt,
        tool_names=tool_names,
        model_name=model_name,
    )
    user_msg = (
        "להלן הקלט למשימה שלך בפורמט JSON. "
        "חובה להשתמש בכלים שברשותך לאימות כל עובדה ומספר, ולהחזיר אך ורק JSON תקין לפי פורמט הפלט המוגדר בהוראות שלך.\n\n"
        f"{json.dumps(payload, ensure_ascii=False, indent=2)}"
    )

    final_state = app.invoke(
        {"messages": [HumanMessage(content=user_msg)]},
        config={"recursion_limit": recursion_limit},
    )
    messages = final_state["messages"]

    tool_calls_used: list[str] = []
    for msg in messages:
        for tc in getattr(msg, "tool_calls", None) or []:
            tool_calls_used.append(tc["name"])

    final_text = _content_to_text(messages[-1].content)
    parsed = _extract_json(final_text)

    return {
        "output": parsed,
        "tool_calls": tool_calls_used,
        "raw_text": final_text,
    }
