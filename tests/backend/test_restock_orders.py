"""
Tests for restock order API endpoints.
"""
from datetime import datetime, timedelta

import pytest

import main


@pytest.fixture(autouse=True)
def clear_restock_orders():
    """Reset the in-memory restock order store so each test starts empty."""
    main.restock_orders.clear()
    yield
    main.restock_orders.clear()


@pytest.fixture
def restock_payload():
    """Valid restock order request: two items, total 1490.00 at forecast prices."""
    return {
        "budget": 5000,
        "items": [
            {"sku": "WDG-001", "name": "Industrial Widget Type A", "quantity": 20,
             "unit_cost": 32.5, "lead_time_days": 10},
            {"sku": "MTR-304", "name": "Electric Motor 5HP", "quantity": 2,
             "unit_cost": 420.0, "lead_time_days": 21},
        ],
    }


class TestRestockOrdersEndpoints:
    """Test suite for restock order endpoints."""

    def test_get_restock_orders_empty(self, client):
        """Test that no restock orders exist before any are submitted."""
        response = client.get("/api/restock-orders")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_restock_order(self, client, restock_payload):
        """Test submitting a valid restock order."""
        response = client.post("/api/restock-orders", json=restock_payload)
        assert response.status_code == 201

        order = response.json()
        for field in ["id", "order_number", "items", "total_value", "budget",
                      "status", "submitted_date", "lead_time_days", "expected_delivery"]:
            assert field in order
        assert order["status"] == "Submitted"
        assert order["order_number"].startswith("RST-")
        assert len(order["items"]) == 2

    def test_restock_order_total_value_calculation(self, client, restock_payload):
        """Test that the server computes the total from item quantities and costs."""
        order = client.post("/api/restock-orders", json=restock_payload).json()
        expected = sum(i["quantity"] * i["unit_cost"] for i in restock_payload["items"])
        assert abs(order["total_value"] - expected) < 0.01

    def test_restock_order_lead_time_calculation(self, client, restock_payload):
        """Test that order lead time is the longest item lead time."""
        order = client.post("/api/restock-orders", json=restock_payload).json()
        assert order["lead_time_days"] == 21

        submitted = datetime.fromisoformat(order["submitted_date"])
        expected_delivery = datetime.fromisoformat(order["expected_delivery"])
        assert expected_delivery - submitted == timedelta(days=21)

    def test_get_restock_orders_after_create(self, client, restock_payload):
        """Test that submitted orders are listed, newest first."""
        first = client.post("/api/restock-orders", json=restock_payload).json()
        second = client.post("/api/restock-orders", json=restock_payload).json()

        response = client.get("/api/restock-orders")
        assert response.status_code == 200
        data = response.json()
        assert [o["id"] for o in data] == [second["id"], first["id"]]
        assert first["order_number"] != second["order_number"]

    def test_create_restock_order_empty_items(self, client):
        """Test that an order with no items is rejected."""
        response = client.post("/api/restock-orders", json={"budget": 1000, "items": []})
        assert response.status_code == 400
        assert "detail" in response.json()

    def test_create_restock_order_invalid_quantity(self, client, restock_payload):
        """Test that zero or negative quantities are rejected."""
        restock_payload["items"][0]["quantity"] = 0
        response = client.post("/api/restock-orders", json=restock_payload)
        assert response.status_code == 400

    def test_create_restock_order_over_budget(self, client, restock_payload):
        """Test that an order costing more than the budget is rejected and not stored."""
        restock_payload["budget"] = 100
        response = client.post("/api/restock-orders", json=restock_payload)
        assert response.status_code == 400
        assert "budget" in response.json()["detail"].lower()
        assert client.get("/api/restock-orders").json() == []

    def test_create_restock_order_missing_fields(self, client):
        """Test that a malformed request fails Pydantic validation."""
        response = client.post("/api/restock-orders", json={"items": [{"sku": "WDG-001"}]})
        assert response.status_code == 422

    def test_demand_forecasts_include_cost_and_lead_time(self, client):
        """Test that forecasts expose the fields the restocking tab depends on."""
        data = client.get("/api/demand").json()
        assert len(data) > 0
        for forecast in data:
            assert isinstance(forecast["unit_cost"], (int, float))
            assert forecast["unit_cost"] > 0
            assert isinstance(forecast["lead_time_days"], int)
            assert forecast["lead_time_days"] > 0

    def test_restock_order_ignores_client_prices(self, client, restock_payload):
        """Test that the server uses forecast prices, not client-sent ones."""
        for item in restock_payload["items"]:
            item["unit_cost"] = 0.01
            item["lead_time_days"] = 1
        order = client.post("/api/restock-orders", json=restock_payload).json()
        assert abs(order["total_value"] - 1490.0) < 0.01
        assert order["lead_time_days"] == 21

    def test_restock_order_negative_price_cannot_bypass_budget(self, client, restock_payload):
        """Test that a negative client-sent price can't sneak an order under budget."""
        restock_payload["budget"] = 1000
        restock_payload["items"][1]["unit_cost"] = -1000
        response = client.post("/api/restock-orders", json=restock_payload)
        assert response.status_code == 400
        assert "budget" in response.json()["detail"].lower()

    def test_create_restock_order_unknown_sku(self, client):
        """Test that SKUs not in the demand forecast are rejected."""
        response = client.post("/api/restock-orders", json={
            "budget": 1000, "items": [{"sku": "FAKE-999", "quantity": 1}]})
        assert response.status_code == 400
        assert "unknown" in response.json()["detail"].lower()

    def test_create_restock_order_duplicate_sku(self, client):
        """Test that the same SKU can't appear twice in one order."""
        response = client.post("/api/restock-orders", json={
            "budget": 5000, "items": [{"sku": "GSK-203", "quantity": 1},
                                      {"sku": "GSK-203", "quantity": 2}]})
        assert response.status_code == 400

    def test_create_restock_order_negative_budget(self, client, restock_payload):
        """Test that a negative budget fails validation."""
        restock_payload["budget"] = -1
        response = client.post("/api/restock-orders", json=restock_payload)
        assert response.status_code == 422

    def test_restock_order_exactly_at_budget(self, client):
        """Test that an order costing exactly the budget is accepted (cents math)."""
        # 3 x 12.95 = 38.85, a value that isn't exact in binary floating point
        response = client.post("/api/restock-orders", json={
            "budget": 38.85, "items": [{"sku": "FLT-405", "quantity": 3}]})
        assert response.status_code == 201
        assert response.json()["total_value"] == 38.85
