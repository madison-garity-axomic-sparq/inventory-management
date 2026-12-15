"""
Tests for task and purchase order API endpoints.
"""
import pytest

import main


@pytest.fixture(autouse=True)
def reset_in_memory_stores():
    """Clear tasks and purchase orders so each test starts empty.

    purchase_orders is the list shared with mock_data, so it is cleared in
    place rather than reassigned.
    """
    main.tasks.clear()
    main.task_counter = 0
    main.purchase_orders.clear()
    yield
    main.tasks.clear()
    main.task_counter = 0
    main.purchase_orders.clear()


@pytest.fixture
def task_payload():
    """Valid task creation request."""
    return {"title": "Review Q4 stock", "priority": "high", "dueDate": "2025-10-08"}


@pytest.fixture
def po_payload():
    """Valid purchase order request for backlog item 1 (FLT-405)."""
    return {
        "backlog_item_id": "1",
        "supplier_name": "Acme Filters",
        "quantity": 350,
        "unit_cost": 12.5,
        "expected_delivery_date": "2025-10-20",
        "notes": "Rush",
    }


class TestTasksEndpoints:
    """Test suite for task endpoints."""

    def test_get_all_tasks_empty(self, client):
        """Test that no tasks exist before any are created."""
        response = client.get("/api/tasks")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_task(self, client, task_payload):
        """Test creating a task returns it as pending with a string id."""
        response = client.post("/api/tasks", json=task_payload)
        assert response.status_code == 201

        task = response.json()
        assert task["id"] == "task-1"
        assert task["title"] == "Review Q4 stock"
        assert task["priority"] == "high"
        assert task["dueDate"] == "2025-10-08"
        assert task["status"] == "pending"

    def test_get_tasks_newest_first(self, client, task_payload):
        """Test that tasks are listed newest first."""
        client.post("/api/tasks", json=task_payload)
        client.post("/api/tasks", json={**task_payload, "title": "Second"})

        data = client.get("/api/tasks").json()
        assert [t["title"] for t in data] == ["Second", "Review Q4 stock"]

    def test_create_task_blank_title(self, client, task_payload):
        """Test that a whitespace-only title is rejected."""
        response = client.post("/api/tasks", json={**task_payload, "title": "   "})
        assert response.status_code == 400

    def test_create_task_invalid_priority(self, client, task_payload):
        """Test that an unknown priority fails validation."""
        response = client.post("/api/tasks", json={**task_payload, "priority": "urgent"})
        assert response.status_code == 422

    def test_toggle_task(self, client, task_payload):
        """Test toggling a task to completed and back."""
        task_id = client.post("/api/tasks", json=task_payload).json()["id"]

        response = client.patch(f"/api/tasks/{task_id}")
        assert response.status_code == 200
        assert response.json()["status"] == "completed"

        response = client.patch(f"/api/tasks/{task_id}")
        assert response.json()["status"] == "pending"

    def test_delete_task(self, client, task_payload):
        """Test deleting a task removes it from the list."""
        task_id = client.post("/api/tasks", json=task_payload).json()["id"]

        response = client.delete(f"/api/tasks/{task_id}")
        assert response.status_code == 204
        assert client.get("/api/tasks").json() == []

    def test_task_ids_not_reused_after_delete(self, client, task_payload):
        """Test that deleting a task does not let its id be handed out again."""
        first = client.post("/api/tasks", json=task_payload).json()["id"]
        client.delete(f"/api/tasks/{first}")
        second = client.post("/api/tasks", json=task_payload).json()["id"]
        assert second != first

    def test_toggle_nonexistent_task(self, client):
        """Test toggling a task that doesn't exist."""
        response = client.patch("/api/tasks/task-999")
        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()

    def test_delete_nonexistent_task(self, client):
        """Test deleting a task that doesn't exist."""
        response = client.delete("/api/tasks/task-999")
        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()


class TestPurchaseOrdersEndpoints:
    """Test suite for purchase order endpoints."""

    def test_create_purchase_order(self, client, po_payload):
        """Test creating a purchase order for a backlog item."""
        response = client.post("/api/purchase-orders", json=po_payload)
        assert response.status_code == 201

        po = response.json()
        assert po["id"] == "PO-0001"
        assert po["backlog_item_id"] == "1"
        assert po["supplier_name"] == "Acme Filters"
        assert po["quantity"] == 350
        assert abs(po["unit_cost"] - 12.5) < 0.01
        assert po["status"] == "pending"
        assert "T" in po["created_date"]
        assert po["notes"] == "Rush"

    def test_get_purchase_order_by_backlog_item(self, client, po_payload):
        """Test fetching a created purchase order by its backlog item id."""
        created = client.post("/api/purchase-orders", json=po_payload).json()

        response = client.get("/api/purchase-orders/1")
        assert response.status_code == 200
        assert response.json() == created

    def test_backlog_reports_purchase_order(self, client, po_payload):
        """Test that /api/backlog flags an item once it has a purchase order."""
        def flag(item_id):
            backlog = client.get("/api/backlog").json()
            return next(b for b in backlog if b["id"] == item_id)["has_purchase_order"]

        assert flag("1") is False
        client.post("/api/purchase-orders", json=po_payload)
        assert flag("1") is True

    def test_create_duplicate_purchase_order(self, client, po_payload):
        """Test that a second purchase order for the same item is rejected."""
        client.post("/api/purchase-orders", json=po_payload)
        response = client.post("/api/purchase-orders", json=po_payload)
        assert response.status_code == 409

    def test_create_purchase_order_unknown_backlog_item(self, client, po_payload):
        """Test creating a purchase order for a backlog item that doesn't exist."""
        response = client.post(
            "/api/purchase-orders", json={**po_payload, "backlog_item_id": "999"}
        )
        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()

    @pytest.mark.parametrize("override", [
        {"quantity": 0},
        {"quantity": -5},
        {"unit_cost": -1},
        {"supplier_name": "  "},
    ])
    def test_create_purchase_order_invalid_values(self, client, po_payload, override):
        """Test that invalid quantity, cost or supplier is rejected."""
        response = client.post("/api/purchase-orders", json={**po_payload, **override})
        assert response.status_code == 400

    def test_get_nonexistent_purchase_order(self, client):
        """Test getting a purchase order for an item that has none."""
        response = client.get("/api/purchase-orders/1")
        assert response.status_code == 404
