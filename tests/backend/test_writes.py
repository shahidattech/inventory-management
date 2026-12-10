"""
Tests for the write endpoints: tasks and purchase orders, plus quarter filtering.
"""
import json

import store
from main import quarter_months


VALID_PO = {
    "backlog_item_id": None,  # filled in from the real backlog per test
    "supplier_name": "Acme Components",
    "quantity": 50,
    "unit_cost": 12.5,
    "expected_delivery_date": "2025-11-01",
    "notes": "Rush",
}


def first_backlog_id(client):
    return client.get("/api/backlog").json()[0]["id"]


class TestTasks:
    def test_list_starts_empty(self, client):
        response = client.get("/api/tasks")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_task(self, client):
        response = client.post("/api/tasks", json={"title": "  Count bins ", "priority": "high", "dueDate": "2025-10-15"})
        assert response.status_code == 201
        task = response.json()
        assert task["id"].startswith("task-")
        assert task["title"] == "Count bins"
        assert task["status"] == "pending"
        assert client.get("/api/tasks").json()[0]["id"] == task["id"]

    def test_newest_task_first(self, client):
        client.post("/api/tasks", json={"title": "first", "dueDate": "2025-10-15"})
        client.post("/api/tasks", json={"title": "second", "dueDate": "2025-10-15"})
        assert [t["title"] for t in client.get("/api/tasks").json()] == ["second", "first"]

    def test_create_task_validation(self, client):
        assert client.post("/api/tasks", json={"title": "", "dueDate": "2025-10-15"}).status_code == 422
        assert client.post("/api/tasks", json={"title": "x", "dueDate": "15/10/2025"}).status_code == 422
        assert client.post("/api/tasks", json={"title": "x", "dueDate": "2025-10-15", "priority": "urgent"}).status_code == 422

    def test_toggle_task(self, client):
        task_id = client.post("/api/tasks", json={"title": "x", "dueDate": "2025-10-15"}).json()["id"]
        assert client.patch(f"/api/tasks/{task_id}").json()["status"] == "completed"
        assert client.patch(f"/api/tasks/{task_id}").json()["status"] == "pending"

    def test_delete_task(self, client):
        task_id = client.post("/api/tasks", json={"title": "x", "dueDate": "2025-10-15"}).json()["id"]
        assert client.delete(f"/api/tasks/{task_id}").status_code == 204
        assert client.get("/api/tasks").json() == []
        assert client.delete(f"/api/tasks/{task_id}").status_code == 404

    def test_unknown_task_404(self, client):
        assert client.patch("/api/tasks/task-missing").status_code == 404

    def test_tasks_persist_to_disk(self, client):
        client.post("/api/tasks", json={"title": "saved", "dueDate": "2025-10-15"})
        on_disk = json.loads(store.tasks.path.read_text())
        assert on_disk[0]["title"] == "saved"


class TestPurchaseOrders:
    def test_create_and_fetch(self, client):
        backlog_id = first_backlog_id(client)
        response = client.post("/api/purchase-orders", json={**VALID_PO, "backlog_item_id": backlog_id})
        assert response.status_code == 201
        po = response.json()
        assert po["id"].startswith("PO-")
        assert po["status"] == "pending"

        fetched = client.get(f"/api/purchase-orders/{backlog_id}")
        assert fetched.status_code == 200
        assert fetched.json()["id"] == po["id"]

    def test_backlog_reflects_po(self, client):
        backlog_id = first_backlog_id(client)
        po_id = client.post("/api/purchase-orders", json={**VALID_PO, "backlog_item_id": backlog_id}).json()["id"]
        item = next(i for i in client.get("/api/backlog").json() if i["id"] == backlog_id)
        assert item["has_purchase_order"] is True
        assert item["purchase_order_id"] == po_id

    def test_duplicate_po_rejected(self, client):
        backlog_id = first_backlog_id(client)
        client.post("/api/purchase-orders", json={**VALID_PO, "backlog_item_id": backlog_id})
        assert client.post("/api/purchase-orders", json={**VALID_PO, "backlog_item_id": backlog_id}).status_code == 409

    def test_unknown_backlog_item(self, client):
        assert client.post("/api/purchase-orders", json={**VALID_PO, "backlog_item_id": "nope"}).status_code == 404
        assert client.get("/api/purchase-orders/nope").status_code == 404

    def test_po_validation(self, client):
        backlog_id = first_backlog_id(client)
        for bad in ({"quantity": 0}, {"unit_cost": -1}, {"supplier_name": ""}, {"expected_delivery_date": "soon"}):
            payload = {**VALID_PO, "backlog_item_id": backlog_id, **bad}
            assert client.post("/api/purchase-orders", json=payload).status_code == 422, bad


class TestQuarterFilter:
    def test_quarter_months_any_year(self):
        assert quarter_months("Q1-2025") == ["2025-01", "2025-02", "2025-03"]
        assert quarter_months("Q4-2026") == ["2026-10", "2026-11", "2026-12"]
        assert quarter_months("Q5-2025") is None
        assert quarter_months("2025-01") is None

    def test_quarter_filter_matches_months(self, client):
        q3 = client.get("/api/orders?month=Q3-2025").json()
        by_month = sum(len(client.get(f"/api/orders?month=2025-0{m}").json()) for m in (7, 8, 9))
        assert len(q3) == by_month


class TestCors:
    def test_allowed_origin(self, client):
        response = client.get("/api/tasks", headers={"Origin": "http://localhost:3000"})
        assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"

    def test_disallowed_origin(self, client):
        response = client.get("/api/tasks", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in response.headers
