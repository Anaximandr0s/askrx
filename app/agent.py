import json
import logging
import time
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_groq import ChatGroq
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt
from sqlglot.errors import ParseError

from app.charts import select_chart
from app.config import settings
from app.database import UnsafeQuery, execute_query_result, explain_query, summarize_explain
from app.errors import (
    EXECUTION_ERROR,
    MODEL_REFUSED,
    POLICY_BLOCKED,
    VALIDATION_ERROR,
    AgentError,
)
from app.models import SQLDraft, SQLReview, Task, TaskPlan
from app.prompts import ANSWER, PLAN_REVISER, PLANNER, SQL_GENERATOR, SQL_REVIEW
from app.rag import generate_vect_db_queries, retrieve_examples, retrieve_schema, retrieve_values
from app.state import AgentState, SQLTaskState
from app.tracing import invoke_model, mask_rows, observation

logger = logging.getLogger(__name__)
_REFUSAL_MARKERS = (
    "i can't",
    "i cannot",
    "i'm sorry",
    "i am sorry",
    "cannot assist",
    "can't assist",
    "cannot help",
    "can't help",
    "unable to help",
    "not able to help",
    "against my",
    "as an ai",
)

FORMAT_LABELS = {
    "table": "Table",
    "line": "Line chart",
    "bar": "Bar chart",
    "horizontal_bar": "Horizontal bar chart",
    "pie": "Pie chart",
    "scatter": "Scatter plot",
    "kpi": "KPI card",
}


def language_model(name: str | None = None):
    if not settings.llm_api_key:
        raise RuntimeError("Set GROQ_API_KEY in .env before sending a question.")
    model = name or settings.llm_model
    extra = {"reasoning_format": "hidden"} if "gpt-oss" in model else {}
    return ChatGroq(
        model=model,
        api_key=settings.llm_api_key,
        temperature=settings.llm_temperature,
        max_tokens=4096,
        timeout=settings.llm_timeout_seconds,
        **extra,
    )


def _extract_json(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("Model did not return a JSON object.")
    payload = json.loads(text[start : end + 1])
    if not isinstance(payload, dict):
        raise ValueError("Model did not return a JSON object.")
    return payload


def _looks_like_refusal(text: str) -> bool:
    normalized = text.strip().lower()
    return not normalized or any(marker in normalized for marker in _REFUSAL_MARKERS)


def _validation_detail(schema, error: Exception) -> str:
    if hasattr(error, "errors"):
        try:
            first = error.errors()[0]
            location = ".".join(str(part) for part in first.get("loc", ())) or "payload"
            message = first.get("msg", "invalid value")
            return f"The model returned an invalid {schema.__name__} payload ({location}: {message})."
        except Exception:
            pass
    return f"The model returned an invalid {schema.__name__} payload."


def _invoke_json(model, schema, messages, *, trace_id=None, model_name=None, trace_name="llm_call"):
    # Reasoning models sometimes return empty or non-JSON content; retry with a stricter instruction.
    last_code = VALIDATION_ERROR
    last_message = f"The model returned an invalid {schema.__name__} payload."
    for attempt in range(3):
        current = messages
        if attempt:
            current = [
                *messages[:-1],
                HumanMessage(content=str(messages[-1].content) + "\nReturn only the JSON object matching the required schema, with no markdown or extra text."),
            ]
        response = invoke_model(model, current, trace_id=trace_id, model_name=model_name, trace_name=trace_name if attempt == 0 else f"{trace_name}_retry")
        text = str(response.content)
        try:
            payload = _extract_json(text)
        except Exception:
            if _looks_like_refusal(text):
                last_code = MODEL_REFUSED
                last_message = "The language model refused or returned an empty response. Rephrase the question and try again."
            else:
                last_code = VALIDATION_ERROR
                last_message = f"The language model returned malformed JSON instead of a valid {schema.__name__} payload."
            continue
        try:
            return schema.model_validate(payload)
        except Exception as error:
            last_code = VALIDATION_ERROR
            last_message = _validation_detail(schema, error)
    raise AgentError(last_code, last_message, 422 if last_code in (MODEL_REFUSED, VALIDATION_ERROR) else 502)


def _history(conversation: list[dict[str, str]]):
    return [
        AIMessage(content=m["content"]) if m["role"] == "assistant" else HumanMessage(content=m["content"])
        for m in conversation[-12:]
        if m.get("role") in ("user", "assistant")
    ]


def _normalize_plan(proposal: TaskPlan, question: str) -> TaskPlan:
    ids = [task.id for task in proposal.tasks]
    if (
        not ids
        or len(ids) > 8
        or len(ids) != len(set(ids))
        or any(dependency not in ids[:i] for i, task in enumerate(proposal.tasks) for dependency in task.depends_on)
    ):
        return TaskPlan(goal=proposal.goal or question, output_format=proposal.output_format, tasks=[Task(id="task_1", goal=question, depends_on=[])])
    if not proposal.goal:
        proposal = TaskPlan(goal=proposal.tasks[0].goal or question, output_format=proposal.output_format, tasks=proposal.tasks)
    return proposal


def _render_plan(plan: dict) -> str:
    lines = ["**Analysis plan**"]
    if plan.get("goal"):
        lines.append(f"**Goal:** {plan['goal']}")
    output_format = plan.get("output_format")
    if output_format:
        lines.append(f"**Output format:** {FORMAT_LABELS.get(output_format, output_format)}")
    tasks = plan.get("tasks") or []
    if len(tasks) > 1:
        lines.append("**Tasks:**")
        for index, task in enumerate(tasks, start=1):
            lines.append(f"{index}. {task.get('goal') or 'Analysis task'}")
    return "\n".join(lines)


def plan_approval_payload(state: dict) -> dict:
    plan = state.get("plan", {}) or {}
    return {
        "type": "plan_approval",
        "status": "awaiting_approval",
        "plan": plan,
        "summary": _render_plan(plan),
        "plan_version": state.get("plan_version", 1),
        "plan_versions": state.get("plan_versions", []) or [],
        "feedback_history": state.get("feedback_history", []) or [],
        "actions": ["approve", "feedback", "cancel"],
    }


def _task_sql_graph():
    def generate_vect_db_query(state: SQLTaskState):
        task = state["task"]
        trace_id = state.get("trace_id")
        with observation(
            "query_decomposition",
            input={"question": state["question"], "task_goal": task.get("goal"), "dependencies": state.get("dependency_results", [])},
            metadata={"task_id": task.get("id"), "model": state.get("model_name")},
            trace_id=trace_id,
        ) as span:
            queries = generate_vect_db_queries(
                language_model(state.get("model_name")),
                state["question"],
                task["goal"],
                state.get("dependency_results", []),
                trace_id=trace_id,
                model_name=state.get("model_name"),
            )
            span.update(output=queries, metadata={"task_id": task.get("id"), "queries": {key: len(value) for key, value in queries.items()}})
        db_results = retrieve_schema(queries, trace_id=trace_id) + retrieve_values(queries, trace_id=trace_id) + retrieve_examples(queries, trace_id=trace_id)
        return {
            "db_results": db_results,
            "context": "\n\n".join(dict.fromkeys(db_results)),
            "corrections": 0,
            "retry_count": 0,
            "error": "",
            "error_code": "",
            "status": "running",
        }

    def merge_context(state: SQLTaskState):
        context = state.get("context") or "\n\n".join(dict.fromkeys(state.get("db_results", [])))
        return {"context": context or "No matching retrieval context found."}

    def generate(state: SQLTaskState):
        task = state["task"]
        plan = state.get("plan") or {}
        trace_id = state.get("trace_id")
        retry_number = state.get("retry_count", 0)
        model = language_model(state.get("model_name"))
        content = json.dumps(
            {
                "question": state["question"],
                "plan": plan,
                "task": task,
                "dependencies": state.get("dependency_results", []),
                "history": state.get("conversation", [])[-12:],
                "context": state["context"],
                "today": settings.reference_date,
            },
            default=str,
        )
        with observation(
            "sql_generation",
            input={"task_id": task.get("id"), "question": state["question"], "plan": plan, "task": task, "retry_number": retry_number},
            metadata={"task_id": task.get("id"), "model": state.get("model_name"), "retry_number": retry_number},
            trace_id=trace_id,
        ) as span:
            draft = _invoke_json(
                model,
                SQLDraft,
                [SystemMessage(content=SQL_GENERATOR), *_history(state.get("conversation", [])), HumanMessage(content=content)],
                trace_id=trace_id,
                model_name=state.get("model_name"),
                trace_name="sql_generation_llm",
            )
            span.update(output={"sql": draft.query, "task_id": task.get("id"), "retry_number": retry_number})
        return {"sql": draft.query}

    def validate(state: SQLTaskState):
        task_id = state.get("task", {}).get("id")
        trace_id = state.get("trace_id")
        retry_number = state.get("retry_count", 0)
        with observation(
            "explain",
            input={"task_id": task_id, "sql": state["sql"], "retry_number": retry_number},
            metadata={"task_id": task_id, "retry_number": retry_number, "statement": "EXPLAIN"},
            trace_id=trace_id,
        ) as span:
            try:
                plan = explain_query(state["sql"])
                span.update(output={"explain": plan, "ok": True, "task_id": task_id, "retry_number": retry_number})
                return {"explain": plan, "error": "", "error_code": ""}
            except UnsafeQuery as error:
                span.update(
                    output={"explain": [], "ok": False, "error": str(error), "error_code": POLICY_BLOCKED, "retry_number": retry_number},
                    level="ERROR",
                    status_message=str(error)[:500],
                )
                return {"explain": [], "error": str(error), "error_code": POLICY_BLOCKED}
            except ParseError as error:
                span.update(
                    output={
                        "explain": [],
                        "ok": False,
                        "error": "The generated SQL could not be parsed.",
                        "error_code": VALIDATION_ERROR,
                        "retry_number": retry_number,
                    },
                    level="ERROR",
                    status_message=str(error)[:500],
                )
                return {"explain": [], "error": "The generated SQL could not be parsed.", "error_code": VALIDATION_ERROR}
            except Exception as error:
                span.update(
                    output={"explain": [], "ok": False, "error": str(error), "error_code": EXECUTION_ERROR, "retry_number": retry_number},
                    level="ERROR",
                    status_message=str(error)[:500],
                )
                return {"explain": [], "error": str(error), "error_code": EXECUTION_ERROR}

    def review(state: SQLTaskState):
        task_id = state.get("task", {}).get("id")
        trace_id = state.get("trace_id")
        retries = state.get("retry_count", state.get("corrections", 0))
        base_input = {
            "task_id": task_id,
            "question": state["question"],
            "plan": state.get("plan", {}),
            "task": state.get("task", {}),
            "sql": state["sql"],
            "explain": state.get("explain", []),
            "database_error": state.get("error", ""),
            "retry_number": retries,
        }
        with observation(
            "intent_check",
            input=base_input,
            metadata={"task_id": task_id, "model": state.get("model_name"), "retry_number": retries, "max_retries": settings.max_retries},
            trace_id=trace_id,
        ) as span:
            if state.get("error_code") == POLICY_BLOCKED:
                reason = state.get("error") or "The query was blocked by the compliance policy."
                span.update(
                    output={"ok": False, "reason": reason, "retry_number": retries, "error_code": POLICY_BLOCKED}, level="ERROR", status_message=reason[:500]
                )
                return {"status": "failed", "retry": False, "retry_count": retries, "error": reason, "error_code": POLICY_BLOCKED}
            if retries >= settings.max_retries:
                error_code = state.get("error_code") or VALIDATION_ERROR
                span.update(
                    output={"ok": False, "reason": "Maximum SQL retries reached.", "retry_number": retries, "error_code": error_code},
                    level="ERROR",
                    status_message="Maximum SQL retries reached.",
                )
                return {
                    "status": "failed",
                    "retry": False,
                    "retry_count": retries,
                    "error": state.get("error") or "Maximum SQL retries reached.",
                    "error_code": error_code,
                }
            model = language_model(state.get("model_name"))
            content = json.dumps(
                {
                    "question": state["question"],
                    "plan": state.get("plan", {}),
                    "task": state.get("task", {}),
                    "history": state.get("conversation", [])[-12:],
                    "context": state["context"],
                    "query": state["sql"],
                    "explain_report": state.get("explain", []),
                    "database_error": state.get("error", ""),
                    "reference_date": settings.reference_date,
                },
                default=str,
            )
            verdict = _invoke_json(
                model,
                SQLReview,
                [SystemMessage(content=SQL_REVIEW), HumanMessage(content=content)],
                trace_id=trace_id,
                model_name=state.get("model_name"),
                trace_name="intent_check_llm",
            )
            corrected = verdict.query.strip() or state["sql"]
            same_query = corrected.rstrip(";") == state["sql"].strip().rstrip(";")
            if not state.get("error") and verdict.ok and same_query:
                result = {"retry": False, "status": "validated", "error_code": ""}
            elif retries >= settings.max_retries or same_query:
                result = {
                    "retry": False,
                    "status": "failed",
                    "error": state.get("error") or verdict.reason or "The SQL query could not be validated.",
                    "error_code": state.get("error_code") or VALIDATION_ERROR,
                    "retry_count": retries,
                    "corrections": retries,
                }
            else:
                retries += 1
                result = {
                    "sql": corrected,
                    "corrections": retries,
                    "retry_count": retries,
                    "error": "",
                    "error_code": "",
                    "retry": True,
                    "status": "correcting",
                }
            span.update(
                output={
                    "ok": verdict.ok,
                    "query": corrected,
                    "reason": verdict.reason,
                    "same_query": same_query,
                    "retry_number": retries,
                    "status": result["status"],
                    "error_code": result.get("error_code", ""),
                },
                level="ERROR" if result["status"] == "failed" else "DEFAULT",
                status_message=str(result.get("error") or "")[:500] or None,
            )
        return result

    def execute(state: SQLTaskState):
        task_id = state.get("task", {}).get("id")
        trace_id = state.get("trace_id")
        started = time.perf_counter()
        with observation(
            "execution",
            input={"task_id": task_id, "sql": state["sql"], "retry_number": state.get("retry_count", 0)},
            metadata={"task_id": task_id, "retry_number": state.get("retry_count", 0)},
            trace_id=trace_id,
        ) as span:
            try:
                columns, rows, truncated = execute_query_result(state["sql"])
                execution_ms = round((time.perf_counter() - started) * 1000, 2)
                span.update(
                    output={
                        "task_id": task_id,
                        "columns": columns,
                        "row_count": len(rows),
                        "sample_rows": mask_rows(columns, rows, settings.trace_sample_rows),
                        "duration_ms": execution_ms,
                        "truncated_at_row_limit": truncated,
                    },
                    metadata={"task_id": task_id, "row_count": len(rows), "duration_ms": execution_ms, "row_limit": settings.query_row_limit},
                )
                return {
                    "columns": columns,
                    "rows": rows,
                    "status": "completed",
                    "error": "",
                    "error_code": "",
                    "truncated": truncated,
                    "execution_ms": execution_ms,
                }
            except UnsafeQuery as error:
                execution_ms = round((time.perf_counter() - started) * 1000, 2)
                span.update(
                    output={"task_id": task_id, "ok": False, "error": str(error), "error_code": POLICY_BLOCKED, "duration_ms": execution_ms},
                    metadata={"task_id": task_id, "duration_ms": execution_ms},
                    level="ERROR",
                    status_message=str(error)[:500],
                )
                return {"error": str(error), "error_code": POLICY_BLOCKED, "status": "execution_error", "execution_ms": execution_ms}
            except Exception as error:
                execution_ms = round((time.perf_counter() - started) * 1000, 2)
                span.update(
                    output={"task_id": task_id, "ok": False, "error": str(error), "error_code": EXECUTION_ERROR, "duration_ms": execution_ms},
                    metadata={"task_id": task_id, "duration_ms": execution_ms},
                    level="ERROR",
                    status_message=str(error)[:500],
                )
                return {"error": str(error), "error_code": EXECUTION_ERROR, "status": "execution_error", "execution_ms": execution_ms}

    def after_review(state: SQLTaskState) -> Literal["validate", "execute", "end"]:
        if state.get("retry"):
            return "validate"
        if state.get("status") == "validated":
            return "execute"
        return "end"

    def after_execute(state: SQLTaskState) -> Literal["review", "end"]:
        return "review" if state.get("status") == "execution_error" else "end"

    graph = StateGraph(SQLTaskState)
    graph.add_node("generate_vect_db_query", generate_vect_db_query)
    graph.add_node("merge_context", merge_context)
    graph.add_node("generate", generate)
    graph.add_node("validate", validate)
    graph.add_node("review", review)
    graph.add_node("execute", execute)

    graph.add_edge(START, "generate_vect_db_query")
    graph.add_edge("generate_vect_db_query", "merge_context")
    graph.add_edge("merge_context", "generate")
    graph.add_edge("generate", "validate")
    graph.add_edge("validate", "review")
    graph.add_conditional_edges("review", after_review, {"validate": "validate", "execute": "execute", "end": END})
    graph.add_conditional_edges("execute", after_execute, {"review": "review", "end": END})
    return graph.compile()


def build_agent(checkpointer=None):
    sql_graph = _task_sql_graph()

    def plan_question(state: AgentState):
        model = language_model(state.get("model_name"))
        content = json.dumps(
            {"question": state["question"], "conversation": state.get("conversation", [])[-12:], "today": settings.reference_date}, default=str
        )
        with observation(
            "planning",
            input={"question": state["question"], "mode": "initial", "today": settings.reference_date},
            metadata={"model": state.get("model_name"), "turn_id": state.get("turn_id"), "version": 1},
            trace_id=state.get("trace_id"),
        ) as span:
            proposal = _invoke_json(
                model,
                TaskPlan,
                [SystemMessage(content=PLANNER), HumanMessage(content=content)],
                trace_id=state.get("trace_id"),
                model_name=state.get("model_name"),
                trace_name="plan_generation",
            )
            proposal = _normalize_plan(proposal, state["question"])
            plan = proposal.model_dump()
            span.update(output={"plan": plan, "plan_version": 1})
        return {
            "plan": plan,
            "plan_version": 1,
            "plan_versions": [plan],
            "feedback_history": [],
            "approval_status": "awaiting_approval",
            "approved_plan": {},
            "results": [],
        }

    def revise_plan(state: AgentState):
        model = language_model(state.get("model_name"))
        previous_version = state.get("plan_version", 1)
        version = previous_version + 1
        content = json.dumps(
            {
                "question": state["question"],
                "previous_plan": state.get("plan", {}),
                "feedback_history": state.get("feedback_history", []),
                "conversation": state.get("conversation", [])[-12:],
                "today": settings.reference_date,
            },
            default=str,
        )
        with observation(
            "planning",
            input={
                "question": state["question"],
                "mode": "revision",
                "previous_plan": state.get("plan", {}),
                "feedback_history": state.get("feedback_history", []),
                "today": settings.reference_date,
            },
            metadata={"model": state.get("model_name"), "turn_id": state.get("turn_id"), "version": version},
            trace_id=state.get("trace_id"),
        ) as span:
            proposal = _invoke_json(
                model,
                TaskPlan,
                [SystemMessage(content=PLAN_REVISER), HumanMessage(content=content)],
                trace_id=state.get("trace_id"),
                model_name=state.get("model_name"),
                trace_name="plan_revision",
            )
            proposal = _normalize_plan(proposal, state["question"])
            plan = proposal.model_dump()
            span.update(output={"plan": plan, "plan_version": version})
        return {"plan": plan, "plan_version": version, "plan_versions": [*state.get("plan_versions", []), plan], "approval_status": "awaiting_approval"}

    def present_plan(state: AgentState):
        payload = plan_approval_payload(state)
        decision = interrupt(payload)
        action = str(decision.get("action", "")).strip().lower() if isinstance(decision, dict) else ""
        feedback = str(decision.get("feedback", "") or "").strip() if isinstance(decision, dict) else ""
        round_number = state.get("plan_version", 1)
        with observation(
            "approval_round",
            input={"plan_version": round_number, "plan": payload["plan"], "feedback_history": payload["feedback_history"], "round": round_number},
            metadata={"round": round_number, "plan_version": round_number, "turn_id": state.get("turn_id"), "chat_id": state.get("chat_id")},
            trace_id=state.get("trace_id"),
        ) as span:
            if action == "approve":
                result = {"approval_status": "approved", "approved_plan": state.get("plan", {})}
                span.update(output={"decision": "approve", "final": True, "plan_version": round_number})
            elif action == "cancel":
                result = {"approval_status": "cancelled"}
                span.update(output={"decision": "cancel", "final": True, "plan_version": round_number})
            else:
                history = [*state.get("feedback_history", []), feedback]
                result = {"approval_status": "revising", "feedback_history": history}
                span.update(output={"decision": "feedback", "feedback": feedback, "feedback_history": history, "final": False, "plan_version": round_number})
        return result

    def after_approval(state: AgentState) -> Literal["schedule_tasks", "revise_plan", "cancel_plan"]:
        status = state.get("approval_status")
        if status == "approved":
            return "schedule_tasks"
        if status == "cancelled":
            return "cancel_plan"
        return "revise_plan"

    def cancel_plan(state: AgentState):
        return {"approval_status": "cancelled", "answer": "Plan cancelled. No queries were run."}

    def schedule(state: AgentState):
        plan = state.get("approved_plan") or state.get("plan", {})
        tasks = plan.get("tasks", [])
        results = [item for item in state.get("results", []) if item.get("turn_id") == state.get("turn_id")]
        completed = {item["task_id"] for item in results}
        ready = [task for task in tasks if task["id"] not in completed and set(task.get("depends_on", [])) <= completed]
        if not ready and len(completed) < len(tasks):
            blocked = [
                {
                    "task_id": task["id"],
                    "goal": task.get("goal") or "",
                    "turn_id": state.get("turn_id"),
                    "sql": "",
                    "columns": [],
                    "rows": [],
                    "status": "failed",
                    "error": "Task dependencies could not be resolved.",
                    "error_code": EXECUTION_ERROR,
                    "corrections": 0,
                    "chart": None,
                    "explain_summary": "",
                    "guardrails": {
                        "read_only": True,
                        "timeout_seconds": settings.query_timeout_seconds,
                        "row_limit": settings.query_row_limit,
                        "truncated": False,
                    },
                }
                for task in tasks
                if task["id"] not in completed
            ]
            return {"results": blocked, "ready_tasks": []}
        return {"ready_tasks": ready}

    def dispatch(state: AgentState):
        plan = state.get("approved_plan") or state.get("plan", {})
        current = [result for result in state.get("results", []) if result.get("turn_id") == state.get("turn_id")]
        sends = [
            Send(
                "run_sql",
                {
                    "question": state["question"],
                    "task": task,
                    "plan": plan,
                    "turn_id": state["turn_id"],
                    "conversation": state.get("conversation", []),
                    "model_name": state.get("model_name"),
                    "chat_id": state.get("chat_id", ""),
                    "trace_id": state.get("trace_id"),
                    "dependency_results": [result for result in current if result["task_id"] in task.get("depends_on", [])],
                },
            )
            for task in state.get("ready_tasks", [])
        ]
        return sends or "compose_answer"

    def run_sql(state: SQLTaskState):
        task = state["task"]
        default_guardrails = {
            "read_only": True,
            "timeout_seconds": settings.query_timeout_seconds,
            "row_limit": settings.query_row_limit,
            "truncated": False,
        }
        result = {
            "task_id": task["id"],
            "goal": task.get("goal") or "",
            "sql": "",
            "columns": [],
            "rows": [],
            "status": "failed",
            "error": None,
            "error_code": EXECUTION_ERROR,
            "corrections": 0,
            "execution_ms": 0.0,
            "chart": None,
            "explain_summary": "",
            "guardrails": default_guardrails,
        }
        try:
            outcome = sql_graph.invoke(state)
            result = {
                "task_id": task["id"],
                "goal": task.get("goal") or "",
                "sql": outcome.get("sql", ""),
                "columns": outcome.get("columns", []),
                "rows": outcome.get("rows", []),
                "status": outcome.get("status", "failed"),
                "error": outcome.get("error") or None,
                "error_code": outcome.get("error_code") or "",
                "corrections": outcome.get("corrections", 0),
                "execution_ms": outcome.get("execution_ms", 0.0),
                "retry_count": outcome.get("retry_count", 0),
                "chart": None,
                "explain_summary": summarize_explain(outcome.get("explain", [])),
                "guardrails": {**default_guardrails, "truncated": bool(outcome.get("truncated", False))},
            }
            if result["status"] == "failed" and not result["error_code"]:
                result["error_code"] = VALIDATION_ERROR
        except AgentError as error:
            logger.warning("SQL task failed: %s", error.message)
            result["error"] = error.message
            result["error_code"] = error.code
        except Exception:
            logger.exception("Unexpected SQL task failure")
            result["error"] = "The analysis task failed unexpectedly."
            result["error_code"] = EXECUTION_ERROR
        if result["status"] == "completed":
            try:
                model = language_model(state.get("model_name"))
                result["chart"] = select_chart(
                    model,
                    trace_id=state.get("trace_id"),
                    model_name=state.get("model_name"),
                    question=state["question"],
                    task=task,
                    plan=state.get("plan") or {},
                    columns=result.get("columns", []),
                    rows=result.get("rows", []),
                )
            except Exception:
                result["chart"] = {"type": "table"}
        result["task_id"] = task["id"]
        result["turn_id"] = state["turn_id"]
        return {"results": [result]}

    def answer(state: AgentState):
        results = [item for item in state.get("results", []) if item.get("turn_id") == state.get("turn_id")]
        if not results:
            return {"answer": "No analysis tasks were produced. Please try a more specific question."}
        model = language_model(state.get("model_name"))
        prompt_results = []
        for result in results:
            rows = result.get("rows", [])
            columns = result.get("columns") or (list(rows[0]) if rows else [])
            sample = mask_rows(columns, rows, settings.trace_sample_rows)
            prompt_results.append({**result, "columns": columns, "rows": [[row.get(column) for column in columns] for row in sample], "rows_total": len(rows)})
        content = json.dumps({"question": state["question"], "results": prompt_results}, default=str)
        with observation(
            "answer_composition",
            input={"question": state["question"], "task_count": len(results)},
            metadata={"model": state.get("model_name"), "turn_id": state.get("turn_id")},
            trace_id=state.get("trace_id"),
        ) as span:
            try:
                response = invoke_model(
                    model,
                    [
                        SystemMessage(content=ANSWER.format(reference_date=settings.reference_date)),
                        *_history(state.get("conversation", [])),
                        HumanMessage(content=content),
                    ],
                    trace_id=state.get("trace_id"),
                    model_name=state.get("model_name"),
                    trace_name="answer_generation",
                )
                text = response.content if isinstance(response.content, str) else str(response.content)
                span.update(output={"answer": text})
            except AgentError as error:
                text = f"The analysis completed, but the written summary could not be generated: {error.message} Review the results and query details below."
                span.update(output={"answer": text, "error_code": error.code, "fallback": True}, level="ERROR", status_message=error.message[:500])
        return {"answer": text}

    graph = StateGraph(AgentState)
    graph.add_node("plan_question", plan_question)
    graph.add_node("present_plan", present_plan)
    graph.add_node("revise_plan", revise_plan)
    graph.add_node("cancel_plan", cancel_plan)
    graph.add_node("schedule_tasks", schedule)
    graph.add_node("run_sql", run_sql)
    graph.add_node("compose_answer", answer)
    graph.add_edge(START, "plan_question")
    graph.add_edge("plan_question", "present_plan")
    graph.add_conditional_edges(
        "present_plan", after_approval, {"schedule_tasks": "schedule_tasks", "revise_plan": "revise_plan", "cancel_plan": "cancel_plan"}
    )
    graph.add_edge("revise_plan", "present_plan")
    graph.add_edge("cancel_plan", END)
    graph.add_conditional_edges("schedule_tasks", dispatch, ["run_sql", "compose_answer"])
    graph.add_edge("run_sql", "schedule_tasks")
    graph.add_edge("compose_answer", END)
    return graph.compile(checkpointer=checkpointer)
