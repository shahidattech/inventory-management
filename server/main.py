import os
import re
import uuid
from datetime import date, datetime, timedelta
from typing import List, Literal, Optional

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from mock_data import inventory_items, orders, demand_forecasts, backlog_items, spending_summary, monthly_spending, category_spending, recent_transactions
import store

app = FastAPI(title="Factory Inventory Management System")

# Quarters arrive as "Q<1-4>-<YYYY>" and are expanded to their three months for any year,
# so the filter keeps working when the dataset moves past 2025.
QUARTER_PATTERN = re.compile(r'^Q([1-4])-(\d{4})$')

def quarter_months(quarter: str) -> Optional[List[str]]:
    """Return ['YYYY-MM', ...] for a quarter like 'Q3-2025', or None if it is not a quarter."""
    match = QUARTER_PATTERN.match(quarter)
    if not match:
        return None
    q, year = int(match.group(1)), match.group(2)
    first_month = (q - 1) * 3 + 1
    return [f"{year}-{m:02d}" for m in range(first_month, first_month + 3)]

def filter_by_month(items: list, month: Optional[str]) -> list:
    """Filter items by month/quarter based on order_date field"""
    if not month or month == 'all':
        return items

    if month.startswith('Q'):
        # Handle quarters
        months = quarter_months(month)
        if months:
            return [item for item in items if any(m in item.get('order_date', '') for m in months)]
    else:
        # Direct month match
        return [item for item in items if month in item.get('order_date', '')]

    return items

def apply_filters(items: list, warehouse: Optional[str] = None, category: Optional[str] = None,
                 status: Optional[str] = None) -> list:
    """Apply common filters to a list of items"""
    filtered = items

    if warehouse and warehouse != 'all':
        filtered = [item for item in filtered if item.get('warehouse') == warehouse]

    if category and category != 'all':
        filtered = [item for item in filtered if item.get('category', '').lower() == category.lower()]

    if status and status != 'all':
        filtered = [item for item in filtered if item.get('status', '').lower() == status.lower()]

    return filtered

# CORS: only the origins listed in CORS_ORIGINS (comma-separated) may call the API from a browser.
# The default covers the Vite dev server. In dev the client normally goes through Vite's /api proxy
# (same origin), so CORS only matters when the frontend is served from somewhere else.
# No cookies or auth headers are used, so credentials stay disabled.
CORS_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
)

# Data models
class InventoryItem(BaseModel):
    id: str
    sku: str
    name: str
    category: str
    warehouse: str
    quantity_on_hand: int
    reorder_point: int
    unit_cost: float
    location: str
    last_updated: str

class Order(BaseModel):
    id: str
    order_number: str
    customer: str
    items: List[dict]
    status: str
    order_date: str
    expected_delivery: str
    total_value: float
    actual_delivery: Optional[str] = None
    warehouse: Optional[str] = None
    category: Optional[str] = None

class DemandForecast(BaseModel):
    id: str
    item_sku: str
    item_name: str
    current_demand: int
    forecasted_demand: int
    trend: str
    period: str
    unit_cost: float
    lead_time_days: int

class BacklogItem(BaseModel):
    id: str
    order_id: str
    item_sku: str
    item_name: str
    quantity_needed: int
    quantity_available: int
    days_delayed: int
    priority: str
    has_purchase_order: Optional[bool] = False
    purchase_order_id: Optional[str] = None

class PurchaseOrder(BaseModel):
    id: str
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    status: str
    created_date: str
    notes: Optional[str] = None

class CreatePurchaseOrderRequest(BaseModel):
    backlog_item_id: str
    supplier_name: str = Field(min_length=1, max_length=200)
    quantity: int = Field(gt=0)
    unit_cost: float = Field(gt=0)
    expected_delivery_date: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    notes: Optional[str] = Field(default=None, max_length=2000)

class RestockLine(BaseModel):
    sku: str
    name: str
    quantity: int
    unit_cost: float
    line_total: float
    lead_time_days: int
    trend: str
    partial: bool

class RestockPlan(BaseModel):
    budget: float
    max_budget: float
    total_cost: float
    items: List[RestockLine]
    unfunded: List[RestockLine]

class CreateRestockOrderRequest(BaseModel):
    budget: float = Field(gt=0)

class RestockOrder(BaseModel):
    id: str
    items: List[RestockLine]
    total_cost: float
    budget: float
    order_date: str
    lead_time_days: int
    expected_delivery: str
    status: str

class Task(BaseModel):
    id: str
    title: str
    priority: Literal['high', 'medium', 'low']
    dueDate: str
    status: Literal['pending', 'completed']
    created_date: str

class CreateTaskRequest(BaseModel):
    # Field names match what TasksModal.vue sends (camelCase dueDate).
    title: str = Field(min_length=1, max_length=200)
    priority: Literal['high', 'medium', 'low'] = 'medium'
    dueDate: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')

# API endpoints
@app.get("/")
def root():
    return {"message": "Factory Inventory Management System API", "version": "1.0.0"}

@app.get("/api/inventory", response_model=List[InventoryItem])
def get_inventory(
    warehouse: Optional[str] = None,
    category: Optional[str] = None
):
    """Get all inventory items with optional filtering"""
    return apply_filters(inventory_items, warehouse, category)

@app.get("/api/inventory/{item_id}", response_model=InventoryItem)
def get_inventory_item(item_id: str):
    """Get a specific inventory item"""
    item = next((item for item in inventory_items if item["id"] == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    return item

@app.get("/api/orders", response_model=List[Order])
def get_orders(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get all orders with optional filtering"""
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)
    return filtered_orders

@app.get("/api/orders/{order_id}", response_model=Order)
def get_order(order_id: str):
    """Get a specific order"""
    order = next((order for order in orders if order["id"] == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order

@app.get("/api/demand", response_model=List[DemandForecast])
def get_demand_forecasts():
    """Get demand forecasts"""
    return demand_forecasts

@app.get("/api/backlog", response_model=List[BacklogItem])
def get_backlog():
    """Get backlog items with purchase order status"""
    # Add has_purchase_order flag to each backlog item
    result = []
    for item in backlog_items:
        item_dict = dict(item)
        # Check if this backlog item has a purchase order
        po = store.purchase_orders.find(backlog_item_id=item["id"])
        item_dict["has_purchase_order"] = po is not None
        # The dashboard toggles "Create PO" / "View PO" on this id.
        item_dict["purchase_order_id"] = po["id"] if po else None
        result.append(item_dict)
    return result

@app.get("/api/dashboard/summary")
def get_dashboard_summary(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get summary statistics for dashboard with optional filtering"""
    # Filter inventory
    filtered_inventory = apply_filters(inventory_items, warehouse, category)

    # Filter orders
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)

    total_inventory_value = sum(item["quantity_on_hand"] * item["unit_cost"] for item in filtered_inventory)
    low_stock_items = len([item for item in filtered_inventory if item["quantity_on_hand"] <= item["reorder_point"]])
    pending_orders = len([order for order in filtered_orders if order["status"] in ["Processing", "Backordered"]])
    total_backlog_items = len(backlog_items)

    return {
        "total_inventory_value": round(total_inventory_value, 2),
        "low_stock_items": low_stock_items,
        "pending_orders": pending_orders,
        "total_backlog_items": total_backlog_items,
        "total_orders_value": sum(order["total_value"] for order in filtered_orders)
    }

@app.get("/api/spending/summary")
def get_spending_summary():
    """Get spending summary statistics"""
    return spending_summary

@app.get("/api/spending/monthly")
def get_monthly_spending():
    """Get monthly spending breakdown"""
    return monthly_spending

@app.get("/api/spending/categories")
def get_category_spending():
    """Get spending by category"""
    return category_spending

@app.get("/api/spending/transactions")
def get_recent_transactions():
    """Get recent transactions"""
    return recent_transactions

@app.get("/api/reports/quarterly")
def get_quarterly_reports():
    """Get quarterly performance reports"""
    # Calculate quarterly statistics from orders
    quarters = {}

    for order in orders:
        order_date = order.get('order_date', '')
        # Determine quarter
        if '2025-01' in order_date or '2025-02' in order_date or '2025-03' in order_date:
            quarter = 'Q1-2025'
        elif '2025-04' in order_date or '2025-05' in order_date or '2025-06' in order_date:
            quarter = 'Q2-2025'
        elif '2025-07' in order_date or '2025-08' in order_date or '2025-09' in order_date:
            quarter = 'Q3-2025'
        elif '2025-10' in order_date or '2025-11' in order_date or '2025-12' in order_date:
            quarter = 'Q4-2025'
        else:
            continue

        if quarter not in quarters:
            quarters[quarter] = {
                'quarter': quarter,
                'total_orders': 0,
                'total_revenue': 0,
                'delivered_orders': 0,
                'avg_order_value': 0
            }

        quarters[quarter]['total_orders'] += 1
        quarters[quarter]['total_revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            quarters[quarter]['delivered_orders'] += 1

    # Calculate averages and fulfillment rate
    result = []
    for q, data in quarters.items():
        if data['total_orders'] > 0:
            data['avg_order_value'] = round(data['total_revenue'] / data['total_orders'], 2)
            data['fulfillment_rate'] = round((data['delivered_orders'] / data['total_orders']) * 100, 1)
        result.append(data)

    # Sort by quarter
    result.sort(key=lambda x: x['quarter'])
    return result

@app.get("/api/reports/monthly-trends")
def get_monthly_trends():
    """Get month-over-month trends"""
    months = {}

    for order in orders:
        order_date = order.get('order_date', '')
        if not order_date:
            continue

        # Extract month (format: YYYY-MM-DD)
        month = order_date[:7]  # Gets YYYY-MM

        if month not in months:
            months[month] = {
                'month': month,
                'order_count': 0,
                'revenue': 0,
                'delivered_count': 0
            }

        months[month]['order_count'] += 1
        months[month]['revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            months[month]['delivered_count'] += 1

    # Convert to list and sort
    result = list(months.values())
    result.sort(key=lambda x: x['month'])
    return result

# ---------- Purchase orders (persisted via store) ----------

@app.post("/api/purchase-orders", response_model=PurchaseOrder, status_code=201)
def create_purchase_order(request: CreatePurchaseOrderRequest):
    """Create a purchase order for a backlog item. One PO per backlog item."""
    if not any(item["id"] == request.backlog_item_id for item in backlog_items):
        raise HTTPException(status_code=404, detail=f"Backlog item {request.backlog_item_id} not found")
    if store.purchase_orders.find(backlog_item_id=request.backlog_item_id):
        raise HTTPException(status_code=409, detail=f"Backlog item {request.backlog_item_id} already has a purchase order")

    po = {
        "id": f"PO-{uuid.uuid4().hex[:8].upper()}",
        **request.model_dump(),
        "status": "pending",
        "created_date": datetime.now().isoformat(timespec="seconds"),
    }
    return store.purchase_orders.insert(po)

@app.get("/api/purchase-orders/{backlog_item_id}", response_model=PurchaseOrder)
def get_purchase_order_by_backlog_item(backlog_item_id: str):
    """Get the purchase order raised for a backlog item."""
    po = store.purchase_orders.find(backlog_item_id=backlog_item_id)
    if not po:
        raise HTTPException(status_code=404, detail=f"No purchase order for backlog item {backlog_item_id}")
    return po

# ---------- Tasks (persisted via store) ----------
# The UI merges these with the mock user's hard-coded tasks (numeric ids), so API task ids
# are prefixed strings to guarantee they never collide.

@app.get("/api/tasks", response_model=List[Task])
def get_tasks():
    """List tasks, newest first."""
    return store.tasks.all()

@app.post("/api/tasks", response_model=Task, status_code=201)
def create_task(request: CreateTaskRequest):
    """Create a pending task."""
    task = {
        "id": f"task-{uuid.uuid4().hex[:12]}",
        "title": request.title.strip(),
        "priority": request.priority,
        "dueDate": request.dueDate,
        "status": "pending",
        "created_date": datetime.now().isoformat(timespec="seconds"),
    }
    return store.tasks.insert(task, at_start=True)

@app.patch("/api/tasks/{task_id}", response_model=Task)
def toggle_task(task_id: str):
    """Flip a task between pending and completed (the client sends no body)."""
    task = store.tasks.find(id=task_id)
    if not task:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
    new_status = "pending" if task["status"] == "completed" else "completed"
    return store.tasks.update(task_id, {"status": new_status})

@app.delete("/api/tasks/{task_id}", status_code=204)
def delete_task(task_id: str):
    """Delete a task."""
    if not store.tasks.delete(task_id):
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
    return Response(status_code=204)

# ---------- Restocking ----------

def _cents(amount: float) -> int:
    # Budget math runs in integer cents so float drift can't push a plan over budget.
    return int(round(amount * 100))

def restock_candidates() -> List[dict]:
    """Forecast items worth restocking, in the order the budget is spent on them.

    Quantity is the expected growth in demand (forecast minus current); items with no growth are skipped.
    Rising-trend items come first, then the ones with the most money at stake, then SKU for a stable order.
    """
    candidates = []
    for f in demand_forecasts:
        gap = f["forecasted_demand"] - f["current_demand"]
        if gap <= 0:
            continue
        candidates.append({**f, "gap": gap})
    candidates.sort(key=lambda c: (c["trend"] != "increasing", -c["gap"] * c["unit_cost"], c["item_sku"]))
    return candidates

def _line(c: dict, quantity: int) -> dict:
    return {
        "sku": c["item_sku"],
        "name": c["item_name"],
        "quantity": quantity,
        "unit_cost": c["unit_cost"],
        "line_total": round(quantity * c["unit_cost"], 2),
        "lead_time_days": c["lead_time_days"],
        "trend": c["trend"],
        "partial": quantity < c["gap"],
    }

def restock_plan(budget: float) -> dict:
    """Spend the budget greedily over restock_candidates().

    An item that doesn't fully fit is bought partially (as many whole units as remain affordable);
    items too expensive for even one unit are skipped so cheaper items further down can still be funded.
    """
    candidates = restock_candidates()
    remaining = _cents(budget)
    items, unfunded = [], []
    for c in candidates:
        unit = _cents(c["unit_cost"])
        quantity = min(c["gap"], remaining // unit)
        if quantity > 0:
            items.append(_line(c, quantity))
            remaining -= quantity * unit
        if quantity < c["gap"]:
            # Show what is still missing so the user sees what a bigger budget would buy
            unfunded.append(_line(c, c["gap"] - quantity))
    return {
        "budget": round(budget, 2),
        "max_budget": round(sum(c["gap"] * c["unit_cost"] for c in candidates), 2),
        "total_cost": round(sum(i["line_total"] for i in items), 2),
        "items": items,
        "unfunded": unfunded,
    }

@app.get("/api/restocking/recommendations", response_model=RestockPlan)
def get_restock_recommendations(budget: float = 0):
    """Recommend forecast items to restock within a budget (USD)."""
    if budget < 0:
        raise HTTPException(status_code=400, detail="Budget cannot be negative")
    return restock_plan(budget)

@app.post("/api/restock-orders", response_model=RestockOrder, status_code=201)
def create_restock_order(request: CreateRestockOrderRequest):
    """Place a restocking order.

    The server recomputes the plan from the budget rather than trusting client-sent lines,
    so prices and quantities always match the recommendation logic.
    """
    plan = restock_plan(request.budget)
    if not plan["items"]:
        raise HTTPException(status_code=400, detail="Budget is too small to restock any item")

    # The order is complete only when its slowest item arrives
    lead_time = max(item["lead_time_days"] for item in plan["items"])
    today = date.today()
    order = {
        "id": f"RST-{uuid.uuid4().hex[:8].upper()}",
        "items": plan["items"],
        "total_cost": plan["total_cost"],
        "budget": plan["budget"],
        "order_date": today.isoformat(),
        "lead_time_days": lead_time,
        "expected_delivery": (today + timedelta(days=lead_time)).isoformat(),
        "status": "Submitted",
    }
    return store.restock_orders.insert(order, at_start=True)

@app.get("/api/restock-orders", response_model=List[RestockOrder])
def get_restock_orders():
    """List submitted restocking orders, newest first."""
    return store.restock_orders.all()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)
