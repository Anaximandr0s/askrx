import json

from app.reporting import (
    build_audit_markdown,
    build_report_json_text,
    build_report_markdown,
    format_plan_lines,
    plan_diff,
    trace_url,
)

RESULT = {
    "status": "complete",
    "approval_status": "approved",
    "answer": "There are 42 sales.",
    "plan": {
        "goal": "Count sales",
        "output_format": "kpi",
        "tasks": [{"id": "task_1", "goal": "Count sales", "depends_on": []}],
    },
    "plan_versions": [
        {"goal": "Count sales", "output_format": "table", "tasks": [{"id": "task_1", "goal": "Count sales", "depends_on": []}]},
        {"goal": "Count 2025 sales", "output_format": "kpi", "tasks": [{"id": "task_1", "goal": "Count 2025 sales", "depends_on": []}]},
    ],
    "feedback_history": ["Restrict to 2025"],
    "results": [
        {
            "task_id": "task_1",
            "goal": "Count 2025 sales",
            "status": "completed",
            "columns": ["sale_count"],
            "rows": [{"sale_count": 42}],
            "sql": "SELECT COUNT(*) AS sale_count FROM sales",
            "chart": {"type": "kpi"},
            "execution_ms": 12.3,
            "corrections": 0,
            "explain_summary": "Aggregates rows.",
            "guardrails": {"read_only": True, "timeout_seconds": 30, "row_limit": 1000, "truncated": True},
            "error": None,
            "error_code": "",
        }
    ],
    "trace_id": "a" * 32,
}


def test_trace_url_requires_trace_and_project_id():
    assert trace_url("abc", "https://cloud.langfuse.com/", "proj") == "https://cloud.langfuse.com/project/proj/traces/abc"
    assert trace_url("abc", "https://cloud.langfuse.com", "") == ""
    assert trace_url(None, "https://cloud.langfuse.com", "proj") == ""


def test_plan_diff_and_feedback_are_computed_from_versions():
    assert format_plan_lines(RESULT["plan_versions"][1]) == [
        "Goal: Count 2025 sales",
        "Output format: KPI card",
        "Task 1 [task_1]: Count 2025 sales",
    ]
    diff = plan_diff(RESULT["plan_versions"])
    assert "-Goal: Count sales" in diff
    assert "+Goal: Count 2025 sales" in diff


def test_json_report_contains_question_plan_sql_summary_and_trace():
    payload = json.loads(build_report_json_text("How many sales?", RESULT, "https://trace.example/abc"))
    assert payload["question"] == "How many sales?"
    assert payload["plan"]["goal"] == "Count sales"
    assert payload["results_summary"][0]["row_count"] == 1
    assert payload["results"][0]["sql"].startswith("SELECT COUNT")
    assert payload["results"][0]["guardrails"]["truncated"] is True
    assert payload["trace_url"] == "https://trace.example/abc"
    assert payload["feedback_history"] == ["Restrict to 2025"]


def test_markdown_report_contains_required_sections_and_trace_link():
    markdown = build_report_markdown("How many sales?", RESULT, "https://trace.example/abc")
    assert "**Question:** How many sales?" in markdown
    assert "## Plan" in markdown
    assert "```sql" in markdown
    assert "**Rows:** 1" in markdown
    assert "**Execution plan:** Aggregates rows." in markdown
    assert "[View execution trace in Langfuse](https://trace.example/abc)" in markdown
    assert "Restrict to 2025" in markdown


def test_audit_markdown_lists_events():
    markdown = build_audit_markdown(
        "Demo chat",
        [
            {"created_at": "2026-12-23T10:00:00", "event_type": "plan_approved", "detail": "Approved plan"},
            {"created_at": "2026-12-23T10:01:00", "event_type": "policy_blocked", "detail": "Blocked | query"},
        ],
    )
    assert "# Audit timeline — Demo chat" in markdown
    assert "plan_approved" in markdown
    assert "Blocked \\| query" in markdown
