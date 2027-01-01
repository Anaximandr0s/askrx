import pytest
from sqlglot.errors import ParseError

from app.database import UnsafeQuery, summarize_explain, validate_select
from app.overview import normalize_overview, overview_query


def test_allows_select_and_cte():
    assert validate_select("SELECT COUNT(*) FROM sales;") == "SELECT COUNT(*) FROM sales"
    assert validate_select("WITH monthly AS (SELECT 1 AS n) SELECT n FROM monthly")


@pytest.mark.parametrize(
    "query",
    [
        "DELETE FROM sales",
        "SELECT 1; SELECT 2",
        "SELECT password_hash FROM employees",
        "SELECT * FROM employees",
        "SELECT e FROM employees e",
        "SELECT row_to_json(e) FROM employees e",
        "SELECT id INTO new_table FROM employees",
        "SELECT pg_sleep(5)",
        "WITH deleted AS (DELETE FROM sales RETURNING *) SELECT * FROM deleted",
        "WITH updated AS (UPDATE sales SET total = 0 RETURNING *) SELECT * FROM updated",
        "WITH inserted AS (INSERT INTO sales (id) VALUES (1) RETURNING *) SELECT * FROM inserted",
        "SELECT email FROM patients",
        "SELECT full_name, phone AS contact FROM patients",
        "SELECT date_of_birth FROM patients ORDER BY date_of_birth",
        "SELECT p FROM patients p",
        "SELECT row_to_json(p) FROM patients p",
        "SELECT row_to_json(b) FROM branches b",
        "SELECT p.* FROM patients p",
        "SELECT to_jsonb(p.*) FROM patients p",
        "SELECT to_jsonb(s.*) FROM sales s",
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT pg_ls_dir('.')",
        "SELECT lo_import('/etc/passwd')",
        "SELECT current_setting('data_directory')",
        "SELECT dblink('host=localhost', 'SELECT 1')",
        "SELECT tablename FROM pg_catalog.pg_tables",
        "SELECT table_name FROM information_schema.tables",
    ],
)
def test_rejects_unsafe_queries(query):
    with pytest.raises((UnsafeQuery, ParseError)):
        validate_select(query)


def test_does_not_reject_count_star():
    assert validate_select("SELECT COUNT(*) AS sale_count FROM sales")
    assert validate_select("SELECT insurance_provider, COUNT(*) AS patients FROM patients GROUP BY insurance_provider ORDER BY patients DESC")
    assert validate_select("SELECT b.name, b.city FROM branches b")


def test_overview_query_passes_sql_guard_and_normalizes_metrics():
    query = overview_query("2026-12-23")
    assert validate_select(query)
    normalized = normalize_overview(
        {
            "branch_count": 15,
            "revenue_30d": 1234.5,
            "low_stock_count": 4,
            "expiring_90d_count": 7,
            "return_rate": 0.085,
        },
        "2026-12-23",
    )
    assert normalized == {
        "branch_count": 15,
        "revenue_30d": 1234.5,
        "low_stock_count": 4,
        "expiring_90d_count": 7,
        "return_rate": 8.5,
        "reference_date": "2026-12-23",
    }


def test_summarize_explain_uses_plain_language():
    summary = summarize_explain(
        [
            "Aggregate (cost=10..11 rows=1 width=8)",
            "  ->  Index Scan using ix_sales_branch_date on sales s (cost=0.00..9 rows=4 width=8)",
            "        Sort Key: s.sale_date",
            "Limit (cost=0..1 rows=1 width=8)",
        ]
    )
    assert "Aggregates rows" in summary
    assert "Reads sales with an index" in summary
    assert "Sorts results" in summary
    assert "Applies the row limit" in summary
    assert summarize_explain([]) == "No execution plan details available."
