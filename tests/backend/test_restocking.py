"""
Tests for budget-based restocking: recommendations and restock orders.
"""
from datetime import date, timedelta

import pytest


def recommend(client, budget):
    response = client.get(f"/api/restocking/recommendations?budget={budget}")
    assert response.status_code == 200
    return response.json()


@pytest.fixture
def max_budget(client):
    return recommend(client, 0)["max_budget"]


class TestRecommendations:
    def test_zero_budget_is_empty(self, client):
        plan = recommend(client, 0)
        assert plan["items"] == []
        assert plan["total_cost"] == 0
        assert plan["max_budget"] > 0

    @pytest.mark.parametrize("budget", [1, 50, 500, 1500, 2500, 3900])
    def test_never_exceeds_budget(self, client, budget):
        plan = recommend(client, budget)
        assert plan["total_cost"] <= budget
        assert plan["total_cost"] == pytest.approx(sum(i["line_total"] for i in plan["items"]))

    def test_max_budget_buys_everything(self, client, max_budget):
        plan = recommend(client, max_budget)
        assert plan["total_cost"] == pytest.approx(max_budget)
        assert plan["unfunded"] == []
        assert not any(i["partial"] for i in plan["items"])

    def test_only_growing_demand_is_recommended(self, client, max_budget):
        demand = {d["item_sku"]: d for d in client.get("/api/demand").json()}
        for item in recommend(client, max_budget)["items"]:
            d = demand[item["sku"]]
            assert item["quantity"] == d["forecasted_demand"] - d["current_demand"]
        # MTR-304 has falling demand (forecast below current) so it is never restocked
        assert "MTR-304" not in {i["sku"] for i in recommend(client, max_budget)["items"]}

    def test_increasing_trend_first(self, client, max_budget):
        trends = [i["trend"] for i in recommend(client, max_budget)["items"]]
        first_other = next(i for i, t in enumerate(trends) if t != "increasing")
        assert all(t == "increasing" for t in trends[:first_other])
        assert "increasing" not in trends[first_other:]

    def test_partial_fill(self, client, max_budget):
        first = recommend(client, max_budget)["items"][0]
        budget = first["line_total"] / 2
        plan = recommend(client, budget)
        assert len(plan["items"]) == 1
        line = plan["items"][0]
        assert line["sku"] == first["sku"]
        assert line["partial"] is True
        assert line["quantity"] == int(budget // first["unit_cost"])
        assert plan["unfunded"][0]["quantity"] == first["quantity"] - line["quantity"]

    def test_negative_budget_rejected(self, client):
        assert client.get("/api/restocking/recommendations?budget=-5").status_code == 400


class TestRestockOrders:
    def test_list_starts_empty(self, client):
        assert client.get("/api/restock-orders").json() == []

    def test_place_order_matches_plan(self, client):
        plan = recommend(client, 2000)
        response = client.post("/api/restock-orders", json={"budget": 2000})
        assert response.status_code == 201
        order = response.json()
        assert order["id"].startswith("RST-")
        assert order["status"] == "Submitted"
        assert order["items"] == plan["items"]
        assert order["total_cost"] == plan["total_cost"]

    def test_lead_time_is_slowest_item(self, client, max_budget):
        order = client.post("/api/restock-orders", json={"budget": max_budget}).json()
        assert order["lead_time_days"] == max(i["lead_time_days"] for i in order["items"])
        expected = date.fromisoformat(order["order_date"]) + timedelta(days=order["lead_time_days"])
        assert order["expected_delivery"] == expected.isoformat()

    def test_orders_listed_newest_first(self, client):
        first = client.post("/api/restock-orders", json={"budget": 100}).json()["id"]
        second = client.post("/api/restock-orders", json={"budget": 200}).json()["id"]
        assert [o["id"] for o in client.get("/api/restock-orders").json()] == [second, first]

    def test_budget_too_small(self, client):
        response = client.post("/api/restock-orders", json={"budget": 0.5})
        assert response.status_code == 400

    def test_invalid_budget(self, client):
        assert client.post("/api/restock-orders", json={"budget": 0}).status_code == 422
        assert client.post("/api/restock-orders", json={}).status_code == 422
