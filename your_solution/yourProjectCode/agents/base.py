"""Shared LangGraph ReAct specialist builder with Tool & Skill Isolation."""

from __future__ import annotations

import json
import os
import re
import time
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

# Sticky circuit breaker: once primary model hits 503/429, stay on fallback for the run.
_STICKY_MODEL_OVERRIDE: str | None = None


class TokenBudgetExceeded(RuntimeError):
    """Raised when cumulative LLM tokens for a run exceed the configured budget."""


class TokenBudgetTracker:
    """Tracks exact input/output/total tokens across LLM calls and enforces a hard cap."""

    def __init__(self, max_tokens: int = 35000) -> None:
        self.max_tokens = max_tokens
        self.input_tokens = 0
        self.output_tokens = 0
        self.calls = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def reset(self, max_tokens: int | None = None) -> None:
        if max_tokens is not None:
            self.max_tokens = max_tokens
        self.input_tokens = 0
        self.output_tokens = 0
        self.calls = 0

    def record(self, usage_metadata: dict[str, Any] | None) -> None:
        self.calls += 1
        if usage_metadata:
            self.input_tokens += int(usage_metadata.get("input_tokens", 0) or 0)
            self.output_tokens += int(usage_metadata.get("output_tokens", 0) or 0)
        if self.max_tokens > 0 and self.total_tokens > self.max_tokens:
            raise TokenBudgetExceeded(
                f"Token budget exceeded: {self.total_tokens:,} / {self.max_tokens:,} "
                f"(in={self.input_tokens:,}, out={self.output_tokens:,}, calls={self.calls})"
            )

    def summary(self) -> dict[str, int]:
        return {
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "max_tokens": self.max_tokens,
        }


TOKEN_BUDGET = TokenBudgetTracker(
    max_tokens=int(os.getenv("GEMINI_TOKEN_BUDGET", "35000"))
)


def reset_sticky_model() -> None:
    global _STICKY_MODEL_OVERRIDE
    _STICKY_MODEL_OVERRIDE = None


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
        return json.loads(cleaned, strict=False)
    except json.JSONDecodeError:
        # Fallback: find outermost { ... } or [ ... ]
        for opener, closer in (("{", "}"), ("[", "]")):
            start = cleaned.find(opener)
            end = cleaned.rfind(closer)
            if start != -1 and end > start:
                return json.loads(cleaned[start : end + 1], strict=False)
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
    fallback_models = [
        m.strip()
        for m in os.getenv("GEMINI_FALLBACK_MODELS", "gemini-3.5-flash-lite,gemini-3.6-flash").split(",")
        if m.strip() and m.strip() != chosen_model
    ]
    model_chain = [chosen_model, *fallback_models]
    max_output_tokens = int(os.getenv("GEMINI_MAX_OUTPUT_TOKENS", "4096"))
    thinking_budget = int(os.getenv("GEMINI_THINKING_BUDGET", "512"))
    api_key = os.getenv("GEMINI_API_KEY")

    tools = get_langchain_tools(tool_names) if tool_names else []

    def _make_bound(m_name: str):
        kwargs: dict[str, Any] = {
            "model": m_name,
            "google_api_key": api_key,
            "max_output_tokens": max_output_tokens,
            "max_retries": 1,
        }
        if "lite" not in m_name.lower():
            kwargs["temperature"] = temperature
            kwargs["thinking_budget"] = thinking_budget
        if not tools:
            kwargs["response_mime_type"] = "application/json"
        llm_inst = ChatGoogleGenerativeAI(**kwargs)
        return llm_inst.bind_tools(tools) if tools else llm_inst

    bound_llms = {m: _make_bound(m) for m in model_chain}

    def agent_node(state: MessagesState) -> dict[str, Any]:
        global _STICKY_MODEL_OVERRIDE
        messages = [SystemMessage(content=system_prompt), *state["messages"]]

        # Start from sticky model if tripped, otherwise try chain in order
        start_idx = model_chain.index(_STICKY_MODEL_OVERRIDE) if _STICKY_MODEL_OVERRIDE in model_chain else 0
        ordered_candidates = model_chain[start_idx:] + model_chain[:start_idx]

        last_exc: Exception | None = None
        for m_name in ordered_candidates:
            llm = bound_llms[m_name]
            for attempt in range(3):
                try:
                    response = llm.invoke(messages)
                    TOKEN_BUDGET.record(getattr(response, "usage_metadata", None))
                    return {"messages": [response]}
                except Exception as exc:
                    last_exc = exc
                    msg = str(exc)
                    if "503" in msg or "429" in msg or "UNAVAILABLE" in msg:
                        wait_s = 3 * (attempt + 1)
                        time.sleep(wait_s)
                        continue
                    if "404" in msg or "NOT_FOUND" in msg:
                        break
                    raise
            _STICKY_MODEL_OVERRIDE = None
            next_idx = ordered_candidates.index(m_name) + 1
            if next_idx < len(ordered_candidates):
                _STICKY_MODEL_OVERRIDE = ordered_candidates[next_idx]
                print(
                    f"[circuit-breaker] {m_name} hit 503/429 -> switching to {_STICKY_MODEL_OVERRIDE}",
                    flush=True,
                )

        assert last_exc is not None
        raise last_exc

    graph = StateGraph(MessagesState)
    graph.add_node("agent", agent_node)
    graph.add_edge(START, "agent")
    if tools:
        graph.add_node("tools", ToolNode(tools))
        graph.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
        graph.add_edge("tools", "agent")
    else:
        graph.add_edge("agent", END)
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
    compact_payload = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if tool_names:
        instruction = (
            "להלן הקלט ב-JSON קומפקטי. השתמש בכלים שלך רק כשצריך לאמת, "
            "והחזר אך ורק JSON תקין לפי פורמט הפלט בהוראות שלך."
        )
    else:
        instruction = (
            "להלן הקלט ב-JSON קומפקטי כולל כל תוצאות הכלים הדטרמיניסטיים שנשלפו מראש. "
            "החזר אך ורק JSON תקין לפי פורמט הפלט בהוראות שלך."
        )
    user_msg = f"{instruction}\n{compact_payload}"

    before_tokens = TOKEN_BUDGET.total_tokens
    final_state = app.invoke(
        {"messages": [HumanMessage(content=user_msg)]},
        config={"recursion_limit": recursion_limit},
    )
    delta_tokens = TOKEN_BUDGET.total_tokens - before_tokens
    print(
        f"  [tokens] {agent_folder}: +{delta_tokens:,} "
        f"(cum={TOKEN_BUDGET.total_tokens:,}/{TOKEN_BUDGET.max_tokens:,}, calls={TOKEN_BUDGET.calls})",
        flush=True,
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
