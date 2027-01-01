import logging
import threading
import time
import uuid
from contextlib import ExitStack, asynccontextmanager, contextmanager
from typing import Any

import psycopg2
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from groq import Groq
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from psycopg2.extras import Json

from app.agent import build_agent, plan_approval_payload
from app.config import settings
from app.database import execute_query
from app.errors import (
    EXECUTION_ERROR,
    NETWORK_ERROR,
    STALE_PLAN,
    VALIDATION_ERROR,
    AgentError,
    error_body,
)
from app.logging_safety import sanitize_log_value
from app.models import ChatCreate, ChatMessageRequest, ChatUpdate, PlanAction
from app.overview import normalize_overview, overview_query
from app.policy import detect_policy_request
from app.rag import index_assets
from app.tracing import flush_tracing, sanitize, shutdown_tracing, trace_id_for, trace_run

logger = logging.getLogger(__name__)
_model_cache: dict[str, Any] = {"until": 0.0, "models": [], "source": "fallback"}
_model_lock = threading.Lock()
_active_chats: set[str] = set()
_active_lock = threading.Lock()


@contextmanager
def _chat_guard(chat_id: str):
    with _active_lock:
        if chat_id in _active_chats:
            raise HTTPException(status_code=409, detail="An analysis is already running for this chat. Wait for it to finish.")
        _active_chats.add(chat_id)
    try:
        yield
    finally:
        with _active_lock:
            _active_chats.discard(chat_id)


def _chat_is_active(chat_id: str) -> bool:
    with _active_lock:
        return chat_id in _active_chats


@contextmanager
def _connect_chat():
    connection = psycopg2.connect(settings.chat_database_url, connect_timeout=5)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _init_chat_db():
    with _connect_chat() as connection, connection.cursor() as cursor:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                id UUID PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            CREATE TABLE IF NOT EXISTS chat_messages (
                id BIGSERIAL PRIMARY KEY,
                chat_id UUID NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                role TEXT NOT NULL CHECK (role IN ('user','assistant')),
                content TEXT NOT NULL,
                result_json JSONB,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            CREATE INDEX IF NOT EXISTS ix_chat_messages_chat ON chat_messages(chat_id, id);
            CREATE TABLE IF NOT EXISTS audit_events (
                id BIGSERIAL PRIMARY KEY,
                chat_id UUID NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                event_type TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                metadata JSONB,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            CREATE INDEX IF NOT EXISTS ix_audit_events_chat ON audit_events(chat_id, id);
        """)


def _message_history(chat_id: str, before_id: int | None = None) -> list[dict[str, str]]:
    with _connect_chat() as connection, connection.cursor() as cursor:
        if before_id is None:
            cursor.execute("SELECT role, content FROM chat_messages WHERE chat_id=%s ORDER BY id DESC LIMIT 12", (chat_id,))
        else:
            cursor.execute("SELECT role, content FROM chat_messages WHERE chat_id=%s AND id<%s ORDER BY id DESC LIMIT 12", (chat_id, before_id))
        return [{"role": role, "content": content} for role, content in reversed(cursor.fetchall())]


def _save_message(chat_id: str, role: str, content: str, result: dict | None = None):
    with _connect_chat() as connection, connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO chat_messages (chat_id,role,content,result_json) VALUES (%s,%s,%s,%s) RETURNING id",
            (chat_id, role, content, Json(result) if result is not None else None),
        )
        message_id = cursor.fetchone()[0]
        cursor.execute(
            "UPDATE chats SET title=CASE WHEN title='New analysis' AND %s='user' THEN left(%s,48) ELSE title END, updated_at=now() WHERE id=%s",
            (role, content, chat_id),
        )
        return message_id


def _delete_message(message_id: int):
    try:
        with _connect_chat() as connection, connection.cursor() as cursor:
            cursor.execute("DELETE FROM chat_messages WHERE id=%s", (message_id,))
    except Exception:
        logger.exception("Could not remove unsaved user message %s", sanitize_log_value(message_id))


def _update_latest_pending(chat_id: str, updates: dict):
    with _connect_chat() as connection, connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE chat_messages SET result_json = COALESCE(result_json, '{}'::jsonb) || %s::jsonb
            WHERE id = (
                SELECT id FROM chat_messages
                WHERE chat_id=%s AND role='assistant' AND result_json->>'status'='awaiting_approval'
                ORDER BY id DESC LIMIT 1
            )
            """,
            (Json(updates), chat_id),
        )


def _log_audit_event(chat_id: str, event_type: str, detail: str = "", metadata: dict | None = None):
    with _connect_chat() as connection, connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO audit_events (chat_id, event_type, detail, metadata) VALUES (%s, %s, %s, %s)",
            (chat_id, event_type, detail[:1000], Json(metadata) if metadata else None),
        )


def _audit_events(chat_id: str) -> list[dict]:
    with _connect_chat() as connection, connection.cursor() as cursor:
        cursor.execute(
            "SELECT id, event_type, detail, metadata, created_at FROM audit_events WHERE chat_id=%s ORDER BY id",
            (chat_id,),
        )
        return [
            {
                "id": event_id,
                "event_type": event_type,
                "detail": detail,
                "metadata": metadata,
                "created_at": created.isoformat(),
            }
            for event_id, event_type, detail, metadata, created in cursor.fetchall()
        ]


def _log_policy_blocks(chat_id: str, results: list[dict]):
    for task in results:
        if task.get("error_code") != "policy_blocked":
            continue
        _log_audit_event(
            chat_id,
            "policy_blocked",
            task.get("error") or "Query blocked by the compliance policy.",
            {"task_id": task.get("task_id"), "sql": task.get("sql") or "", "error_code": "policy_blocked"},
        )


def _resolve_pending_plan(chat_id: str, action: str, feedback: str):
    _update_latest_pending(chat_id, {"status": "resolved", "decision": action, "decision_feedback": feedback, "error_code": "", "error": ""})


def _fail_pending_plan(chat_id: str, action: str, feedback: str, code: str, message: str):
    _update_latest_pending(chat_id, {"status": "failed", "decision": action, "decision_feedback": feedback, "error_code": code, "error": message})


def _reconcile_stale_plans(chat_id: str):
    with _connect_chat() as connection, connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE chat_messages SET result_json = COALESCE(result_json, '{}'::jsonb) || %s::jsonb
            WHERE chat_id=%s AND role='assistant' AND result_json->>'status'='awaiting_approval'
            """,
            (
                Json(
                    {
                        "status": "stale",
                        "decision": "stale",
                        "error_code": STALE_PLAN,
                        "error": "This plan is no longer active. Dismiss it or ask a new question.",
                    }
                ),
                chat_id,
            ),
        )


def _dismiss_plan_messages(chat_id: str):
    with _connect_chat() as connection, connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE chat_messages SET result_json = COALESCE(result_json, '{}'::jsonb) || %s::jsonb
            WHERE chat_id=%s AND role='assistant' AND result_json->>'status' IN ('awaiting_approval', 'stale')
            """,
            (Json({"status": "resolved", "decision": "dismissed", "decision_feedback": "", "error_code": "", "error": ""}), chat_id),
        )


def _configured_models() -> list[dict[str, Any]]:
    return [
        {
            "id": model,
            "name": model,
            "context_window": None,
            "configured": True,
            "default": model == settings.llm_model,
            "available": None,
        }
        for model in settings.groq_models
    ]


def _supported_models(validate: bool = True) -> list[dict[str, Any]]:
    models = _configured_models()
    if not validate or not settings.llm_api_key:
        return models
    now = time.monotonic()
    with _model_lock:
        if _model_cache["until"] > now:
            return _model_cache["models"]
        try:
            client = Groq(api_key=settings.llm_api_key, timeout=5.0, max_retries=0)
            remote_ids = {model.id for model in client.models.list().data if getattr(model, "active", True) is not False}
            for model in models:
                model["available"] = model["id"] in remote_ids
            _model_cache.update(until=now + 600, models=models, source="remote")
        except Exception as error:
            logger.warning("Groq model discovery failed, using configured allowlist: %s", sanitize_log_value(error))
            _model_cache.update(until=now + 30, models=models, source="fallback")
        return _model_cache["models"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    _init_chat_db()
    index_assets()
    with ExitStack() as stack:
        checkpointer = stack.enter_context(PostgresSaver.from_conn_string(settings.chat_database_url))
        checkpointer.setup()
        app.state.agent = build_agent(checkpointer)
        try:
            yield
        finally:
            shutdown_tracing()


app = FastAPI(
    title="AskRx",
    description="Human-in-the-loop, governed Text-to-SQL analytics for pharmacy networks.",
    version="1.0.1",
    lifespan=lifespan,
)


@app.exception_handler(AgentError)
async def agent_error_handler(request: Request, error: AgentError):
    return JSONResponse(status_code=error.status_code, content=error_body(error.code, error.message))


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, error: RequestValidationError):
    message = "The request payload is invalid."
    return JSONResponse(status_code=422, content=error_body(VALIDATION_ERROR, message))


@app.exception_handler(psycopg2.Error)
async def database_error_handler(request: Request, error: psycopg2.Error):
    logger.exception("Database error on %s", request.url.path)
    return JSONResponse(status_code=503, content=error_body(EXECUTION_ERROR, "The database is unavailable right now. Try again."))


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/config")
def public_config():
    return {
        "query_timeout_seconds": settings.query_timeout_seconds,
        "query_row_limit": settings.query_row_limit,
        "chart_row_limit": settings.chart_row_limit,
        "max_retries": settings.max_retries,
        "reference_date": settings.reference_date,
        "langfuse_host": settings.langfuse_host,
        "langfuse_project_id": settings.langfuse_project_id,
    }


@app.get("/models")
def list_models():
    return {"models": _supported_models(validate=True), "source": _model_cache["source"]}


@app.get("/overview")
def home_overview():
    _, rows = execute_query(overview_query(settings.reference_date))
    if not rows:
        return normalize_overview({}, settings.reference_date)
    return normalize_overview(rows[0], settings.reference_date)


@app.post("/chats", status_code=201)
def create_chat(request: ChatCreate):
    chat_id = str(uuid.uuid4())
    title = request.title.strip()[:120] or "New analysis"
    with _connect_chat() as connection, connection.cursor() as cursor:
        cursor.execute("INSERT INTO chats (id,title) VALUES (%s,%s)", (chat_id, title))
    return {"id": chat_id, "title": title}


@app.get("/chats")
def list_chats():
    with _connect_chat() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT id,title,updated_at FROM chats ORDER BY updated_at DESC LIMIT 100")
        return {"chats": [{"id": str(i), "title": title, "updated_at": updated.isoformat()} for i, title, updated in cursor.fetchall()]}


@app.patch("/chats/{chat_id}")
def rename_chat(chat_id: str, request: ChatUpdate):
    _validate_chat_id(chat_id)
    with _connect_chat() as connection, connection.cursor() as cursor:
        cursor.execute("UPDATE chats SET title=%s, updated_at=now() WHERE id=%s RETURNING id, title", (request.title, chat_id))
        row = cursor.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Chat not found")
    return {"id": str(row[0]), "title": row[1]}


@app.delete("/chats/{chat_id}")
def delete_chat(chat_id: str):
    _validate_chat_id(chat_id)
    try:
        app.state.agent.checkpointer.delete_thread(chat_id)
    except Exception:
        logger.exception("Could not delete checkpoint thread for chat %s", sanitize_log_value(chat_id))
    with _connect_chat() as connection, connection.cursor() as cursor:
        cursor.execute("DELETE FROM chats WHERE id=%s RETURNING id", (chat_id,))
        row = cursor.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Chat not found")
    return {"deleted": True, "id": chat_id}


def _validate_chat_id(chat_id: str):
    try:
        uuid.UUID(chat_id)
    except ValueError as error:
        raise AgentError(VALIDATION_ERROR, "chat_id must be a UUID.", 422) from error


def _has_pending(snapshot) -> bool:
    return any(getattr(task, "interrupts", ()) for task in (getattr(snapshot, "tasks", ()) or ()))


def _thread_config(chat_id: str) -> dict:
    return {"configurable": {"thread_id": chat_id}}


def _chat_exists(chat_id: str) -> bool:
    with _connect_chat() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM chats WHERE id=%s", (chat_id,))
        return cursor.fetchone() is not None


@app.get("/chats/{chat_id}")
def get_chat(chat_id: str):
    _validate_chat_id(chat_id)
    with _connect_chat() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT title FROM chats WHERE id=%s", (chat_id,))
        row = cursor.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Chat not found")
    pending = None
    state_checked = False
    try:
        snapshot = app.state.agent.get_state(_thread_config(chat_id))
        state_checked = True
        if _has_pending(snapshot):
            pending = plan_approval_payload(snapshot.values or {})
    except Exception:
        logger.exception("Could not read checkpoint state for chat %s", sanitize_log_value(chat_id))
    if state_checked and pending is None and not _chat_is_active(chat_id):
        _reconcile_stale_plans(chat_id)
    with _connect_chat() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT id,role,content,result_json,created_at FROM chat_messages WHERE chat_id=%s ORDER BY id", (chat_id,))
        messages = [
            {"id": mid, "role": role, "content": content, "result": result, "created_at": created.isoformat()}
            for mid, role, content, result, created in cursor.fetchall()
        ]
    has_stale_plan = pending is None and any((message.get("result") or {}).get("status") == "stale" for message in messages)
    return {
        "id": chat_id,
        "title": row[0],
        "messages": messages,
        "pending_plan": pending,
        "has_stale_plan": has_stale_plan,
        "audit_events": _audit_events(chat_id),
    }


def _complete(graph_state: dict, chat_id: str, turn_id: str, trace_id: str):
    results = [result for result in graph_state.get("results", []) if result.get("turn_id") == turn_id]
    status = "cancelled" if graph_state.get("approval_status") == "cancelled" else "complete"
    failed_codes = [result.get("error_code") for result in results if result.get("error_code")]
    error_code = failed_codes[0] if failed_codes and not any(result.get("status") == "completed" for result in results) else None
    payload = {
        "status": status,
        "answer": graph_state.get("answer", ""),
        "plan": graph_state.get("approved_plan") or graph_state.get("plan", {}),
        "plan_versions": graph_state.get("plan_versions", []),
        "approval_status": graph_state.get("approval_status", "approved"),
        "feedback_history": graph_state.get("feedback_history", []),
        "results": results,
        "error_code": error_code,
        "trace_id": trace_id,
    }
    _save_message(chat_id, "assistant", payload["answer"], payload)
    return payload


def _save_pending_plan(chat_id: str, graph_state: dict) -> dict:
    payload = plan_approval_payload(graph_state)
    _save_message(chat_id, "assistant", payload["summary"], payload)
    return payload


def _blocked_payload(turn_id: str, trace_id: str, message: str) -> dict:
    return {
        "status": "blocked",
        "answer": "This request asks for restricted data, so I cannot run it.",
        "plan": {},
        "plan_versions": [],
        "approval_status": "blocked",
        "feedback_history": [],
        "results": [
            {
                "task_id": "policy_check",
                "goal": "Compliance policy check",
                "turn_id": turn_id,
                "sql": "",
                "columns": [],
                "rows": [],
                "status": "failed",
                "error": message,
                "error_code": "policy_blocked",
                "corrections": 0,
                "execution_ms": 0.0,
                "chart": None,
                "explain_summary": "",
                "guardrails": {
                    "read_only": True,
                    "timeout_seconds": settings.query_timeout_seconds,
                    "row_limit": settings.query_row_limit,
                    "truncated": False,
                },
            }
        ],
        "error_code": "policy_blocked",
        "trace_id": trace_id,
    }


def _update_root(root, payload: dict):
    if root is None:
        return
    try:
        root.update(output=sanitize(payload))
    except Exception:
        logger.exception("Could not update trace root output")


@app.post("/chats/{chat_id}/messages")
def send_message(chat_id: str, request: ChatMessageRequest):
    _validate_chat_id(chat_id)
    if not _chat_exists(chat_id):
        raise HTTPException(status_code=404, detail="Chat not found")
    content = request.content.strip()
    if not content:
        raise AgentError(VALIDATION_ERROR, "Question cannot be blank.", 422)
    if not settings.llm_api_key:
        raise AgentError(NETWORK_ERROR, "Set GROQ_API_KEY in the backend environment to use the agent.", 503)
    with _chat_guard(chat_id):
        config = _thread_config(chat_id)
        try:
            snapshot = app.state.agent.get_state(config)
        except Exception as error:
            logger.exception("Could not read checkpoint state for chat %s", sanitize_log_value(chat_id))
            raise AgentError(EXECUTION_ERROR, "Could not load the chat state. Try again.", 503) from error
        if _has_pending(snapshot):
            raise HTTPException(
                status_code=409, detail="The current plan is awaiting your approval. Approve, revise, cancel or dismiss it before asking a new question."
            )
        model_name = request.model or settings.llm_model
        if model_name not in settings.groq_models:
            raise AgentError(VALIDATION_ERROR, f"Model {model_name} is not in the configured allowlist.", 422)
        current_id = _save_message(chat_id, "user", content)
        conversation = _message_history(chat_id, current_id)
        turn_id = str(uuid.uuid4())
        trace_id = trace_id_for(turn_id)
        try:
            with trace_run(
                trace_id=trace_id, session_id=chat_id, question=content, turn_id=turn_id, model_name=model_name, metadata={"endpoint": "messages"}
            ) as root:
                blocked_message = detect_policy_request(content)
                if blocked_message:
                    payload = _blocked_payload(turn_id, trace_id, blocked_message)
                    _save_message(chat_id, "assistant", payload["answer"], payload)
                    _log_audit_event(chat_id, "policy_blocked", blocked_message, {"stage": "preflight", "error_code": "policy_blocked"})
                    _update_root(root, {"status": "policy_blocked", "error_code": "policy_blocked", "message": blocked_message})
                    return payload
                app.state.agent.invoke(
                    {
                        "question": content,
                        "conversation": conversation,
                        "model_name": model_name,
                        "turn_id": turn_id,
                        "chat_id": chat_id,
                        "trace_id": trace_id,
                    },
                    config=config,
                )
                state = app.state.agent.get_state(config)
                values = state.values or {}
                if _has_pending(state):
                    payload = _save_pending_plan(chat_id, values)
                    payload["trace_id"] = trace_id
                    _update_root(root, {"status": "awaiting_approval", "plan": payload.get("plan")})
                    return payload
                payload = _complete(values, chat_id, turn_id, trace_id)
                _update_root(
                    root,
                    {
                        "status": payload.get("status"),
                        "approval_status": payload.get("approval_status"),
                        "answer": payload.get("answer", "")[:4000],
                        "results": [
                            {"task_id": item.get("task_id"), "status": item.get("status"), "row_count": len(item.get("rows", [])), "chart": item.get("chart")}
                            for item in payload.get("results", [])
                        ],
                    },
                )
                return payload
        except HTTPException:
            _delete_message(current_id)
            raise
        except AgentError as error:
            _delete_message(current_id)
            logger.warning("Agent run failed for chat %s: %s", sanitize_log_value(chat_id), sanitize_log_value(error.message))
            raise
        except Exception as error:
            _delete_message(current_id)
            logger.exception("Unexpected agent failure for chat %s", sanitize_log_value(chat_id))
            raise AgentError(EXECUTION_ERROR, "The analysis failed unexpectedly. Please try again.", 502) from error
        finally:
            flush_tracing()


@app.post("/chats/{chat_id}/plan")
def plan_action(chat_id: str, request: PlanAction):
    _validate_chat_id(chat_id)
    if not _chat_exists(chat_id):
        raise HTTPException(status_code=404, detail="Chat not found")
    if not settings.llm_api_key:
        raise AgentError(NETWORK_ERROR, "Set GROQ_API_KEY in the backend environment to use the agent.", 503)
    with _chat_guard(chat_id):
        config = _thread_config(chat_id)
        try:
            snapshot = app.state.agent.get_state(config)
        except Exception as error:
            logger.exception("Could not read checkpoint state for chat %s", sanitize_log_value(chat_id))
            raise AgentError(EXECUTION_ERROR, "Could not load the chat state. Try again.", 503) from error
        if not _has_pending(snapshot):
            raise HTTPException(status_code=409, detail="There is no plan awaiting approval for this chat.")
        values = snapshot.values or {}
        turn_id = values.get("turn_id") or str(uuid.uuid4())
        trace_id = values.get("trace_id") or trace_id_for(turn_id)
        decision = {"action": request.action, "feedback": request.feedback}
        try:
            with trace_run(
                trace_id=trace_id,
                session_id=chat_id,
                question=values.get("question", ""),
                turn_id=turn_id,
                model_name=values.get("model_name"),
                metadata={"endpoint": "plan", "action": request.action},
            ) as root:
                app.state.agent.invoke(Command(resume=decision), config=config)
                _resolve_pending_plan(chat_id, request.action, request.feedback)
                state = app.state.agent.get_state(config)
                updated = state.values or {}
                current_plan = updated.get("plan") or {}
                if request.action == "approve":
                    _log_audit_event(chat_id, "plan_approved", f"Approved plan: {current_plan.get('goal', '')}", {"plan_version": updated.get("plan_version")})
                elif request.action == "cancel":
                    _log_audit_event(chat_id, "plan_cancelled", "Plan cancelled before execution.", {"plan_version": updated.get("plan_version")})
                else:
                    _log_audit_event(
                        chat_id,
                        "plan_revised",
                        f"Requested changes: {request.feedback}",
                        {"plan_version": updated.get("plan_version"), "feedback": request.feedback, "goal": current_plan.get("goal", "")},
                    )
                if _has_pending(state):
                    payload = _save_pending_plan(chat_id, updated)
                    payload["trace_id"] = trace_id
                    _update_root(root, {"status": "awaiting_approval", "decision": request.action, "feedback": request.feedback, "plan": payload.get("plan")})
                    return payload
                payload = _complete(updated, chat_id, turn_id, trace_id)
                _log_policy_blocks(chat_id, payload.get("results") or [])
                _update_root(
                    root,
                    {
                        "status": payload.get("status"),
                        "decision": request.action,
                        "feedback": request.feedback or "",
                        "approval_status": payload.get("approval_status"),
                        "answer": payload.get("answer", "")[:4000],
                        "results": [
                            {"task_id": item.get("task_id"), "status": item.get("status"), "row_count": len(item.get("rows", [])), "chart": item.get("chart")}
                            for item in payload.get("results", [])
                        ],
                    },
                )
                return payload
        except HTTPException as error:
            _fail_pending_plan(chat_id, request.action, request.feedback, VALIDATION_ERROR, str(error.detail))
            raise
        except AgentError as error:
            _fail_pending_plan(chat_id, request.action, request.feedback, error.code, error.message)
            logger.warning("Plan action failed for chat %s: %s", sanitize_log_value(chat_id), sanitize_log_value(error.message))
            raise
        except Exception as error:
            _fail_pending_plan(chat_id, request.action, request.feedback, EXECUTION_ERROR, "The plan update failed unexpectedly. Please try again.")
            logger.exception("Unexpected plan action failure for chat %s", sanitize_log_value(chat_id))
            raise AgentError(EXECUTION_ERROR, "The plan update failed unexpectedly. Please try again.", 502) from error
        finally:
            flush_tracing()


@app.post("/chats/{chat_id}/unlock")
def unlock_chat(chat_id: str):
    _validate_chat_id(chat_id)
    if not _chat_exists(chat_id):
        raise HTTPException(status_code=404, detail="Chat not found")
    with _chat_guard(chat_id):
        config = _thread_config(chat_id)
        had_pending = False
        try:
            snapshot = app.state.agent.get_state(config)
            had_pending = _has_pending(snapshot)
            if had_pending:
                app.state.agent.invoke(Command(resume={"action": "cancel", "feedback": ""}), config=config)
        except Exception:
            logger.exception("Could not clear pending checkpoint for chat %s", sanitize_log_value(chat_id))
        _dismiss_plan_messages(chat_id)
        if had_pending:
            _log_audit_event(
                chat_id, "plan_dismissed", "Pending plan dismissed or chat unlocked.", {"plan_version": (snapshot.values or {}).get("plan_version")}
            )
    return get_chat(chat_id)
