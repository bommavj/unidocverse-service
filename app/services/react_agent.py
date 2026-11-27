"""
ReAct Agent — Reason + Act loop powered by phi3:mini (Ollama), built as a LangGraph StateGraph.

Graph:
  START → recall → agent ⇄ tools → harvest → END
                      ↘ approval (pause) → END

  recall    load long-term memory (agent_memory) for this organisation + sector
  agent     build bounded context (system + memory + step budget + recent history), ask phi3,
            parse its JSON {thought, tool, args}
  tools     execute the tool, log it, catch repeated identical calls
  approval  tool == create_approval_request → status waiting_approval, graph ends;
            resume_agent() re-enters the graph from the saved state
  harvest   every terminal path (completed / failed / rejected) writes durable facts to agent_memory

phi3 has no native tool calling, so the agent node parses JSON itself instead of bind_tools/ToolNode.
State is persisted to agent_runs after every node, which is what lets a paused run resume days later.
"""
import json
import logging
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import text

from app.core import llm
from app.core.database import SessionLocal
from app.services.agent_tools import TOOL_DESCRIPTIONS, call_tool

logger = logging.getLogger(__name__)

OLLAMA_MODEL = "phi3:mini"
MAX_ITERATIONS = 6
HISTORY_WINDOW = 10      # recent messages sent to the model (the task message is always kept)
MEMORY_RECALL = 5        # facts injected from earlier runs
MEMORY_KEEP = 30         # facts kept per organisation + sector

SYSTEM_PROMPT = """You are a JSON-only ReAct agent. Output ONLY a single JSON object. No markdown, no backticks, no explanation text.

{tool_descriptions}

Output format — pick ONE:

Call a tool:
{{"thought":"brief reason","tool":"tool_name","args":{{}}}}

Finish the task:
{{"thought":"brief reason","tool":"final_answer","args":{{"summary":"what was done","actions_taken":[]}}}}

Ask human approval (for: {approval_level}):
{{"thought":"need approval","tool":"create_approval_request","args":{{"run_id":"{run_id}","title":"...","description":"...","proposed_action":{{}},"reasoning":"..."}}}}

Rules: valid JSON only. No prose. No markdown fences. Start your response with {{ and end with }}.
"""


class AgentState(TypedDict, total=False):
    run_id: str
    tenant_id: str
    sector: str
    task_name: str
    approval_level: str
    history: List[Dict]
    iteration: int
    max_iterations: int
    memories: List[str]
    pending: Optional[Dict]        # parsed {thought, tool, args} waiting for the tools node
    calls: List[str]               # signatures of executed calls, for repeat detection
    status: str                    # thinking | acting | waiting_approval | completed | failed
    outcome: Any
    error: Optional[str]


# ── persistence ──────────────────────────────────────────────────────────────

def _save_history(db, run_id: str, history: List, status: str, iteration: int):
    db.execute(text("""
        UPDATE agent_runs
        SET history = CAST(:h AS jsonb), status = :s, iteration = :i, updated_at = NOW()
        WHERE id = :id
    """), {"h": json.dumps(history), "s": status, "i": iteration, "id": run_id})
    db.commit()


def _log_tool_call(db, run_id: str, iteration: int, tool: str, args: Dict, result: Any, latency_ms: int, error: str = None):
    db.execute(text("""
        INSERT INTO agent_tool_calls (id, run_id, iteration, tool_name, args, result, error, latency_ms)
        VALUES (:id, :run_id, :iter, :tool,
                CAST(:args AS jsonb), CAST(:result AS jsonb), :error, :lat)
    """), {
        "id": str(uuid.uuid4()), "run_id": run_id, "iter": iteration,
        "tool": tool, "args": json.dumps(args),
        "result": json.dumps(result) if result is not None else None,
        "error": error, "lat": latency_ms
    })
    db.commit()


def _parse_llm_json(raw: str) -> Optional[Dict]:
    """Extract and normalize JSON from phi3 output.
    phi3 sometimes uses {action:{toolName:...}, input:{...}} instead of {tool:..., args:{...}}.
    """
    raw = raw.strip()
    # Strip qwen3 <think>...</think> reasoning blocks before parsing
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    raw = re.sub(r"```[a-z]*\s*", "", raw)
    raw = re.sub(r"```\s*", "", raw)

    # find outermost { ... }
    start = raw.find("{")
    if start == -1:
        return None
    depth = 0
    parsed = None
    for i, ch in enumerate(raw[start:], start):
        if ch == "{": depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    parsed = json.loads(raw[start:i+1])
                except json.JSONDecodeError:
                    return None
                break
    if not parsed:
        return None

    # Normalize phi3 variants → standard {thought, tool, args}
    if "tool" not in parsed:
        # phi3 uses action.toolName or action.tool
        action = parsed.get("action") or {}
        tool = action.get("toolName") or action.get("tool") or parsed.get("toolName") or ""
        args = parsed.get("input") or parsed.get("parameters") or parsed.get("args") or {}
        if tool:
            parsed["tool"] = tool
            parsed["args"] = args

    return parsed


# ── long-term memory ─────────────────────────────────────────────────────────

def _recall(db, tenant_id: str, sector: str, task_name: str) -> List[str]:
    """Newest facts for this organisation + sector, same task first."""
    rows = db.execute(text("""
        SELECT fact FROM agent_memory
        WHERE tenant_id::text = :t AND sector = :s
        ORDER BY (task_name IS NOT DISTINCT FROM :task) DESC, created_at DESC
        LIMIT :n
    """), {"t": tenant_id, "s": sector, "task": task_name, "n": MEMORY_RECALL}).fetchall()
    return [r[0] for r in rows]


def _remember(db, state: AgentState, kind: str, fact: str):
    fact = fact.strip()[:500]
    if not fact:
        return
    scope = {"t": state["tenant_id"], "s": state["sector"]}
    exists = db.execute(text("""
        SELECT 1 FROM agent_memory WHERE tenant_id::text = :t AND sector = :s AND fact = :f LIMIT 1
    """), {**scope, "f": fact}).fetchone()
    if exists:
        return
    db.execute(text("""
        INSERT INTO agent_memory (tenant_id, sector, task_name, kind, fact, source_run_id)
        VALUES (CAST(:t AS uuid), :s, :task, :k, :f, CAST(:r AS uuid))
    """), {**scope, "task": state.get("task_name"), "k": kind, "f": fact, "r": state["run_id"]})
    db.execute(text("""
        DELETE FROM agent_memory WHERE tenant_id::text = :t AND sector = :s AND id NOT IN (
            SELECT id FROM agent_memory WHERE tenant_id::text = :t AND sector = :s
            ORDER BY created_at DESC LIMIT :keep)
    """), {**scope, "keep": MEMORY_KEEP})
    db.commit()


# ── graph ────────────────────────────────────────────────────────────────────

def _context(state: AgentState) -> List[Dict]:
    """System prompt + recalled memory + step budget + bounded history."""
    system = SYSTEM_PROMPT.format(
        tool_descriptions=TOOL_DESCRIPTIONS,
        run_id=state["run_id"],
        approval_level=state["approval_level"],
    )
    if state.get("memories"):
        system += "\nKnown from earlier runs (may be out of date — check with tools before acting):\n- " \
                  + "\n- ".join(state["memories"]) + "\n"
    step, limit = state["iteration"], state["max_iterations"]
    system += f"\nStep {step} of {limit}."
    if step >= limit:
        system += " This is your final step: call final_answer now with what you have."

    history = state["history"]
    if len(history) > HISTORY_WINDOW + 1:
        history = history[:1] + history[-HISTORY_WINDOW:]
    return [{"role": "system", "content": system}] + history


def _build_graph(db):
    def recall(state: AgentState):
        try:
            memories = _recall(db, state["tenant_id"], state["sector"], state.get("task_name"))
        except Exception as e:
            db.rollback()
            logger.warning(f"[Agent {state['run_id']}] memory recall failed (non-fatal): {e}")
            memories = []
        return {"memories": memories}

    def agent(state: AgentState):
        run_id = state["run_id"]
        iteration = state["iteration"] + 1
        history = list(state["history"])
        _save_history(db, run_id, history, "thinking", iteration)
        logger.info(f"[Agent {run_id}] iteration {iteration}")

        try:
            response = llm.chat(
                model=OLLAMA_MODEL,
                messages=_context({**state, "iteration": iteration}),
                options={"temperature": 0.1, "num_predict": 512, "think": False},
            )
            raw_content = response["message"]["content"]
        except Exception as e:
            logger.error(f"[Agent {run_id}] Ollama error: {e}")
            return {"iteration": iteration, "status": "failed", "error": str(e), "pending": None}

        history.append({"role": "assistant", "content": raw_content})
        parsed = _parse_llm_json(raw_content)
        if not parsed:
            logger.warning(f"[Agent {run_id}] Could not parse JSON: {raw_content[:200]}")
            history.append({"role": "user", "content": "Your response was not valid JSON. Please respond with ONLY a JSON object."})
            parsed = None
        elif not parsed.get("tool"):
            history.append({"role": "user", "content": "Missing 'tool' field. Please include a tool name."})
            parsed = None
        else:
            logger.info(f"[Agent {run_id}] thought='{parsed.get('thought', '')[:80]}' tool={parsed['tool']}")

        return {"iteration": iteration, "history": history, "pending": parsed, "status": "thinking"}

    def tools(state: AgentState):
        run_id, iteration = state["run_id"], state["iteration"]
        tool_name = state["pending"]["tool"]
        args = state["pending"].get("args") or {}
        history = list(state["history"])
        calls = list(state.get("calls") or [])

        signature = f"{tool_name}:{json.dumps(args, sort_keys=True)}"
        if tool_name not in ("final_answer", "create_approval_request") and signature in calls:
            history.append({"role": "user", "content": (
                f"You already called {tool_name} with these exact arguments and have its result above. "
                "Do not repeat it: use a different tool or call final_answer.")})
            return {"history": history, "pending": None}

        _save_history(db, run_id, history, "acting", iteration)
        t0 = datetime.utcnow()
        result = call_tool(tool_name, args)
        latency = int((datetime.utcnow() - t0).total_seconds() * 1000)
        error = result.get("error") if isinstance(result, dict) else None
        _log_tool_call(db, run_id, iteration, tool_name, args, result, latency, error)
        calls.append(signature)

        if tool_name == "final_answer" or (isinstance(result, dict) and result.get("__final__")):
            return {"history": history, "calls": calls, "pending": None, "status": "completed", "outcome": result}

        if tool_name == "create_approval_request":
            # Tool already updated DB status to waiting_approval
            history.append({"role": "user", "content": f"Approval request created: {json.dumps(result)}. Pausing until human decision."})
            return {"history": history, "calls": calls, "pending": None, "status": "waiting_approval", "outcome": result}

        history.append({"role": "user", "content": f"Tool result for {tool_name}: {json.dumps(result)}"})
        update: AgentState = {"history": history, "calls": calls, "pending": None}
        if error:
            update["error"] = f"{tool_name}: {error}"
        return update

    def approval(state: AgentState):
        _save_history(db, state["run_id"], state["history"], "waiting_approval", state["iteration"])
        logger.info(f"[Agent {state['run_id']}] paused — waiting for approval {(state.get('outcome') or {}).get('approval_id')}")
        return {}

    def harvest(state: AgentState):
        run_id, status = state["run_id"], state.get("status")
        if status not in ("completed", "failed"):
            status = "failed"
            state = {**state, "error": state.get("error") or "Max iterations reached"}
            logger.warning(f"[Agent {run_id}] max iterations reached")

        _save_history(db, run_id, state["history"], status, state["iteration"])
        if status == "completed":
            db.execute(text("""
                UPDATE agent_runs SET status='completed', outcome=CAST(:o AS jsonb), ended_at=NOW()
                WHERE id=:id
            """), {"o": json.dumps(state.get("outcome")), "id": run_id})
            logger.info(f"[Agent {run_id}] completed after {state['iteration']} iterations")
        else:
            db.execute(text("UPDATE agent_runs SET status='failed', error_message=:e, ended_at=NOW() WHERE id=:id"),
                       {"e": state.get("error"), "id": run_id})
        db.commit()

        try:
            task = state.get("task_name") or "task"
            if status == "completed":
                outcome = state.get("outcome") or {}
                summary = outcome.get("summary") if isinstance(outcome, dict) else None
                if summary:
                    _remember(db, state, "outcome", f"{task}: {summary}")
            elif state.get("error"):
                _remember(db, state, "tool_error", f"{task} failed: {state['error']}")
            for msg in state["history"]:
                if msg["role"] == "user" and msg["content"].startswith("Human rejected"):
                    _remember(db, state, "rejection", f"{task}: {msg['content']}")
        except Exception as e:
            db.rollback()
            logger.warning(f"[Agent {run_id}] memory harvest failed (non-fatal): {e}")
        return {"status": status}

    def after_agent(state: AgentState) -> Literal["tools", "agent", "harvest"]:
        if state.get("status") == "failed":
            return "harvest"
        if state.get("pending"):
            return "tools"
        return "agent" if state["iteration"] < state["max_iterations"] else "harvest"

    def after_tools(state: AgentState) -> Literal["agent", "approval", "harvest"]:
        if state.get("status") == "waiting_approval":
            return "approval"
        if state.get("status") == "completed":
            return "harvest"
        return "agent" if state["iteration"] < state["max_iterations"] else "harvest"

    graph = StateGraph(AgentState)
    graph.add_node("recall", recall)
    graph.add_node("agent", agent)
    graph.add_node("tools", tools)
    graph.add_node("approval", approval)
    graph.add_node("harvest", harvest)

    graph.add_edge(START, "recall")
    graph.add_edge("recall", "agent")
    graph.add_conditional_edges("agent", after_agent, {"tools": "tools", "agent": "agent", "harvest": "harvest"})
    graph.add_conditional_edges("tools", after_tools, {"agent": "agent", "approval": "approval", "harvest": "harvest"})
    graph.add_edge("approval", END)
    graph.add_edge("harvest", END)
    return graph.compile()


def run_agent(run_id: str):
    """
    Run (or continue) the agent graph. Called as a background task.
    Reads the run from DB; every node writes its state back, so a paused run continues from there.
    """
    db = SessionLocal()
    try:
        row = db.execute(text("SELECT * FROM agent_runs WHERE id = :id"), {"id": run_id}).fetchone()
        if not row:
            logger.error(f"Agent run {run_id} not found")
            return
        run = dict(row._mapping)

        history: List[Dict] = run.get("history") or []
        # Build initial user message if history is empty
        if not history:
            trigger = run.get("trigger_payload") or {}
            history.append({
                "role": "user",
                "content": (
                    f"Sector: {run.get('sector') or 'general'}\n"
                    f"Task: {run.get('task_name') or 'general task'}\n"
                    f"Instruction: {run.get('instruction') or ''}\n"
                    f"Context: {json.dumps(trigger)}\n\n"
                    f"Start working on this task. Gather information using tools, then decide what to do."
                )
            })

        iteration = run.get("iteration") or 0
        # A resumed run gets a fresh budget on top of the steps it already used.
        max_iterations = iteration + MAX_ITERATIONS
        state: AgentState = {
            "run_id": run_id,
            "tenant_id": str(run.get("tenant_id")),
            "sector": run.get("sector") or "general",
            "task_name": run.get("task_name"),
            "approval_level": run.get("approval_level") or "external",
            "history": history,
            "iteration": iteration,
            "max_iterations": max_iterations,
            "calls": [],
            "status": "thinking",
        }
        _build_graph(db).invoke(state, config={"recursion_limit": 2 * MAX_ITERATIONS + 6})
    finally:
        db.close()


def resume_agent(run_id: str, decision: str, comment: str = ""):
    """
    Resume a paused agent after human approval/rejection.
    decision: 'approve' | 'reject'
    """
    db = SessionLocal()
    try:
        row = db.execute(text("SELECT * FROM agent_runs WHERE id=:id"), {"id": run_id}).fetchone()
        if not row:
            return {"error": "Run not found"}
        run = dict(row._mapping)

        if run["status"] != "waiting_approval":
            return {"error": f"Run is not paused (status={run['status']})"}

        history: List = run.get("history") or []
        if decision == "reject":
            history.append({"role": "user", "content": f"Human rejected the proposed action. Reason: {comment or 'No reason given'}. Please reconsider and either try a different approach or call final_answer."})
        else:
            history.append({"role": "user", "content": f"Human approved the action. {comment or ''} Proceed to execute and then call final_answer."})
        db.execute(text("UPDATE agent_runs SET history=CAST(:h AS jsonb), status='thinking', updated_at=NOW() WHERE id=:id"),
                   {"h": json.dumps(history), "id": run_id})
        db.commit()
    finally:
        db.close()

    run_agent(run_id)
    return {"ok": True, "decision": decision}
