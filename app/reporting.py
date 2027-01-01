import difflib
import json

FORMAT_LABELS = {
    "table": "Table",
    "line": "Line chart",
    "bar": "Bar chart",
    "horizontal_bar": "Horizontal bar chart",
    "pie": "Pie chart",
    "scatter": "Scatter plot",
    "kpi": "KPI card",
}


def format_plan_lines(plan: dict) -> list[str]:
    plan = plan or {}
    lines = []
    if plan.get("goal"):
        lines.append(f"Goal: {plan['goal']}")
    if plan.get("output_format"):
        lines.append(f"Output format: {FORMAT_LABELS.get(plan['output_format'], plan['output_format'])}")
    for index, task in enumerate(plan.get("tasks") or [], start=1):
        dependencies = ", ".join(task.get("depends_on") or [])
        suffix = f" (depends on {dependencies})" if dependencies else ""
        lines.append(f"Task {index} [{task.get('id', '')}]: {task.get('goal') or 'Analysis task'}{suffix}")
    return lines


def plan_diff(versions: list[dict]) -> str:
    if len(versions) < 2:
        return ""
    before = format_plan_lines(versions[-2])
    after = format_plan_lines(versions[-1])
    lines = list(
        difflib.unified_diff(
            before,
            after,
            fromfile=f"Version {len(versions) - 1}",
            tofile=f"Version {len(versions)}",
            lineterm="",
        )
    )
    return "\n".join(lines) if lines else "No changes between the last two plan versions."


def trace_url(trace_id: str | None, host: str, project_id: str | None) -> str:
    if not trace_id or not project_id:
        return ""
    return f"{host.rstrip('/')}/project/{project_id}/traces/{trace_id}"


def _task_summary(task: dict) -> dict:
    return {
        "task_id": task.get("task_id", ""),
        "goal": task.get("goal") or "",
        "status": task.get("status", "unknown"),
        "row_count": len(task.get("rows") or []),
        "columns": task.get("columns") or [],
        "error": task.get("error"),
        "error_code": task.get("error_code") or "",
    }


def build_report_json(question: str, result: dict, url: str = "") -> dict:
    tasks = result.get("results") or []
    return {
        "question": question,
        "status": result.get("status"),
        "approval_status": result.get("approval_status"),
        "answer": result.get("answer", ""),
        "plan": result.get("plan") or {},
        "plan_versions": result.get("plan_versions") or [],
        "feedback_history": result.get("feedback_history") or [],
        "results_summary": [_task_summary(task) for task in tasks],
        "results": [
            {
                **_task_summary(task),
                "sql": task.get("sql") or "",
                "rows": task.get("rows") or [],
                "chart": task.get("chart"),
                "execution_ms": task.get("execution_ms"),
                "corrections": task.get("corrections"),
                "explain_summary": task.get("explain_summary") or "",
                "guardrails": task.get("guardrails") or {},
            }
            for task in tasks
        ],
        "trace_id": result.get("trace_id"),
        "trace_url": url or None,
    }


def build_report_json_text(question: str, result: dict, url: str = "") -> str:
    return json.dumps(build_report_json(question, result, url), indent=2, ensure_ascii=False, default=str) + "\n"


def _markdown_cell(value) -> str:
    if value is None:
        return ""
    return str(value).replace("|", "\\|").replace("\n", " ")


def _markdown_preview(columns: list[str], rows: list[dict], limit: int = 5) -> list[str]:
    if not columns or not rows:
        return []
    lines = [
        "| " + " | ".join(_markdown_cell(column) for column in columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    for row in rows[:limit]:
        lines.append("| " + " | ".join(_markdown_cell(row.get(column)) for column in columns) + " |")
    if len(rows) > limit:
        lines.append("")
        lines.append(f"Showing the first {limit} of {len(rows):,} rows; see the JSON export or CSV for the full data.")
    return lines


def build_report_markdown(question: str, result: dict, url: str = "") -> str:
    lines = [
        "# Pharmacy analysis report",
        "",
        f"**Question:** {question}",
        f"**Status:** {result.get('status', 'unknown')}",
        "",
        "## Plan",
        "",
    ]
    plan = result.get("plan") or {}
    plan_lines = format_plan_lines(plan)
    lines.extend(f"- {line}" for line in plan_lines) if plan_lines else lines.append("No plan recorded.")
    feedback = result.get("feedback_history") or []
    if feedback:
        lines.extend(["", "### Feedback history", ""])
        lines.extend(f"- {item}" for item in feedback)
    lines.extend(["", "## Queries and results", ""])
    tasks = result.get("results") or []
    if not tasks:
        lines.append("No query results recorded.")
    for index, task in enumerate(tasks, start=1):
        summary = _task_summary(task)
        lines.extend(
            [
                f"### Task {index}: {task.get('task_id', '')}",
                "",
                f"**Status:** {summary['status']}",
                f"**Goal:** {summary['goal'] or '—'}",
                f"**Rows:** {summary['row_count']:,}",
                f"**Columns:** {', '.join(summary['columns']) or '—'}",
            ]
        )
        if task.get("error"):
            lines.append(f"**Error ({task.get('error_code') or 'error'}):** {task['error']}")
        if task.get("explain_summary"):
            lines.append(f"**Execution plan:** {task['explain_summary']}")
        lines.extend(["", "```sql", task.get("sql") or "-- No query was produced.", "```", ""])
        preview = _markdown_preview(task.get("columns") or [], task.get("rows") or [])
        if preview:
            lines.extend(preview)
            lines.append("")
    lines.extend(["## Trace", ""])
    trace_id = result.get("trace_id")
    if url:
        lines.append(f"[View execution trace in Langfuse]({url})")
    elif trace_id:
        lines.append(f"Langfuse trace ID: `{trace_id}`")
    else:
        lines.append("No trace recorded.")
    lines.append("")
    return "\n".join(lines)


def build_audit_markdown(chat_title: str, events: list[dict]) -> str:
    lines = [
        f"# Audit timeline — {chat_title}",
        "",
        "| Time | Event | Detail |",
        "| --- | --- | --- |",
    ]
    for event in events:
        lines.append(
            "| "
            + " | ".join(
                _markdown_cell(value)
                for value in (
                    event.get("created_at", ""),
                    event.get("event_type", ""),
                    event.get("detail", ""),
                )
            )
            + " |"
        )
    if not events:
        lines.append("| — | — | No audit events recorded. |")
    lines.append("")
    return "\n".join(lines)
