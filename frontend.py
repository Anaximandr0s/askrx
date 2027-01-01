import html
import os

import altair as alt
import pandas as pd
import requests
import streamlit as st

from app.reporting import (
    build_audit_markdown,
    build_report_json_text,
    build_report_markdown,
    plan_diff,
    trace_url,
)

API_URL = os.getenv("BACKEND_URL", "http://localhost:8000").rstrip("/")
# shortcut: fixed request timeout; raise it if a slow model needs longer multi-task runs.
TIMEOUT = int(os.getenv("REQUEST_TIMEOUT_SECONDS", "300"))
VIEW_LABELS = {
    "table": "Table",
    "line": "Line",
    "bar": "Bar",
    "horizontal_bar": "Horizontal bar",
    "pie": "Pie",
    "scatter": "Scatter",
    "kpi": "KPI card",
}
CURATED_TEMPLATES = {
    "Sales": [
        "Which respiratory medicines sold most last winter?",
        "Compare monthly sales by branch in 2025",
        "What was total sales revenue by month?",
    ],
    "Inventory": [
        "Show stock expiring in the next 90 days",
        "Which medicines are below reorder level?",
        "Which branches have the most active inventory?",
    ],
    "Prescriptions": [
        "How many prescriptions are in each status?",
        "Compare prescription and over-the-counter revenue.",
    ],
    "Insurance": [
        "What share of sales was covered by insurance last quarter?",
        "How much was paid by insurance?",
    ],
    "Returns": [
        "What is the monthly return rate by sale count?",
        "Which medicines are returned most often?",
    ],
}
ERROR_COPY = {
    "policy_blocked": (
        "Compliance Guard",
        "This request was stopped before any restricted data could be accessed.",
        "warning",
        False,
    ),
    "rate_limited": (
        "Rate limited",
        "The language model is receiving too many requests. Wait a moment and try again.",
        "warning",
        True,
    ),
    "model_refused": (
        "Model refused",
        "The language model declined to produce a plan for this request. Try rephrasing the question.",
        "info",
        False,
    ),
    "validation_error": (
        "Invalid model response",
        "The model returned data that could not be validated. Retry, or rephrase the question if it repeats.",
        "warning",
        True,
    ),
    "execution_error": (
        "Analysis failed",
        "The analysis could not be completed. Review the query details, then retry the question.",
        "error",
        True,
    ),
    "network_error": (
        "Service unavailable",
        "The analytics service could not be reached or timed out. Check connectivity, then retry.",
        "error",
        True,
    ),
    "stale_plan": (
        "Stale plan",
        "This plan is no longer active. Unlock the chat before asking another question.",
        "warning",
        False,
    ),
}
RETRYABLE_TASK_ERRORS = {"rate_limited", "validation_error", "execution_error", "network_error"}


class ApiError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def theme_tokens(theme: str) -> dict:
    dark = theme == "Dark"
    return {
        "bg": "#17221d" if dark else "#f5f7f3",
        "surface": "#202e27" if dark else "#ffffff",
        "surface_alt": "#293931" if dark else "#eaf0e9",
        "text": "#edf3ee" if dark else "#20342a",
        "muted": "#a6b5aa" if dark else "#627268",
        "border": "#3c5145" if dark else "#d8e1d8",
        "accent": "#8ac39b" if dark else "#356d4c",
        "accent_text": "#14251b" if dark else "#ffffff",
        "warning": "#e6c47c" if dark else "#80631c",
        "guard_bg": "rgba(138, 195, 155, 0.12)" if dark else "rgba(53, 109, 76, 0.08)",
        "chart_colors": (
            ["#8ac39b", "#b1ce83", "#e6c47c", "#8bb3dd", "#d3a0bd", "#b8c0a7", "#e6a08c", "#7fc9c4"]
            if dark
            else ["#356d4c", "#7c9a5a", "#c08a3e", "#547aa5", "#9b5d77", "#6b705c", "#b5654f", "#3f8f8a"]
        ),
    }


def apply_theme(theme: str, presentation_mode: bool = False):
    tokens = theme_tokens(theme)
    max_width = "1380px" if presentation_mode else "930px"
    presentation_css = (
        """
    [data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="collapsedControl"] { display:none !important; }
        """
        if presentation_mode
        else ""
    )
    st.markdown(
        f"""
    <style>
    @import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500&display=swap');
    :root {{ --askrx-bg:{tokens["bg"]}; --askrx-surface:{tokens["surface"]}; --askrx-alt:{tokens["surface_alt"]}; --askrx-text:{tokens["text"]}; --askrx-muted:{tokens["muted"]}; --askrx-border:{tokens["border"]}; --askrx-accent:{tokens["accent"]}; --askrx-accent-text:{tokens["accent_text"]}; --askrx-warning:{tokens["warning"]}; --askrx-guard-bg:{tokens["guard_bg"]}; }}
    html, body, [class*="css"] {{ font-family:'DM Sans', sans-serif; }}
    .stApp {{ background:var(--askrx-bg); color:var(--askrx-text); }}
    [data-testid="stBottom"] > div {{ background:var(--askrx-bg); }}
    [data-testid="stHeader"] {{ background:transparent; }}
    [data-testid="stSidebar"] {{ background:var(--askrx-surface); border-right:1px solid var(--askrx-border); }}
    [data-testid="stSidebar"] > div {{ padding-top:1.4rem; }}
    .block-container {{ max-width:{max_width}; padding-top:2.2rem; padding-bottom:5rem; }}
    h1,h2,h3,h4,h5,h6,p,label,h1 *,h2 *,h3 *,h4 *,h5 *,h6 *,p *,label * {{ color:var(--askrx-text); }}
    [data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] * {{ color:var(--askrx-muted); opacity:1; }}
    h1 {{ letter-spacing:-.045em; font-weight:600; }}
    [data-testid="stChatMessage"] {{ background:var(--askrx-surface); border:1px solid var(--askrx-border); border-radius:12px; padding:1rem 1.15rem; }}
    [data-testid="stChatInput"] {{ background:var(--askrx-surface); border:1px solid var(--askrx-border); border-radius:12px; }}
    [data-testid="stChatInput"] > div {{ background:var(--askrx-surface); border-color:var(--askrx-border); color:var(--askrx-text); }}
    [data-testid="stChatInput"] textarea {{ color:var(--askrx-text); background:var(--askrx-surface); }}
    [data-testid="stChatInput"] textarea::placeholder {{ color:var(--askrx-muted); }}
    [data-baseweb="select"] > div {{ color:var(--askrx-text); background:var(--askrx-surface); border-color:var(--askrx-border); }}
    [data-baseweb="select"] input, [data-baseweb="select"] span {{ color:var(--askrx-text); }}
    [data-testid="stSelectbox"] [role="group"] {{ color:var(--askrx-text); background:var(--askrx-surface); border-color:var(--askrx-border); }}
    [data-testid="stSelectbox"] input, [data-testid="stSelectbox"] button {{ color:var(--askrx-text); }}
    [role="listbox"] {{ color:var(--askrx-text); background:var(--askrx-surface); border:1px solid var(--askrx-border); }}
    [role="option"] {{ color:var(--askrx-text); }}
    [role="option"][aria-selected="true"], [role="option"]:hover {{ background:var(--askrx-alt); }}
    [data-baseweb="popover"] {{ background:var(--askrx-surface); }}
    input, textarea {{ color:var(--askrx-text); background:var(--askrx-surface); border-color:var(--askrx-border); }}
    [data-testid="stDataFrame"] {{ border:1px solid var(--askrx-border); border-radius:8px; overflow:hidden; }}
    [data-testid="stExpander"] {{ border:1px solid var(--askrx-border); border-radius:8px; background:var(--askrx-surface); }}
    [data-testid="stMetricValue"], [data-testid="stMetricValue"] > div {{ font-size:1.9rem; }}
    .stButton > button, .stDownloadButton > button, [data-testid="stPopoverButton"] {{ border-radius:7px; border-color:var(--askrx-border); color:var(--askrx-text); background:var(--askrx-surface); min-height:2.4rem; }}
    .stButton > button:hover, .stDownloadButton > button:hover, [data-testid="stPopoverButton"]:hover {{ border-color:var(--askrx-accent); color:var(--askrx-accent); }}
    .stButton > button:focus-visible, .stDownloadButton > button:focus-visible, [data-testid="stPopoverButton"]:focus-visible, textarea:focus-visible, input:focus-visible {{ outline:3px solid var(--askrx-accent); outline-offset:2px; }}
    .askrx-kicker {{ font-size:.72rem; color:var(--askrx-muted); margin:0 0 1.5rem; }}
    .askrx-rule {{ height:1px; background:var(--askrx-border); margin:1.1rem 0; }}
    .askrx-empty {{ padding:2.4rem 0 1.2rem; max-width:620px; }}
    .askrx-empty p {{ color:var(--askrx-muted); font-size:1.05rem; line-height:1.65; }}
    .askrx-caption {{ color:var(--askrx-muted); font-size:.82rem; }}
    .guard-card {{ background:var(--askrx-guard-bg); border:1px solid var(--askrx-accent); border-left:4px solid var(--askrx-accent); border-radius:8px; padding:1rem; margin:1rem 0; color:var(--askrx-text); }}
    .guard-card strong {{ color:var(--askrx-text); font-size:1.05rem; font-weight:600; }}
    .guard-card p {{ color:var(--askrx-text); margin:.45rem 0; font-size:.95rem; line-height:1.5; }}
    .guard-card details {{ margin-top:.65rem; }}
    .guard-card summary {{ cursor:pointer; color:var(--askrx-accent); font-weight:500; font-size:.9rem; }}
    .guard-card pre {{ background:var(--askrx-alt); border:1px solid var(--askrx-border); color:var(--askrx-text); padding:.75rem; border-radius:6px; font-size:.8rem; margin-top:.5rem; overflow-x:auto; white-space:pre-wrap; }}
    .guard-badges {{ margin:.2rem 0 .7rem; }}
    .guard-badge {{ display:inline-block; padding:.16rem .55rem; margin:0 .35rem .35rem 0; border:1px solid var(--askrx-border); background:var(--askrx-alt); color:var(--askrx-text); border-radius:999px; font-size:.78rem; }}
    .guard-badge.warn {{ border-color:var(--askrx-warning); color:var(--askrx-warning); }}
    code, pre {{ font-family:'IBM Plex Mono',monospace !important; }}
    {presentation_css}
    @media (max-width:640px) {{ .block-container {{ padding:1.2rem 1rem 5rem; }} .askrx-empty {{ padding:2rem 0 1rem; }} }}
    </style>
    """,
        unsafe_allow_html=True,
    )


def init_state():
    defaults = {
        "chat_id": None,
        "chat_title": "",
        "messages": [],
        "pending_plan": None,
        "has_stale_plan": False,
        "audit_events": [],
        "theme": "Light",
        "presentation_mode": False,
        "query_settings": None,
        "models_cache": None,
        "models_source": "",
        "models_error": "",
        "last_error": None,
        "suggested": None,
        "suggested_model": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def api_get(path):
    return requests.get(f"{API_URL}{path}", timeout=TIMEOUT)


def api_post(path, payload):
    return requests.post(f"{API_URL}{path}", json=payload, timeout=TIMEOUT)


def api_patch(path, payload):
    return requests.patch(f"{API_URL}{path}", json=payload, timeout=TIMEOUT)


def api_delete(path):
    return requests.delete(f"{API_URL}{path}", timeout=TIMEOUT)


def error_info(response):
    try:
        payload = response.json()
        if isinstance(payload, dict):
            error = payload.get("error") if isinstance(payload.get("error"), dict) else {}
            code = payload.get("error_code") or error.get("code") or ""
            message = error.get("message") or payload.get("detail") or response.text
            return str(code), str(message)
    except Exception:
        pass
    return "", response.text or f"HTTP {response.status_code}"


def error_detail(response):
    _, message = error_info(response)
    return message


def response_or_raise(response):
    if response.status_code >= 400:
        code, message = error_info(response)
        if not code:
            if response.status_code == 409:
                code = "stale_plan"
            elif response.status_code == 429:
                code = "rate_limited"
            elif response.status_code >= 500:
                code = "network_error"
            else:
                code = "validation_error"
        raise ApiError(code, message, response.status_code)
    return response


def set_error(code, message, **extra):
    st.session_state.last_error = {"code": code or "execution_error", "message": message or "", **extra}


def clear_chat_state():
    st.session_state.chat_id = None
    st.session_state.chat_title = ""
    st.session_state.messages = []
    st.session_state.pending_plan = None
    st.session_state.has_stale_plan = False
    st.session_state.audit_events = []
    st.session_state.last_error = None


def load_chat(chat_id):
    return response_or_raise(api_get(f"/chats/{chat_id}")).json()


def sync_chat(chat_id):
    loaded = load_chat(chat_id)
    st.session_state.chat_id = chat_id
    st.session_state.chat_title = loaded.get("title") or ""
    st.session_state.messages = loaded.get("messages") or []
    st.session_state.pending_plan = loaded.get("pending_plan")
    st.session_state.has_stale_plan = bool(loaded.get("has_stale_plan"))
    st.session_state.audit_events = loaded.get("audit_events") or []
    return loaded


def open_chat(chat_id):
    try:
        with st.spinner("Loading chat…"):
            sync_chat(chat_id)
        st.session_state.last_error = None
    except requests.RequestException as error:
        set_error("network_error", f"Could not load the chat: {error}", kind="load")
    except ApiError as error:
        set_error(error.code, error.message, kind="load")
    st.rerun()


def unlock_chat():
    chat_id = st.session_state.get("chat_id")
    if not chat_id:
        st.session_state.pending_plan = None
        st.session_state.last_error = None
        st.rerun()
    try:
        with st.spinner("Unlocking chat…"):
            response_or_raise(api_post(f"/chats/{chat_id}/unlock", {}))
            sync_chat(chat_id)
        st.session_state.last_error = None
    except requests.RequestException as error:
        set_error("network_error", f"Could not unlock the chat: {error}", kind="unlock")
    except ApiError as error:
        set_error(error.code, error.message, kind="unlock")
    st.rerun()


def send_question(content, model):
    st.session_state.last_error = None
    try:
        with st.spinner("Preparing the analysis plan…"):
            if st.session_state.chat_id is None:
                response = response_or_raise(api_post("/chats", {"title": content[:48] or "New analysis"}))
                st.session_state.chat_id = response.json()["id"]
            response_or_raise(
                api_post(
                    f"/chats/{st.session_state.chat_id}/messages",
                    {"content": content, "model": model},
                )
            )
            sync_chat(st.session_state.chat_id)
    except requests.RequestException as error:
        set_error("network_error", f"Could not reach the analytics service: {error}", kind="question", content=content, model=model)
    except ApiError as error:
        set_error(error.code, error.message, kind="question", content=content, model=model)
    except Exception as error:
        set_error("execution_error", str(error), kind="question", content=content, model=model)
    st.rerun()


def handle_plan_action(message_id, action, feedback):
    chat_id = st.session_state.get("chat_id")
    if not chat_id:
        return
    try:
        with st.spinner("Running the approved analysis…" if action == "approve" else "Updating the plan…"):
            response_or_raise(api_post(f"/chats/{chat_id}/plan", {"action": action, "feedback": feedback}))
            sync_chat(chat_id)
        st.session_state.last_error = None
    except requests.RequestException as error:
        set_error(
            "network_error",
            f"Could not update the plan: {error}",
            kind="plan",
            message_id=message_id,
            action=action,
            feedback=feedback,
        )
    except ApiError as error:
        try:
            sync_chat(chat_id)
        except Exception:
            pass
        set_error(
            error.code,
            error.message,
            kind="plan",
            message_id=message_id,
            action=action,
            feedback=feedback,
            status_code=error.status_code,
        )
    except Exception as error:
        set_error(
            "execution_error",
            str(error),
            kind="plan",
            message_id=message_id,
            action=action,
            feedback=feedback,
        )
    st.rerun()


def rename_chat_request(chat_id, title):
    title = (title or "").strip()
    if not title:
        set_error("validation_error", "Enter a chat name before saving.", kind="chat")
        st.rerun()
    try:
        response = response_or_raise(api_patch(f"/chats/{chat_id}", {"title": title}))
        if chat_id == st.session_state.get("chat_id"):
            st.session_state.chat_title = response.json().get("title", title)
        st.session_state.last_error = None
    except requests.RequestException as error:
        set_error("network_error", f"Could not rename the chat: {error}", kind="chat")
    except ApiError as error:
        set_error(error.code, error.message, kind="chat")
    st.rerun()


def delete_chat_request(chat_id):
    try:
        with st.spinner("Deleting chat…"):
            response_or_raise(api_delete(f"/chats/{chat_id}"))
            if chat_id == st.session_state.get("chat_id"):
                clear_chat_state()
        st.session_state.last_error = None
    except requests.RequestException as error:
        set_error("network_error", f"Could not delete the chat: {error}", kind="chat")
    except ApiError as error:
        set_error(error.code, error.message, kind="chat")
    st.rerun()


def retry_last_error():
    error = st.session_state.get("last_error") or {}
    kind = error.get("kind")
    if kind == "question":
        st.session_state.suggested = error.get("content")
        st.session_state.suggested_model = error.get("model")
        st.session_state.last_error = None
        st.rerun()
    if kind == "plan":
        st.session_state.last_error = None
        handle_plan_action(error.get("message_id"), error.get("action"), error.get("feedback") or "")
    st.session_state.last_error = None
    st.rerun()


def _format_value(value):
    if value is None:
        return "—"
    try:
        if pd.isna(value):
            return "—"
    except (TypeError, ValueError):
        pass
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        number = float(value)
        if number.is_integer():
            return f"{int(number):,}"
        return f"{number:,.2f}"
    return str(value)


def _numeric_columns(frame):
    return [column for column in frame.columns if pd.api.types.is_numeric_dtype(frame[column]) and not pd.api.types.is_bool_dtype(frame[column])]


def _date_columns(frame):
    dates = []
    for column in frame.columns:
        series = frame[column].dropna()
        if series.empty or pd.api.types.is_numeric_dtype(series):
            continue
        text = series.astype(str).str.strip()
        if text.str.match(r"^\d{4}-\d{2}(-\d{2})?([T ]\d{2}:\d{2}(:\d{2})?)?").all():
            parsed = pd.to_datetime(series, errors="coerce")
            if parsed.notna().all():
                dates.append(column)
    return dates


def _auto_axes(frame, chart_type, chart):
    columns = list(frame.columns)
    numeric = _numeric_columns(frame)
    dates = _date_columns(frame)
    non_numeric = [column for column in columns if column not in numeric]
    matching = isinstance(chart, dict) and chart.get("type") == chart_type
    x = chart.get("x") if matching else None
    y = chart.get("y") if matching else None
    series = chart.get("series") if matching else None
    if y not in columns or y not in numeric:
        y = numeric[0] if numeric else None
    if chart_type == "kpi":
        return None, y, None
    if chart_type == "scatter":
        if x not in columns or x not in numeric or x == y:
            candidates = [column for column in numeric if column != y]
            x = candidates[0] if candidates else None
    elif x not in columns:
        if chart_type == "line" and dates:
            x = dates[0]
        elif non_numeric:
            x = non_numeric[0]
        elif dates:
            x = dates[0]
        else:
            x = next((column for column in columns if column != y), columns[0] if columns else None)
    if x == y and chart_type != "kpi":
        alternatives = [column for column in columns if column != y]
        if chart_type == "line" and dates and dates[0] != y:
            x = dates[0]
        else:
            x = alternatives[0] if alternatives else None
    if series not in columns or series in (x, y):
        series = None
    return x, y, series


def _tooltip_columns(x, y, series):
    tips = []
    for column in (x, y, series):
        if column:
            tips.append(alt.Tooltip(field=column, type="quantitative" if column == y else "nominal"))
    return tips


def render_visualization(task, chart_type, chart, chart_limit):
    rows = task.get("rows") or []
    columns = task.get("columns") or (list(rows[0]) if rows else [])
    frame = pd.DataFrame(rows)
    if columns:
        frame = frame.reindex(columns=columns)
    if chart_type == "table":
        st.dataframe(frame, width="stretch", hide_index=True)
        return
    if frame.empty:
        st.info("The query completed with no matching rows.")
        return
    x, y, series = _auto_axes(frame, chart_type, chart)
    if not y or (chart_type != "kpi" and not x):
        st.info("This view needs at least one numeric column and a category or date column. Showing the table instead.")
        st.dataframe(frame, width="stretch", hide_index=True)
        return
    title = (
        chart.get("title")
        if isinstance(chart, dict) and chart.get("type") == chart_type and chart.get("title")
        else (y if chart_type == "kpi" else f"{y} by {x}")
    )
    if chart_type == "kpi":
        value = frame[y].iloc[0] if y in frame.columns else None
        if len(frame) > 1:
            st.caption(f"The query returned {len(frame):,} rows; the KPI card shows the first value.")
        st.metric(label=title, value=_format_value(value))
        return
    if len(frame) > chart_limit:
        st.caption(f"Chart shows the first {chart_limit:,} of {len(frame):,} rows. Switch to Table for all fetched rows.")
        source = frame.head(chart_limit).copy()
    else:
        source = frame.copy()
    before = len(source)
    source[y] = pd.to_numeric(source[y], errors="coerce")
    source = source[source[y].notna()]
    if chart_type == "scatter":
        source[x] = pd.to_numeric(source[x], errors="coerce")
    source = source[source[x].notna()]
    if chart_type == "line" and x in _date_columns(source):
        source[x] = pd.to_datetime(source[x], errors="coerce")
        source = source[source[x].notna()]
    if chart_type == "pie":
        negatives = int((source[y] < 0).sum())
        if negatives:
            source = source[source[y] >= 0]
            st.caption(f"{negatives:,} row(s) with negative values are omitted from the pie chart.")
        categories = source[x].nunique()
        if categories > 6:
            st.caption("A pie chart is only recommended for up to 6 categories; consider a bar chart.")
    dropped = before - len(source)
    if dropped > 0:
        st.caption(f"{dropped:,} row(s) with empty or non-numeric values are omitted from the chart.")
    if source.empty:
        st.info("No plottable rows remain for this view. Showing the table instead.")
        st.dataframe(frame, width="stretch", hide_index=True)
        return
    tokens = theme_tokens(st.session_state.get("theme", "Light"))
    presentation = bool(st.session_state.get("presentation_mode"))
    chart_height = 520 if presentation else 360
    tooltip = _tooltip_columns(x, y, series)
    color_scale = alt.Scale(range=tokens["chart_colors"])
    base = alt.Chart(source)
    if chart_type == "line":
        x_type = "temporal" if pd.api.types.is_datetime64_any_dtype(source[x]) else "nominal"
        encoded = base.mark_line(point=True).encode(
            x=alt.X(field=x, type=x_type, title=x),
            y=alt.Y(field=y, type="quantitative", title=y),
            tooltip=tooltip,
            color=alt.Color(field=series, type="nominal", title=series, scale=color_scale) if series else alt.value(tokens["accent"]),
        )
    elif chart_type == "bar":
        encoded = base.mark_bar().encode(
            x=alt.X(field=x, type="nominal", title=x, sort=None),
            y=alt.Y(field=y, type="quantitative", title=y),
            tooltip=tooltip,
            color=alt.Color(field=series, type="nominal", title=series, scale=color_scale) if series else alt.value(tokens["accent"]),
        )
    elif chart_type == "horizontal_bar":
        encoded = base.mark_bar().encode(
            y=alt.Y(field=x, type="nominal", title=x, sort=None),
            x=alt.X(field=y, type="quantitative", title=y),
            tooltip=tooltip,
            color=alt.Color(field=series, type="nominal", title=series, scale=color_scale) if series else alt.value(tokens["accent"]),
        )
    elif chart_type == "pie":
        encoded = base.mark_arc(innerRadius=45).encode(
            theta=alt.Theta(field=y, type="quantitative"),
            color=alt.Color(field=x, type="nominal", title=x, scale=color_scale),
            tooltip=tooltip,
        )
    else:
        encoded = base.mark_point(size=70, filled=True).encode(
            x=alt.X(field=x, type="quantitative", title=x),
            y=alt.Y(field=y, type="quantitative", title=y),
            tooltip=tooltip,
            color=alt.Color(field=series, type="nominal", title=series, scale=color_scale) if series else alt.value(tokens["accent"]),
        )
    chart_obj = (
        encoded.properties(title=alt.TitleParams(text=title, anchor="start"), height=chart_height, background=tokens["surface"])
        .configure_axis(
            labelColor=tokens["text"], titleColor=tokens["text"], gridColor=tokens["border"], domainColor=tokens["border"], tickColor=tokens["border"]
        )
        .configure_legend(labelColor=tokens["text"], titleColor=tokens["text"])
        .configure_title(color=tokens["text"])
        .configure_view(strokeWidth=0)
    )
    st.altair_chart(chart_obj, width="stretch")


def render_compliance_guard(message):
    safe_message = html.escape(str(message or "The query was blocked by the compliance policy."))
    st.markdown(
        f"""
    <div class="guard-card">
        <strong>Compliance Guard Activated</strong>
        <p>The system intercepted and blocked a query that attempted to access restricted data, such as credentials, patient contact details, or a forbidden projection.</p>
        <p><em>No restricted data was returned. This is a built-in safety control.</em></p>
        <details>
            <summary>View blocked query details</summary>
            <pre>{safe_message}</pre>
        </details>
    </div>
    """,
        unsafe_allow_html=True,
    )


def render_error_message(code, detail=""):
    title, guidance, level, retryable = ERROR_COPY.get(code, ERROR_COPY["execution_error"])
    if code == "policy_blocked":
        render_compliance_guard(detail)
        return retryable
    text = f"**{title}.** {guidance}"
    if detail:
        text += f"\n\n{detail}"
    if level == "warning":
        st.warning(text)
    elif level == "info":
        st.info(text)
    else:
        st.error(text)
    return retryable


def render_last_error():
    error = st.session_state.get("last_error")
    if not error:
        return
    code = error.get("code") or "execution_error"
    detail = error.get("message") or ""
    retryable = render_error_message(code, detail)
    actions = []
    if retryable and error.get("kind") in ("question", "plan"):
        actions.append(("Retry", "retry"))
    if error.get("kind") in ("plan", "unlock") or code == "stale_plan" or st.session_state.get("pending_plan"):
        actions.append(("Unlock chat", "unlock"))
    actions.append(("Dismiss", "dismiss"))
    cols = st.columns(len(actions))
    for col, (label, action) in zip(cols, actions):
        with col:
            if st.button(label, key=f"last-error-{action}-{code}", width="stretch"):
                if action == "retry":
                    retry_last_error()
                elif action == "unlock":
                    unlock_chat()
                else:
                    st.session_state.last_error = None
                    st.rerun()


def render_guardrail_badges(task):
    guardrails = task.get("guardrails") or {}
    read_only = guardrails.get("read_only", True)
    timeout = guardrails.get("timeout_seconds", st.session_state.get("query_settings", {}) and st.session_state.query_settings.get("query_timeout_seconds"))
    row_limit = guardrails.get("row_limit", st.session_state.get("query_settings", {}) and st.session_state.query_settings.get("query_row_limit"))
    badges = [("Read-only" if read_only else "Write access not confirmed", False)]
    if timeout is not None:
        badges.append((f"{timeout}s timeout", False))
    if row_limit is not None:
        badges.append((f"{int(row_limit):,} row limit", False))
    if guardrails.get("truncated"):
        badges.append(("Truncated at row limit", True))
    spans = "".join(f'<span class="guard-badge{" warn" if warn else ""}">{html.escape(text)}</span>' for text, warn in badges)
    st.markdown(f'<div class="guard-badges">{spans}</div>', unsafe_allow_html=True)


def render_query_details(task, task_id):
    with st.expander(f"Query details · {task_id}"):
        render_guardrail_badges(task)
        st.write(f"**Status:** {task.get('status', 'unknown')}")
        if task.get("execution_ms") is not None:
            st.caption(f"Execution time: {task['execution_ms']} ms")
        if task.get("explain_summary"):
            st.caption(f"Execution plan: {task['explain_summary']}")
        if task.get("goal"):
            st.caption(f"Goal: {task['goal']}")
        st.code(task.get("sql") or "No query was produced.", language="sql")
        if task.get("corrections"):
            st.caption(f"Corrections: {task['corrections']}")
        if task.get("error"):
            st.error(f"{task.get('error_code') or 'error'}: {task['error']}")


def render_task_result(task, index, message_id, chart_limit, question):
    task_id = task.get("task_id", f"task_{index + 1}")
    status = task.get("status", "unknown")
    error_code = task.get("error_code") or ""
    error_msg = task.get("error") or ""
    if status != "completed":
        code = error_code or ("execution_error" if status == "execution_error" else "validation_error")
        retryable = render_error_message(code, error_msg)
        if retryable and question and code in RETRYABLE_TASK_ERRORS:
            if st.button("Retry question", key=f"retry-task-{message_id}-{task_id}-{index}", width="stretch"):
                st.session_state.suggested = question
                st.rerun()
    elif not task.get("rows"):
        st.info("**No matching rows.** The query completed successfully but returned no rows for these filters.")
    else:
        chart = task.get("chart") if isinstance(task.get("chart"), dict) else {"type": "table"}
        spec_type = chart.get("type")
        default_view = spec_type if spec_type in VIEW_LABELS else "table"
        key = f"view-{message_id}-{task_id}-{index}"
        options = list(VIEW_LABELS)
        selected = st.selectbox(
            "View",
            options,
            index=options.index(default_view),
            format_func=lambda value: VIEW_LABELS[value],
            key=key,
            label_visibility="collapsed",
        )
        render_visualization(task, selected, chart, chart_limit)
        task_rows = task.get("rows") or []
        task_columns = task.get("columns") or (list(task_rows[0]) if task_rows else [])
        if task_rows and task_columns:
            safe_task_id = task_id.replace(" ", "_").lower()
            frame = pd.DataFrame(task_rows, columns=task_columns)
            csv_bytes = frame.to_csv(index=False).encode("utf-8")
            st.download_button(
                f"Download {task_id} CSV",
                data=csv_bytes,
                file_name=f"askrx_analysis_{safe_task_id}.csv",
                mime="text/csv",
                key=f"dl_csv_{message_id}_{safe_task_id}_{index}",
                width="stretch",
            )
    render_query_details(task, task_id)


def render_plan_diff(result):
    versions = result.get("plan_versions") or []
    history = result.get("feedback_history") or []
    if len(versions) < 2 and not history:
        return
    with st.expander(f"Plan revision diff ({len(versions)} versions)"):
        if history:
            st.caption("Feedback: " + " · ".join(f"“{item}”" for item in history))
        if len(versions) >= 2:
            st.code(plan_diff(versions), language="diff")
        elif versions:
            st.caption("Only one plan version is recorded.")


def render_result(result, message_id="0", question=""):
    tasks = result.get("results") or []
    if not tasks:
        return
    render_plan_diff(result)
    settings = st.session_state.get("query_settings") or {}
    chart_limit = int(settings.get("chart_row_limit", 200))
    if len(tasks) > 1:
        tabs = st.tabs([task.get("task_id") or f"task_{index + 1}" for index, task in enumerate(tasks)])
        for index, (tab, task) in enumerate(zip(tabs, tasks)):
            with tab:
                render_task_result(task, index, message_id, chart_limit, question)
    else:
        render_task_result(tasks[0], 0, message_id, chart_limit, question)
    trace_id = result.get("trace_id")
    host = settings.get("langfuse_host", "https://cloud.langfuse.com")
    project_id = settings.get("langfuse_project_id")
    url = trace_url(trace_id, host, project_id)
    report_cols = st.columns(2)
    with report_cols[0]:
        st.download_button(
            "Download JSON report",
            data=build_report_json_text(question, result, url),
            file_name=f"askrx_report_{message_id}.json",
            mime="application/json",
            key=f"dl-json-{message_id}",
            width="stretch",
        )
    with report_cols[1]:
        st.download_button(
            "Download Markdown report",
            data=build_report_markdown(question, result, url),
            file_name=f"askrx_report_{message_id}.md",
            mime="text/markdown",
            key=f"dl-md-{message_id}",
            width="stretch",
        )
    if trace_id:
        if url:
            st.markdown(f"[View execution trace in Langfuse]({url})")
        else:
            st.caption(f"Langfuse Trace ID: `{trace_id}`")


def render_plan_actions(message):
    result = message.get("result") or {}
    render_plan_diff(result)
    if st.button("Approve plan", key=f"approve-{message['id']}", type="primary", width="stretch"):
        handle_plan_action(message["id"], "approve", "")
    feedback_key = f"feedback-{message['id']}"
    feedback = st.text_area(
        "Request changes to the plan",
        key=feedback_key,
        placeholder="Explain what to change, add or remove…",
        height=80,
    )
    cols = st.columns(2)
    if cols[0].button("Send feedback", key=f"send-feedback-{message['id']}", width="stretch"):
        if not feedback or not feedback.strip():
            st.warning("Enter feedback before sending.")
        else:
            handle_plan_action(message["id"], "feedback", feedback.strip())
    if cols[1].button("Cancel plan", key=f"cancel-{message['id']}", width="stretch"):
        handle_plan_action(message["id"], "cancel", "")


def render_overview():
    try:
        response = response_or_raise(api_get("/overview"))
        data = response.json()
    except Exception as error:
        st.caption(f"Overview unavailable: {error}")
        return
    cols = st.columns([1, 2.2, 1.1, 1.2, 1.1])
    cols[0].metric("Branches", f"{int(data.get('branch_count') or 0):,}")
    cols[1].metric("30-day revenue", f"{float(data.get('revenue_30d') or 0):,.0f} MAD")
    cols[2].metric("Low-stock items", f"{int(data.get('low_stock_count') or 0):,}")
    cols[3].metric("Expiring ≤ 90 days", f"{int(data.get('expiring_90d_count') or 0):,}")
    cols[4].metric("Return rate · 30d", f"{float(data.get('return_rate') or 0):.1f}%")
    if data.get("reference_date"):
        st.caption(f"Overview based on the reference date {data['reference_date']}.")


def render_templates():
    tabs = st.tabs(list(CURATED_TEMPLATES))
    for tab, (domain, questions) in zip(tabs, CURATED_TEMPLATES.items()):
        with tab:
            for question in questions:
                if st.button(question, key=f"template-{domain}-{question}", width="stretch"):
                    st.session_state.suggested = question
                    st.rerun()


def render_audit_timeline():
    events = st.session_state.get("audit_events") or []
    if not events:
        return
    title = st.session_state.get("chat_title") or "Chat"
    with st.expander(f"Audit timeline ({len(events)} events)"):
        for event in events:
            label = str(event.get("event_type") or "").replace("_", " ").title()
            st.markdown(f"**{label}** · {event.get('created_at', '')}")
            if event.get("detail"):
                st.caption(event["detail"])
        st.download_button(
            "Download audit Markdown",
            data=build_audit_markdown(title, events),
            file_name="askrx_audit_timeline.md",
            mime="text/markdown",
            key=f"audit-md-{st.session_state.get('chat_id')}",
            width="stretch",
        )


def show_error(error):
    st.error(f"Could not reach the analytics service: {error}. Check that the backend is running and try again.")


st.set_page_config(page_title="AskRx", page_icon="docs/brand/favicon.png", layout="wide", initial_sidebar_state="expanded")
init_state()
apply_theme(st.session_state.theme, bool(st.session_state.get("presentation_mode")))

with st.sidebar:
    logo_path = "docs/brand/askrx-logo-dark.svg" if st.session_state.theme == "Dark" else "docs/brand/askrx-logo-light.svg"
    st.logo(logo_path, icon_image="docs/brand/favicon.svg", size="large")
    st.markdown('<p class="askrx-kicker">PHARMACY NETWORK · ANALYTICS</p>', unsafe_allow_html=True)
    if st.button("＋  New chat", width="stretch", type="primary"):
        clear_chat_state()
        st.rerun()
    st.markdown('<div class="askrx-rule"></div>', unsafe_allow_html=True)
    st.subheader("Recent chats")
    try:
        chats = response_or_raise(api_get("/chats")).json().get("chats", [])
        if not chats:
            st.caption("Your saved analyses will appear here.")
        for chat in chats:
            row = st.columns([0.78, 0.22])
            with row[0]:
                if st.button(
                    chat["title"],
                    key=f"chat-{chat['id']}",
                    width="stretch",
                    type="primary" if chat["id"] == st.session_state.chat_id else "secondary",
                ):
                    open_chat(chat["id"])
            with row[1]:
                with st.popover("⋯", key=f"chat-menu-{chat['id']}", width="stretch"):
                    with st.form(f"rename-form-{chat['id']}", border=False):
                        new_title = st.text_input("Chat name", value=chat["title"], max_chars=120, key=f"rename-{chat['id']}")
                        if st.form_submit_button("Save name", width="stretch"):
                            rename_chat_request(chat["id"], new_title)
                    confirm = st.checkbox("Confirm delete", key=f"confirm-delete-{chat['id']}")
                    if st.button("Delete chat", key=f"delete-{chat['id']}", disabled=not confirm, width="stretch"):
                        delete_chat_request(chat["id"])
    except Exception as error:
        st.caption(f"Chat history unavailable: {error}")
    if st.session_state.pending_plan:
        if st.button("Unlock pending plan", key="unlock-sidebar", width="stretch"):
            unlock_chat()
    st.markdown('<div class="askrx-rule"></div>', unsafe_allow_html=True)
    st.selectbox("Appearance", ["Light", "Dark"], key="theme")
    st.subheader("Query settings")
    st.caption(f"Backend · {API_URL}")
    if st.session_state.query_settings is None:
        try:
            st.session_state.query_settings = response_or_raise(api_get("/config")).json()
        except Exception as error:
            st.session_state.query_settings = {}
            st.caption(f"Query limits unavailable: {error}")
    query_settings = st.session_state.query_settings or {}
    if query_settings:
        st.caption(
            f"Read-only · {query_settings.get('query_timeout_seconds', '?')}s timeout · "
            f"{int(query_settings.get('query_row_limit', 0)):,} row limit · "
            f"{query_settings.get('max_retries', '?')} corrections"
        )
    if st.session_state.models_cache is None:
        try:
            payload = response_or_raise(api_get("/models")).json()
            st.session_state.models_cache = payload.get("models") or []
            st.session_state.models_source = payload.get("source") or ""
            st.session_state.models_error = ""
        except Exception as error:
            st.session_state.models_cache = []
            st.session_state.models_error = str(error)
    model_options = st.session_state.models_cache or []
    if model_options:
        model_ids = [model["id"] for model in model_options]
        if st.session_state.get("selected_model") not in model_ids:
            st.session_state.pop("selected_model", None)
        default_index = next((index for index, model in enumerate(model_options) if model.get("default")), 0)
        selected_model = st.selectbox(
            "Groq model",
            model_ids,
            index=default_index,
            key="selected_model",
            help="Models come from the configured allowlist. Availability is checked with cached Groq discovery.",
        )
        if st.session_state.models_source == "fallback":
            st.caption("Using the configured model allowlist; live model discovery is unavailable.")
    else:
        selected_model = None
        st.selectbox("Groq model", ["No configured models available"], index=0, disabled=True, key="selected_model_empty")
        st.caption("No models available. Check that the backend is running and GROQ_API_KEY is configured.")
    if st.session_state.models_error:
        st.caption(f"Model list unavailable: {st.session_state.models_error}")

toolbar = st.columns([0.7, 0.3])
with toolbar[1]:
    st.toggle("Presentation mode", key="presentation_mode", help="Hide the sidebar, widen the page and enlarge charts.")

st.title("AskRx")
render_last_error()

is_home = not st.session_state.messages
if is_home:
    render_overview()
    st.markdown(
        '<div class="askrx-empty"><h2>What would you like to know?</h2><p>Ask about sales, stock, prescriptions, insurance coverage, or returns across your pharmacy network. You will review and approve a plain-language plan before any query runs.</p></div>',
        unsafe_allow_html=True,
    )
    render_templates()
else:
    render_audit_timeline()
    last_question = ""
    for index, message in enumerate(st.session_state.messages):
        with st.chat_message("user" if message["role"] == "user" else "assistant"):
            if message["role"] == "user":
                last_question = message["content"]
            st.markdown(message["content"])
            result = message.get("result")
            if result:
                status = result.get("status")
                if status == "awaiting_approval":
                    render_plan_actions(message)
                elif status == "stale":
                    st.warning("This plan is no longer active. Dismiss it to unlock the chat.")
                    if st.button("Dismiss stale plan", key=f"dismiss-stale-{message.get('id', index)}", width="stretch"):
                        unlock_chat()
                elif status == "failed":
                    code = result.get("error_code") or "execution_error"
                    render_error_message(code, result.get("error") or "")
                    if st.button("Unlock chat", key=f"unlock-failed-{message.get('id', index)}", width="stretch"):
                        unlock_chat()
                elif status == "cancelled":
                    st.caption("No queries were run.")
                elif result.get("results") is not None:
                    render_result(result, message_id=str(message.get("id", index)), question=last_question)

if st.session_state.pending_plan and not any((message.get("result") or {}).get("status") == "awaiting_approval" for message in st.session_state.messages):
    st.warning("A plan is still waiting in the background. Unlock the chat if you need to ask a new question.")
    if st.button("Unlock chat", key="unlock-pending-banner", width="stretch"):
        unlock_chat()

has_pending = bool(st.session_state.get("pending_plan")) or any(
    (message.get("result") or {}).get("status") == "awaiting_approval" for message in st.session_state.messages
)
prompt = st.chat_input(
    "Ask a question about pharmacy operations…",
    disabled=not model_options or has_pending,
)
if not prompt and st.session_state.get("suggested"):
    prompt = st.session_state.pop("suggested")
if prompt:
    model_to_use = st.session_state.pop("suggested_model", None) or selected_model
    send_question(prompt, model_to_use)
