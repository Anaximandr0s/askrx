import re
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal

import psycopg2
from sqlglot import exp, parse
from sqlglot.errors import ParseError

from app.config import settings


class UnsafeQuery(ValueError):
    pass


_BLOCKED_FUNCTIONS = {
    "pg_sleep",
    "pg_terminate_backend",
    "pg_cancel_backend",
    "pg_advisory_lock",
    "pg_advisory_xact_lock",
    "set_config",
    "current_setting",
    "pg_read_file",
    "pg_read_binary_file",
    "pg_ls_dir",
    "pg_stat_file",
    "lo_import",
    "lo_export",
    "dblink",
    "dblink_exec",
    "pg_reload_conf",
    "pg_rotate_logfile",
    "query_to_xml",
    "query_to_xmlschema",
    "table_to_xml",
}
_BLOCKED_SCHEMAS = {"pg_catalog", "information_schema", "pg_toast"}


@contextmanager
def _pharmacy_connection(timeout: int = 5):
    connection = psycopg2.connect(settings.pharmacy_database_url, connect_timeout=timeout)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _parse_single_select(query: str):
    statements = [statement for statement in parse(query, read="postgres") if statement is not None]
    if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.Union)):
        raise UnsafeQuery("Only one SELECT statement (CTEs allowed) is permitted.")
    return statements[0]


def _sorted_table_names(root) -> set[str]:
    cte_names = {cte.alias_or_name.lower() for cte in root.find_all(exp.CTE)}
    return {table.name.lower() for table in root.find_all(exp.Table)} - cte_names


def validate_select(query: str) -> str:
    root = _parse_single_select(query)
    columns = list(root.find_all(exp.Column))
    if any(column.name.lower() == "password_hash" for column in columns):
        raise UnsafeQuery("Queries cannot access employees.password_hash.")
    private_columns = {"email", "phone", "address", "date_of_birth", "full_name", "contact_email"}
    blocked_columns = sorted({column.name.lower() for column in columns} & private_columns)
    if blocked_columns:
        raise UnsafeQuery("Queries cannot access personal contact or identity columns: " + ", ".join(blocked_columns) + ".")
    restricted_tables = {"employees", "patients", "branches", "suppliers"}
    restricted_aliases = set(restricted_tables)
    restricted_aliases.update(table.alias_or_name.lower() for table in root.find_all(exp.Table) if table.name.lower() in restricted_tables)
    projection_columns = [
        column
        for select in root.find_all(exp.Select)
        for projection in select.expressions
        for column in ([projection] if isinstance(projection, exp.Column) else projection.find_all(exp.Column))
    ]
    if any(column.name.lower() in restricted_aliases and not column.table for column in projection_columns):
        raise UnsafeQuery("Queries cannot return full rows from tables with contact or credential columns.")
    stars = list(root.find_all(exp.Star))
    if any(
        not isinstance(star.parent, exp.Count) and not (isinstance(star.parent, exp.Column) and isinstance(star.parent.parent, exp.Count)) for star in stars
    ):
        raise UnsafeQuery("Use explicit column names; wildcard projections are not allowed.")
    if any(isinstance(node, exp.Into) for node in root.walk()):
        raise UnsafeQuery("SELECT INTO is not permitted.")
    if any(isinstance(node, (exp.Insert, exp.Update, exp.Delete, exp.Merge)) for node in root.walk()):
        raise UnsafeQuery("Data-modifying statements are not permitted, including inside CTEs.")
    cte_names = {cte.alias_or_name.lower() for cte in root.find_all(exp.CTE)}
    for table in root.find_all(exp.Table):
        if table.name.lower() in cte_names:
            continue
        schema = (table.db or table.catalog or "").lower()
        if schema in _BLOCKED_SCHEMAS or table.name.lower().startswith("pg_"):
            raise UnsafeQuery("System catalog and system schema tables are not permitted.")
    for node in root.find_all(exp.Func):
        name = node.name.lower() if isinstance(node, exp.Anonymous) else node.sql_name().lower()
        if name in _BLOCKED_FUNCTIONS:
            raise UnsafeQuery("Session, file or system functions are not permitted.")
    return query.strip().rstrip(";").strip()


def _json_value(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def _limited(query: str, extra: int = 0) -> str:
    return f"SELECT * FROM ({validate_select(query)}) AS _pharmacy_result LIMIT {settings.query_row_limit + extra}"


def validate_schema_names(query: str) -> None:
    try:
        root = _parse_single_select(query)
    except ParseError:
        raise
    names = _sorted_table_names(root)
    if not names:
        return
    with _pharmacy_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public'")
            table_names = {row[0].lower() for row in cursor.fetchall()}
            missing_tables = sorted(names - table_names)
            if missing_tables:
                raise UnsafeQuery("Unknown table(s): " + ", ".join(missing_tables))


def explain_query(query: str) -> list[str]:
    validate_select(query)
    validate_schema_names(query)
    limited_query = _limited(query)
    with _pharmacy_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute(f"SET LOCAL statement_timeout = '{settings.query_timeout_seconds * 1000}ms'")
            cursor.execute("EXPLAIN " + limited_query)
            return [row[0] for row in cursor.fetchall()]


def execute_query_result(query: str) -> tuple[list[str], list[dict], bool]:
    validate_select(query)
    validate_schema_names(query)
    limited_query = _limited(query, extra=1)
    with _pharmacy_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute(f"SET LOCAL statement_timeout = '{settings.query_timeout_seconds * 1000}ms'")
            cursor.execute(limited_query)
            columns = [column.name for column in cursor.description]
            fetched = cursor.fetchall()
    truncated = len(fetched) > settings.query_row_limit
    rows = [dict(zip(columns, (_json_value(value) for value in row))) for row in fetched[: settings.query_row_limit]]
    return columns, rows, truncated


def execute_query(query: str) -> tuple[list[str], list[dict]]:
    columns, rows, _ = execute_query_result(query)
    return columns, rows


def summarize_explain(plan: list[str]) -> str:
    phrases = []
    for line in plan or []:
        text = line.strip()
        lower = text.lower()
        relation = re.search(r"\bon\s+([a-z0-9_.\"]+)", lower)
        target = relation.group(1).strip('"') if relation else ""
        if "index only scan" in lower:
            phrases.append(f"Reads {target} with an index-only scan" if target else "Reads rows with an index-only scan")
        elif "index scan" in lower:
            phrases.append(f"Reads {target} with an index" if target else "Reads rows with an index")
        elif "bitmap heap scan" in lower:
            phrases.append(f"Reads {target} with a bitmap index scan" if target else "Reads rows with a bitmap index scan")
        elif "seq scan" in lower:
            phrases.append(f"Scans {target} sequentially" if target else "Scans a table sequentially")
        if "hash join" in lower:
            phrases.append("Joins tables with a hash join")
        elif "nested loop" in lower:
            phrases.append("Joins tables with a nested loop")
        elif "merge join" in lower:
            phrases.append("Joins tables with a merge join")
        if "aggregate" in lower:
            phrases.append("Aggregates rows")
        if text.startswith("Sort"):
            phrases.append("Sorts results")
        if text.startswith("Limit"):
            phrases.append("Applies the row limit")
    unique = list(dict.fromkeys(phrases))
    return "; ".join(unique) + "." if unique else "No execution plan details available."
