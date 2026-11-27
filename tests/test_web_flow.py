"""Benchmark scenario driven through the HTTP layer, as each role would click it.
Also checks role-based access."""
import pytest

from ota.db import connect
from ota.web import create_app
from seed import seed

DAY = "2026-11-27"


@pytest.fixture()
def app(tmp_path):
    db = str(tmp_path / "t.db")
    seed(connect(db))
    a = create_app(db)
    a.config["TESTING"] = True
    return a


def login(client, user):
    client.get("/logout")
    r = client.post("/login", data={"username": user, "password": user + "123"})
    assert r.status_code == 302


def ids(app):
    c = connect(app.config["DB"])
    item = {r["code"]: r["id"] for r in c.execute("SELECT id,code FROM items")}
    cust = {r["name"]: r["id"] for r in c.execute("SELECT id,name FROM customers")}
    return c, item, cust


def test_roles_are_enforced(app):
    cl = app.test_client()
    assert cl.get("/orders").status_code == 302  # not logged in -> login
    login(cl, "salesman_a")
    assert cl.get("/sales/new").status_code == 200
    for url in ("/orders", "/production", "/reports", "/payments", "/masters", "/dashboard"):
        assert cl.get(url).status_code == 403, url
    login(cl, "production")
    assert cl.get("/production").status_code == 200
    assert cl.get("/orders").status_code == 403
    assert cl.get("/invoices").status_code == 403
    login(cl, "accountant")
    assert cl.get("/reports").status_code == 200
    assert cl.get("/payments").status_code == 403          # read-only role
    assert cl.post("/stock", data={}).status_code == 403   # cannot adjust stock


def test_benchmark_through_ui(app):
    cl = app.test_client()
    c, item, cust = ids(app)

    # 1. production supervisor records purchase
    login(cl, "production")
    r = cl.post("/purchases", data={"supplier_id": 1, "date": DAY, "supplier_invoice_no": "SLFM/889",
                                    "item_0": item["FLOUR"], "qty_0": "60", "unit_0": "kg", "rate_0": "45"})
    assert r.status_code == 302
    # 2-3. production run (oil entered in litres, spice in kg)
    page = cl.get(f"/production/new?product_id={item['MUR200']}&batches=1")
    assert b"expected output 200 packets" in page.data
    r = cl.post("/production/new", data={
        "product_id": item["MUR200"], "batches": "1", "date": DAY, "actual_output": "188",
        f"actual_{item['FLOUR']}": "40", f"unit_{item['FLOUR']}": "kg",
        f"actual_{item['OIL']}": "10.5", f"unit_{item['OIL']}": "L",
        f"actual_{item['SPICE']}": "1.2", f"unit_{item['SPICE']}": "kg",
        f"damaged_{item['POUCH200']}": "6",
        f"actual_{item['CARTON20']}": "9", f"unit_{item['CARTON20']}": "pcs"})
    assert r.status_code == 302
    run_page = cl.get(r.headers["Location"])
    assert b"-6.00%" in run_page.data and b"+5.00%" in run_page.data

    # 4. salesman A on mobile
    login(cl, "salesman_a")
    r = cl.post("/api/orders", json={"client_uuid": "abc-1", "customer_id": cust["Retailer A"],
                                     "lines": [{"item_id": item["MUR200"], "qty": 150}]})
    o1 = r.get_json()["id"]
    # offline re-send of the same order must not duplicate it
    assert cl.post("/api/orders", json={"client_uuid": "abc-1", "customer_id": cust["Retailer A"],
                                        "lines": [{"item_id": item["MUR200"], "qty": 150}]}).get_json()["id"] == o1

    # 5. admin approves + invoices + dispatches
    login(cl, "admin")
    r = cl.post(f"/orders/{o1}", data={"action": "approve_invoice", "date": DAY})
    inv_url = r.headers["Location"]
    page = cl.get(inv_url)
    assert "₹7,875.00".encode() in page.data and "₹187.50".encode() in page.data
    inv_id = int(inv_url.rstrip("/").split("/")[-1])
    cl.post(inv_url, data={"action": "dispatch", "date": DAY, "vehicle_no": "TN45AB1234"})
    assert cl.get(f"/invoices/{inv_id}.pdf").data[:4] == b"%PDF"

    # 6. salesman B order -> shortage
    login(cl, "salesman_b")
    o2 = cl.post("/api/orders", json={"customer_id": cust["Distributor B"],
                                      "lines": [{"item_id": item["MUR200"], "qty": 120}]}).get_json()["id"]
    login(cl, "admin")
    page = cl.get(f"/orders/{o2}")
    assert b"SHORT by 32 pkt" in page.data and b"IGST" in page.data
    cl.post(f"/orders/{o2}", data={"action": "approve"})
    assert c.execute("SELECT status FROM orders WHERE id=?", (o2,)).fetchone()[0] == "SUBMITTED"

    # 7. payment
    cl.post("/payments", data={"customer_id": cust["Retailer A"], "invoice_id": inv_id, "amount": "4000",
                               "date": DAY, "mode": "UPI"})
    # 8. overheads
    login(cl, "production")
    run_id = c.execute("SELECT id FROM production_runs").fetchone()[0]
    cl.post(f"/production/{run_id}", data={"action": "overhead", "category": "LABOUR", "amount": "1200", "date": DAY})
    cl.post(f"/production/{run_id}", data={"action": "overhead", "category": "POWER_GAS", "amount": "600", "date": DAY})
    assert "₹31.14".encode() in cl.get(f"/production/{run_id}").data

    # 9. reports, every format, as accountant
    login(cl, "accountant")
    for name in ("sales_register", "sales_by_customer", "sales_by_product", "gst_summary", "purchase_register",
                 "stock_summary", "stock_ledger", "production", "cost_per_packet", "collections", "outstanding"):
        q = f"/reports/{name}?from=2026-11-01&to=2026-11-30"
        assert cl.get(q).status_code == 200, name
        for fmt in ("csv", "xlsx", "pdf"):
            assert cl.get(q + "&format=" + fmt).status_code == 200, (name, fmt)
    csv = cl.get("/reports/outstanding?from=2026-11-01&to=2026-11-30&format=csv").data.decode("utf-8-sig")
    assert "Retailer A,7875.00,4000.00,0.00,3875.00" in csv

    # owner dashboard
    login(cl, "owner")
    assert cl.get("/dashboard").status_code == 200
    d = cl.get("/api/dashboard?range=30d&today=" + DAY).get_json()
    assert d["kpi"]["outstanding"] == 387_500
    assert d["kpi"]["cpp"] == 3114 and d["kpi"]["alerts"] == 3
    assert [p["count"] for p in d["pipeline"] if p["status"] == "SUBMITTED"] == [1]
    run = d["runs"][0]
    assert sum(p["total"] for p in run["parts"]) == run["total"] == 585_500
