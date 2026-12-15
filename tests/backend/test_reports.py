"""
Tests for report API endpoints.
"""
import pytest


QUARTERLY_FIELDS = {
    "quarter", "total_orders", "total_revenue",
    "delivered_orders", "avg_order_value", "fulfillment_rate",
}
MONTHLY_FIELDS = {"month", "order_count", "revenue", "delivered_count"}


class TestQuarterlyReportEndpoints:
    """Test suite for /api/reports/quarterly."""

    def test_get_quarterly_reports(self, client):
        """Test getting all quarterly reports, sorted by quarter."""
        response = client.get("/api/reports/quarterly")
        assert response.status_code == 200

        data = response.json()
        assert isinstance(data, list)
        assert len(data) > 0
        for q in data:
            assert set(q) == QUARTERLY_FIELDS
        assert [q["quarter"] for q in data] == sorted(q["quarter"] for q in data)

    def test_quarterly_totals_match_orders(self, client):
        """Test that quarterly totals add up to the unfiltered orders."""
        orders = client.get("/api/orders").json()
        data = client.get("/api/reports/quarterly").json()

        assert sum(q["total_orders"] for q in data) == len(orders)
        expected_revenue = sum(o["total_value"] for o in orders)
        assert abs(sum(q["total_revenue"] for q in data) - expected_revenue) < 0.05

    def test_quarterly_calculations(self, client):
        """Test average order value and fulfillment rate for each quarter."""
        for q in client.get("/api/reports/quarterly").json():
            assert abs(q["avg_order_value"] - q["total_revenue"] / q["total_orders"]) < 0.01
            expected_rate = q["delivered_orders"] / q["total_orders"] * 100
            assert abs(q["fulfillment_rate"] - expected_rate) < 0.05

    def test_quarterly_revenue_rounded_to_cents(self, client):
        """Test that summed revenue carries no float noise beyond cents."""
        for q in client.get("/api/reports/quarterly").json():
            assert round(q["total_revenue"], 2) == q["total_revenue"]

    @pytest.mark.parametrize("params", [
        {"warehouse": "Tokyo"},
        {"category": "Sensors"},
        {"status": "Delivered"},
        {"month": "2025-03"},
        {"month": "Q2-2025"},
        {"warehouse": "London", "category": "Actuators", "status": "Shipped"},
    ])
    def test_quarterly_filters_match_orders(self, client, params):
        """Test that each filter narrows the report exactly like /api/orders."""
        orders = client.get("/api/orders", params=params).json()
        data = client.get("/api/reports/quarterly", params=params).json()

        assert sum(q["total_orders"] for q in data) == len(orders)
        assert abs(sum(q["total_revenue"] for q in data)
                   - sum(o["total_value"] for o in orders)) < 0.05

    def test_quarterly_month_filter_returns_one_quarter(self, client):
        """Test that a single-month filter only yields that month's quarter."""
        data = client.get("/api/reports/quarterly?month=2025-05").json()
        assert [q["quarter"] for q in data] == ["Q2-2025"]

    def test_quarterly_status_filter_sets_fulfillment(self, client):
        """Test that filtering to Delivered orders gives 100% fulfillment."""
        data = client.get("/api/reports/quarterly?status=delivered").json()
        assert len(data) > 0
        for q in data:
            assert q["fulfillment_rate"] == 100.0

    def test_quarterly_all_filter_values_are_ignored(self, client):
        """Test that 'all' filter values return the unfiltered report."""
        unfiltered = client.get("/api/reports/quarterly").json()
        with_all = client.get(
            "/api/reports/quarterly?warehouse=all&category=all&status=all&month=all"
        ).json()
        assert with_all == unfiltered

    def test_quarterly_no_matching_orders(self, client):
        """Test that a filter matching nothing returns an empty list."""
        response = client.get("/api/reports/quarterly?warehouse=Nowhere")
        assert response.status_code == 200
        assert response.json() == []


class TestMonthlyTrendEndpoints:
    """Test suite for /api/reports/monthly-trends."""

    def test_get_monthly_trends(self, client):
        """Test getting monthly trends, sorted by month."""
        response = client.get("/api/reports/monthly-trends")
        assert response.status_code == 200

        data = response.json()
        assert len(data) > 0
        for m in data:
            assert set(m) == MONTHLY_FIELDS
            assert len(m["month"]) == 7 and m["month"][4] == "-"
            assert 0 <= m["delivered_count"] <= m["order_count"]
        assert [m["month"] for m in data] == sorted(m["month"] for m in data)

    @pytest.mark.parametrize("params", [
        {"warehouse": "San Francisco"},
        {"category": "Power Supplies"},
        {"status": "Backordered"},
        {"month": "Q3-2025"},
    ])
    def test_monthly_filters_match_orders(self, client, params):
        """Test that each filter narrows the trends exactly like /api/orders."""
        orders = client.get("/api/orders", params=params).json()
        data = client.get("/api/reports/monthly-trends", params=params).json()

        assert sum(m["order_count"] for m in data) == len(orders)
        assert abs(sum(m["revenue"] for m in data)
                   - sum(o["total_value"] for o in orders)) < 0.05

    def test_monthly_month_filter_returns_that_month(self, client):
        """Test that a single-month filter returns only that month."""
        data = client.get("/api/reports/monthly-trends?month=2025-07").json()
        assert [m["month"] for m in data] == ["2025-07"]

    def test_monthly_and_quarterly_agree(self, client):
        """Test that monthly revenue sums to the quarterly revenue."""
        quarterly = {q["quarter"]: q for q in client.get("/api/reports/quarterly").json()}
        monthly = client.get("/api/reports/monthly-trends").json()
        for quarter, q in quarterly.items():
            n = int(quarter[1])
            months = {f"2025-{m:02d}" for m in range(3 * n - 2, 3 * n + 1)}
            revenue = sum(m["revenue"] for m in monthly if m["month"] in months)
            assert abs(revenue - q["total_revenue"]) < 0.05
