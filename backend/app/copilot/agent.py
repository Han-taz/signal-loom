"""Provider-agnostic Multi-Step ReAct Agent Loop for SignalLoom Copilot.

Works uniformly across all 9 connected providers (Codex OAuth, OpenAI, Gemini,
Claude, DeepSeek, GLM, Ollama, Self-Hosted, LiteLLM) via strict JSON tool-call
envelopes (`complete_json`) + concurrent read-only tool execution + Markdown
synthesis (`complete_text`).
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any

from app.copilot.skills import CopilotSkillSpec, select_skills_for_turn
from app.copilot.tools import TOOL_DEFINITIONS, CopilotToolExecutor, ToolCallTrace

MAX_AGENT_STEPS = 4
MAX_CALLS_PER_STEP = 4


@dataclass(frozen=True)
class AgentRunResult:
    markdown: str
    suggestions: list[str]
    tool_calls: list[ToolCallTrace]
    skills_used: list[str]
    llm_used: bool


def _strip_json_fence(raw: str) -> str:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return cleaned


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    cleaned = _strip_json_fence(raw)
    try:
        parsed: Any = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            return parsed if isinstance(parsed, dict) else None
        except ValueError:
            return None
    return None


def _build_planner_system_prompt(skills: list[CopilotSkillSpec], *, ko: bool) -> str:
    lang_rule = "한국어(존댓말, 간결하고 명확하게)" if ko else "concise, clear English"
    tool_catalog = [
        {
            "name": t.name,
            "description": t.description,
            "parameters": t.parameters,
        }
        for t in TOOL_DEFINITIONS
    ]
    skill_block = "\n\n".join(s.instructions for s in skills)
    return (
        f"You are SignalLoom AI, an autonomous quantitative stock-trading research agent. Reply in {lang_rule}.\n"
        "You have REAL LIVE TOOLS to fetch KRX/US quotes, daily OHLCV technical indicators (RSI, SMA, returns, volume), "
        "account balances/positions, risk limits, saved strategies, decision receipts, Market Radar, and SEC 13F guru holdings.\n\n"
        "ACTIVE SKILLS:\n"
        f"{skill_block}\n\n"
        "AVAILABLE TOOLS (read-only):\n"
        f"{json.dumps(tool_catalog, ensure_ascii=False)}\n\n"
        "PROTOCOL (RESPOND WITH STRICT JSON ONLY — NO MARKDOWN WRAPPER OUTSIDE JSON):\n"
        "Option A — Call 1 to 4 tools (in parallel when possible) to gather live data BEFORE answering:\n"
        '{"type": "tool_calls", "calls": [{"name": "<tool_name>", "arguments": { ... }}]}\n\n'
        "Option B — Once you have enough real tool observations (or for pure greetings/concepts needing no live data), output your final Markdown answer:\n"
        '{"type": "final", "markdown": "<GitHub-flavored Markdown answer>", "suggestions": ["<clickable follow-up 1>", "<clickable follow-up 2>"]}\n\n'
        "CRITICAL RULES:\n"
        "- NEVER say '저는 실시간 시세를 조회하지 못해요' or 'I cannot check live prices'. ALWAYS call `search_symbol` -> `get_live_quote` + `get_technical_analysis`!\n"
        "- If you don't know the exact 6-digit KRX ticker (e.g. 고려아연 -> 010130), call `search_symbol` FIRST.\n"
        "- Cite ONLY actual numbers returned by tool outputs. Never invent prices or indicators.\n"
        "- Format `markdown` cleanly with `###` headings, compact Markdown tables, bullet points, **bold**, and `inline code`.\n"
        "- Safety: You can ONLY inspect data and advise; never claim you submitted an order or altered risk limits."
    )


async def run_copilot_agent(
    *,
    llm: Any,
    executor: CopilotToolExecutor,
    message: str,
    page: str,
    ko: bool,
    model: str | None,
    history: list[dict[str, str]],
    context_summary: str,
    has_active_workflow: bool,
) -> AgentRunResult | None:
    """Execute up to `MAX_AGENT_STEPS` tool-calling steps and return a synthesized Markdown answer."""
    complete_json_fn = getattr(llm, "complete_json", None)
    complete_text_fn = getattr(llm, "complete_text", None)
    has_prov_fn = getattr(llm, "has_any_provider", None)
    if not callable(complete_json_fn):
        return None
    if callable(has_prov_fn) and not has_prov_fn():
        return None

    skills = select_skills_for_turn(
        message=message,
        page=page,
        has_active_workflow=has_active_workflow,
    )
    skill_ids = [s.id for s in skills]
    system_prompt = _build_planner_system_prompt(skills, ko=ko)

    traces: list[ToolCallTrace] = []
    observations: list[dict[str, Any]] = []
    seen_calls: set[str] = set()

    for step in range(MAX_AGENT_STEPS):
        step_payload = {
            "context": context_summary,
            "recent_history": history[-6:],
            "user_message": message,
            "step": step + 1,
            "max_steps": MAX_AGENT_STEPS,
            "tool_observations": observations,
        }
        try:
            raw = await complete_json_fn(
                system_prompt=system_prompt,
                user_prompt=json.dumps(step_payload, ensure_ascii=False),
                model=model,
                max_tokens=1100,
            )
        except Exception:
            break

        if not isinstance(raw, str) or not raw.strip():
            break

        parsed = _extract_json_object(raw)
        if parsed is None:
            # Model already returned natural Markdown directly
            if len(raw.strip()) > 10 and not raw.strip().startswith("{"):
                return AgentRunResult(
                    markdown=raw.strip(),
                    suggestions=[],
                    tool_calls=traces,
                    skills_used=skill_ids,
                    llm_used=True,
                )
            break

        action_type = str(parsed.get("type") or "").strip().lower()
        if action_type == "final":
            md = str(parsed.get("markdown") or "").strip()
            raw_suggs = parsed.get("suggestions")
            suggs = (
                [str(s).strip() for s in raw_suggs if isinstance(s, str) and s.strip()][:3]
                if isinstance(raw_suggs, list)
                else []
            )
            if md:
                return AgentRunResult(
                    markdown=md,
                    suggestions=suggs,
                    tool_calls=traces,
                    skills_used=skill_ids,
                    llm_used=True,
                )
            break

        raw_calls = parsed.get("calls")
        if action_type == "tool_calls" and isinstance(raw_calls, list) and raw_calls:
            batch: list[tuple[str, dict[str, Any]]] = []
            for item in raw_calls[:MAX_CALLS_PER_STEP]:
                if not isinstance(item, dict):
                    continue
                t_name = str(item.get("name") or "").strip()
                t_args = item.get("arguments")
                args_dict: dict[str, Any] = t_args if isinstance(t_args, dict) else {}
                dedup_key = f"{t_name}:{json.dumps(args_dict, sort_keys=True, ensure_ascii=False)}"
                if not t_name or dedup_key in seen_calls:
                    continue
                seen_calls.add(dedup_key)
                batch.append((t_name, args_dict))

            if not batch:
                break

            results = await asyncio.gather(
                *(executor.execute(name, args) for name, args in batch),
                return_exceptions=False,
            )
            for (name, args), (payload, trace) in zip(batch, results, strict=True):
                traces.append(trace)
                observations.append({"tool": name, "arguments": args, "result": payload})
            continue

        break

    # Final synthesis pass when loop exhausted steps after gathering tool observations
    if observations and callable(complete_text_fn):
        lang_rule = "한국어(존댓말, 간결하고 구조화된 마크다운)" if ko else "concise, structured Markdown English"
        synth_system = (
            f"You are SignalLoom AI. Synthesize the tool observations below into a clear answer in {lang_rule}.\n"
            "- Use `###` headings, compact Markdown tables for prices/indicators/positions, bullet points, and **bold** highlights.\n"
            "- Cite ONLY actual numbers from `tool_observations`. Never claim you cannot check live quotes if data is present."
        )
        synth_user = json.dumps(
            {
                "user_message": message,
                "context": context_summary,
                "tool_observations": observations,
            },
            ensure_ascii=False,
        )
        try:
            final_md = await complete_text_fn(
                system_prompt=synth_system,
                user_prompt=synth_user,
                model=model,
                max_tokens=1100,
            )
            if isinstance(final_md, str) and final_md.strip():
                return AgentRunResult(
                    markdown=final_md.strip(),
                    suggestions=[],
                    tool_calls=traces,
                    skills_used=skill_ids,
                    llm_used=True,
                )
        except Exception:
            pass

    return None
