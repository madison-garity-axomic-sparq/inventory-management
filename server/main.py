from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Literal, Optional
import threading
from datetime import datetime, timedelta
from pydantic import BaseModel, Field
from mock_data import inventory_items, orders, demand_forecasts, backlog_items, spending_summary, monthly_spending, category_spending, recent_transactions, purchase_orders

app = FastAPI(title="Factory Inventory Management System")

# Quarter mapping for date filtering
QUARTER_MAP = {
    'Q1-2025': ['2025-01', '2025-02', '2025-03'],
    'Q2-2025': ['2025-04', '2025-05', '2025-06'],
    'Q3-2025': ['2025-07', '2025-08', '2025-09'],
    'Q4-2025': ['2025-10', '2025-11', '2025-12']
}

def filter_by_month(items: list, month: Optional[str]) -> list:
    """Filter items by month/quarter based on order_date field"""
    if not month or month == 'all':
        return items

    if month.startswith('Q'):
        # Handle quarters
        if month in QUARTER_MAP:
            months = QUARTER_MAP[month]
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

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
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

class QuarterlyReport(BaseModel):
    quarter: str
    total_orders: int
    total_revenue: float
    delivered_orders: int
    avg_order_value: float
    fulfillment_rate: float

class MonthlyTrend(BaseModel):
    month: str
    order_count: int
    revenue: float
    delivered_count: int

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
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    notes: Optional[str] = None

class RestockOrderItem(BaseModel):
    sku: str
    name: str
    quantity: int
    unit_cost: float
    lead_time_days: int

class RestockRequestItem(BaseModel):
    # Only the SKU and quantity are taken from the client. Any name, unit_cost
    # or lead_time_days it also sends are ignored (Pydantic drops extra fields)
    # and looked up from the demand forecast data instead.
    sku: str
    quantity: int

class CreateRestockOrderRequest(BaseModel):
    items: List[RestockRequestItem]
    budget: float = Field(ge=0)

class RestockOrder(BaseModel):
    id: str
    order_number: str
    items: List[RestockOrderItem]
    total_value: float
    budget: float
    status: str
    submitted_date: str
    lead_time_days: int
    expected_delivery: str

class Task(BaseModel):
    id: str
    title: str
    priority: str
    dueDate: str
    status: str

class CreateTaskRequest(BaseModel):
    # camelCase dueDate matches the shape the client's TasksModal already uses
    # for its built-in mock tasks, so API tasks and mock tasks render alike.
    title: str = Field(min_length=1)
    priority: Literal["high", "medium", "low"] = "medium"
    dueDate: str = Field(min_length=1)

# User tasks and purchase orders, like restock orders below, live only in
# memory and are cleared when the server restarts.
tasks: list = []
tasks_lock = threading.Lock()
# Counter instead of len(tasks): tasks can be deleted, so a length-based id
# could be handed out twice.
task_counter = 0
purchase_orders_lock = threading.Lock()

# Submitted restock orders live only in memory, like the rest of the mock data,
# so they are cleared whenever the server restarts.
restock_orders: list = []
# FastAPI runs sync endpoints in a threadpool, so numbering and appending a new
# order must happen under a lock or two concurrent POSTs could share an id.
restock_orders_lock = threading.Lock()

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
        has_po = any(po["backlog_item_id"] == item["id"] for po in purchase_orders)
        item_dict["has_purchase_order"] = has_po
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

def _report_orders(warehouse, category, status, month):
    """Orders the report endpoints aggregate: the global filters applied the
    same way as /api/orders, so reports match the rest of the app."""
    filtered = apply_filters(orders, warehouse, category, status)
    return filter_by_month(filtered, month)

def _is_delivered(order: dict) -> bool:
    return order.get('status', '').lower() == 'delivered'

@app.get("/api/reports/quarterly", response_model=List[QuarterlyReport])
def get_quarterly_reports(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get quarterly performance reports, with the same optional filters as /api/orders"""
    # Month -> quarter lookup built from QUARTER_MAP, so quarters are defined in one place
    quarter_of_month = {m: q for q, months in QUARTER_MAP.items() for m in months}
    quarters = {}

    for order in _report_orders(warehouse, category, status, month):
        quarter = quarter_of_month.get(order.get('order_date', '')[:7])
        if quarter is None:
            continue
        data = quarters.setdefault(quarter, {
            'quarter': quarter, 'total_orders': 0, 'total_revenue': 0.0, 'delivered_orders': 0,
        })
        data['total_orders'] += 1
        data['total_revenue'] += order.get('total_value', 0)
        if _is_delivered(order):
            data['delivered_orders'] += 1

    result = []
    for data in quarters.values():
        # A quarter only exists here once it has an order, so total_orders > 0
        data['avg_order_value'] = round(data['total_revenue'] / data['total_orders'], 2)
        data['fulfillment_rate'] = round(data['delivered_orders'] / data['total_orders'] * 100, 1)
        # Summing floats leaves noise like 8653365.000000001; money is reported in cents
        data['total_revenue'] = round(data['total_revenue'], 2)
        result.append(data)

    result.sort(key=lambda x: x['quarter'])
    return result

@app.get("/api/reports/monthly-trends", response_model=List[MonthlyTrend])
def get_monthly_trends(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get month-over-month trends, with the same optional filters as /api/orders"""
    months = {}

    for order in _report_orders(warehouse, category, status, month):
        order_month = order.get('order_date', '')[:7]  # YYYY-MM
        if not order_month:
            continue
        data = months.setdefault(order_month, {
            'month': order_month, 'order_count': 0, 'revenue': 0.0, 'delivered_count': 0,
        })
        data['order_count'] += 1
        data['revenue'] += order.get('total_value', 0)
        if _is_delivered(order):
            data['delivered_count'] += 1

    result = sorted(months.values(), key=lambda x: x['month'])
    for data in result:
        data['revenue'] = round(data['revenue'], 2)
    return result

@app.post("/api/restock-orders", response_model=RestockOrder, status_code=201)
def create_restock_order(request: CreateRestockOrderRequest):
    """Submit a restocking order built from demand forecast recommendations"""
    if not request.items:
        raise HTTPException(status_code=400, detail="Restock order must contain at least one item")
    if any(item.quantity <= 0 for item in request.items):
        raise HTTPException(status_code=400, detail="Item quantities must be greater than zero")

    skus = [item.sku for item in request.items]
    if len(skus) != len(set(skus)):
        raise HTTPException(status_code=400, detail="Each SKU may appear only once per order")

    # Price and lead time come from the server's forecast data, never from the
    # request, so a client can't lower costs to slip an order under budget.
    forecasts_by_sku = {f["item_sku"]: f for f in demand_forecasts}
    unknown = [sku for sku in skus if sku not in forecasts_by_sku]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown SKU(s): {', '.join(unknown)}")

    items = []
    for item in request.items:
        forecast = forecasts_by_sku[item.sku]
        items.append({
            "sku": item.sku,
            "name": forecast["item_name"],
            "quantity": item.quantity,
            "unit_cost": forecast["unit_cost"],
            "lead_time_days": forecast["lead_time_days"],
        })

    # Compare in whole cents: rounding a float total first could let an order
    # a fraction of a cent over budget pass, and float sums can drift.
    total_cents = sum(round(i["quantity"] * i["unit_cost"] * 100) for i in items)
    if total_cents > round(request.budget * 100):
        raise HTTPException(
            status_code=400,
            detail=f"Order total {total_cents / 100:.2f} exceeds budget {request.budget:.2f}"
        )

    # Items ship together, so the order arrives when its slowest item does.
    lead_time_days = max(i["lead_time_days"] for i in items)
    submitted = datetime.now().replace(microsecond=0)

    with restock_orders_lock:
        # Sequential numbering from the count so far; orders are never deleted
        # while the server runs, so the count only grows.
        sequence = len(restock_orders) + 1
        order = {
            "id": f"rst-{sequence}",
            "order_number": f"RST-{submitted.year}-{sequence:04d}",
            "items": items,
            "total_value": total_cents / 100,
            "budget": request.budget,
            "status": "Submitted",
            "submitted_date": submitted.isoformat(),
            "lead_time_days": lead_time_days,
            "expected_delivery": (submitted + timedelta(days=lead_time_days)).isoformat(),
        }
        restock_orders.append(order)
    return order

@app.get("/api/restock-orders", response_model=List[RestockOrder])
def get_restock_orders():
    """Get submitted restock orders, newest first"""
    return list(reversed(restock_orders))

@app.get("/api/tasks", response_model=List[Task])
def get_tasks():
    """Get user-created tasks, newest first"""
    return list(reversed(tasks))

@app.post("/api/tasks", response_model=Task, status_code=201)
def create_task(request: CreateTaskRequest):
    """Create a task"""
    global task_counter
    title = request.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Task title must not be blank")
    with tasks_lock:
        task_counter += 1
        # String ids prefixed with "task-" can't collide with the client's
        # built-in mock tasks, which use small integer ids.
        task = {
            "id": f"task-{task_counter}",
            "title": title,
            "priority": request.priority,
            "dueDate": request.dueDate,
            "status": "pending",
        }
        tasks.append(task)
    return task

def _find_task(task_id: str) -> dict:
    task = next((t for t in tasks if t["id"] == task_id), None)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task

@app.patch("/api/tasks/{task_id}", response_model=Task)
def toggle_task(task_id: str):
    """Toggle a task between pending and completed"""
    with tasks_lock:
        task = _find_task(task_id)
        task["status"] = "completed" if task["status"] == "pending" else "pending"
        return task

@app.delete("/api/tasks/{task_id}", status_code=204)
def delete_task(task_id: str):
    """Delete a task"""
    with tasks_lock:
        tasks.remove(_find_task(task_id))

@app.post("/api/purchase-orders", response_model=PurchaseOrder, status_code=201)
def create_purchase_order(request: CreatePurchaseOrderRequest):
    """Create a purchase order for a backlog (shortage) item"""
    if not any(b["id"] == request.backlog_item_id for b in backlog_items):
        raise HTTPException(status_code=404, detail="Backlog item not found")
    if not request.supplier_name.strip():
        raise HTTPException(status_code=400, detail="Supplier name must not be blank")
    if request.quantity <= 0:
        raise HTTPException(status_code=400, detail="Quantity must be greater than zero")
    if request.unit_cost < 0:
        raise HTTPException(status_code=400, detail="Unit cost must not be negative")

    with purchase_orders_lock:
        # One PO per backlog item: /api/backlog reports has_purchase_order and
        # the GET below looks a PO up by backlog item, so a second would be
        # unreachable.
        if any(po["backlog_item_id"] == request.backlog_item_id for po in purchase_orders):
            raise HTTPException(status_code=409, detail="This backlog item already has a purchase order")
        po = {
            "id": f"PO-{len(purchase_orders) + 1:04d}",
            "backlog_item_id": request.backlog_item_id,
            "supplier_name": request.supplier_name.strip(),
            "quantity": request.quantity,
            "unit_cost": request.unit_cost,
            "expected_delivery_date": request.expected_delivery_date,
            "status": "pending",
            "created_date": datetime.now().replace(microsecond=0).isoformat(),
            "notes": request.notes,
        }
        # Appending to the list shared with mock_data makes /api/backlog
        # report has_purchase_order for this item straight away.
        purchase_orders.append(po)
    return po

@app.get("/api/purchase-orders/{backlog_item_id}", response_model=PurchaseOrder)
def get_purchase_order_by_backlog_item(backlog_item_id: str):
    """Get the purchase order for a backlog item"""
    po = next((p for p in purchase_orders if p["backlog_item_id"] == backlog_item_id), None)
    if po is None:
        raise HTTPException(status_code=404, detail="No purchase order for this backlog item")
    return po

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)
