from datetime import date


def overview_query(reference_date: str) -> str:
    day = date.fromisoformat(reference_date).isoformat()
    return f"""
WITH ref AS (
    SELECT DATE '{day}' AS day
), window_sales AS (
    SELECT id, status, total_amount
    FROM sales, ref
    WHERE sale_date >= ref.day - INTERVAL '30 days'
      AND sale_date < ref.day + INTERVAL '1 day'
), low_stock AS (
    SELECT branch_id, medication_id
    FROM inventory
    GROUP BY branch_id, medication_id
    HAVING SUM(quantity_on_hand) < MAX(reorder_level)
), expiring AS (
    SELECT i.id
    FROM inventory i, ref
    WHERE i.expiry_date >= ref.day
      AND i.expiry_date <= ref.day + INTERVAL '90 days'
      AND i.quantity_on_hand > 0
), return_rate AS (
    SELECT COUNT(*) FILTER (WHERE status <> 'Completed')::numeric / NULLIF(COUNT(*), 0) AS rate
    FROM window_sales
)
SELECT
    (SELECT COUNT(*) FROM branches) AS branch_count,
    (SELECT COALESCE(SUM(total_amount), 0) FROM window_sales) AS revenue_30d,
    (SELECT COUNT(*) FROM low_stock) AS low_stock_count,
    (SELECT COUNT(*) FROM expiring) AS expiring_90d_count,
    (SELECT COALESCE(rate, 0) FROM return_rate) AS return_rate
""".strip()


def normalize_overview(row: dict, reference_date: str) -> dict:
    return {
        "branch_count": int(row.get("branch_count") or 0),
        "revenue_30d": float(row.get("revenue_30d") or 0),
        "low_stock_count": int(row.get("low_stock_count") or 0),
        "expiring_90d_count": int(row.get("expiring_90d_count") or 0),
        "return_rate": round(float(row.get("return_rate") or 0) * 100, 1),
        "reference_date": reference_date,
    }
