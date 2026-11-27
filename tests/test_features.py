"""Settings, password, search, language, Tally XML, e-invoice JSON, repeat-last-order."""
import xml.etree.ElementTree as ET

import pytest

import benchmark
from ota.db import connect
from ota.web import create_app


@pytest.fixture()
def cl(tmp_path):
    db = str(tmp_path / "f.db")
    benchmark.run(connect(db), verbose=False)
    app = create_app(db)
    app.config["TESTING"] = True
    return app.test_client()


def login(cl, u, pw=None):
    cl.get("/logout")
    return cl.post("/login", data={"username": u, "password": pw or u + "123"})


def test_settings_update_company_name_and_tolerance(cl):
    login(cl, "admin")
    r = cl.post("/settings", data={"company_name": "Crunch Co", "company_state_code": "33", "tolerance": "5"})
    assert r.status_code == 302
    assert b"Crunch Co" in cl.get("/orders").data
    login(cl, "production")
    assert cl.get("/settings").status_code == 403


def test_password_change(cl):
    login(cl, "accountant")
    cl.post("/account/password", data={"current": "accountant123", "new": "newpass1", "confirm": "newpass1"})
    assert login(cl, "accountant").status_code == 200          # old password fails (page re-rendered)
    assert login(cl, "accountant", "newpass1").status_code == 302


def test_search_respects_roles(cl):
    login(cl, "admin")
    res = cl.get("/api/search?q=INV").get_json()["results"]
    assert any(r["kind"] == "invoice" for r in res)
    res = cl.get("/api/search?q=Distributor").get_json()["results"]
    assert any(r["kind"] == "customer" for r in res) and any(r["kind"] == "order" for r in res)
    login(cl, "salesman_a")
    res = cl.get("/api/search?q=Distributor").get_json()["results"]
    assert not any(r["kind"] in ("order", "invoice", "customer") for r in res)   # not salesman A's customer


def test_tamil_toggle(cl):
    login(cl, "production")
    cl.get("/lang/ta?next=/production")
    assert "உற்பத்தி".encode() in cl.get("/production").data
    cl.get("/lang/en")
    assert "உற்பத்தி".encode() not in cl.get("/production").data


def test_einvoice_json(cl):
    login(cl, "admin")
    d = cl.get("/invoices/1/einvoice.json").get_json()
    assert d["DocDtls"]["No"] == "INV/2026-27/0001"
    assert d["ValDtls"]["TotInvVal"] == 7875.0 and d["ValDtls"]["CgstVal"] == 187.5
    assert d["BuyerDtls"]["Pos"] == "33"


def test_tally_xml_balances(cl):
    login(cl, "accountant")
    x = cl.get("/exports/tally.xml?from=2026-11-01&to=2026-11-30").data
    root = ET.fromstring(x)
    vouchers = root.findall(".//VOUCHER")
    assert len(vouchers) == 1
    amounts = [float(a.text) for a in vouchers[0].findall(".//AMOUNT")]
    assert abs(sum(amounts)) < 0.001 and -7875.0 in amounts   # debits = credits


def test_repeat_last_order_data(cl):
    login(cl, "salesman_a")
    page = cl.get("/sales/new").data
    assert b"SO/2026-27/0001" in page and b"Repeat last order" in page


def test_credit_limit_blocks_and_override_is_audited(cl):
    login(cl, "admin")
    conn = connect(cl.application.config["DB"])
    conn.execute("UPDATE customers SET credit_limit_paise=500000 WHERE name='Retailer A'")   # Rs 5,000; owes 3,875
    login(cl, "salesman_a")
    oid = cl.post("/api/orders", json={"customer_id": 1, "lines": [{"item_id": 6, "qty": 40}]}).get_json()["id"]   # 3,875 + 2,100 > 5,000
    login(cl, "admin")
    page = cl.get(f"/orders/{oid}").data
    assert b"Over limit" in page and b"credit_override" in page
    cl.post(f"/orders/{oid}", data={"action": "approve"})
    assert conn.execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()[0] == "SUBMITTED"
    cl.post(f"/orders/{oid}", data={"action": "approve", "credit_override": "owner approved"})
    assert conn.execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()[0] == "APPROVED"
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='CREDIT_OVERRIDE'").fetchone()[0] == 1


def test_alerts_by_role(cl):
    login(cl, "admin")
    titles = [a["title"] for a in cl.get("/api/alerts").get_json()["alerts"]]
    assert any("waiting for approval" in t for t in titles)
    login(cl, "production")
    titles = [a["title"] for a in cl.get("/api/alerts").get_json()["alerts"]]
    assert any("Make 1 batch" in t for t in titles) and not any("approval" in t for t in titles)
    login(cl, "salesman_a")
    titles = [a["title"] for a in cl.get("/api/alerts").get_json()["alerts"]]
    assert any("target" in t for t in titles)


def test_batch_trace_recall(cl):
    login(cl, "accountant")
    page = cl.get("/trace?batch=OPENING").data            # opening batch shipped first (FEFO)
    assert b"Retailer A" in page and b"INV/2026-27/0001" in page
    page = cl.get("/trace?batch=MUR200-20261127-0001").data
    assert b"RUN/2026-27/0001" in page and b"Sri Lakshmi Flour Mills" in page
    assert cl.get("/trace").status_code == 200


def test_targets_and_leaderboard(cl):
    login(cl, "admin")
    cl.post("/settings", data={"action": "targets", "target_1": "15000", "target_2": "20000"})
    d = cl.get("/api/dashboard?range=30d&today=2026-11-27").get_json()["leaderboard"]
    a = next(r for r in d["rows"] if r["name"] == "Salesman A")
    assert a["target"] == 1_500_000 and a["sales"] == 750_000 and a["pct"] == 50
    login(cl, "salesman_a")
    assert b"50%" in cl.get("/sales/mine").data


def test_whatsapp_reminder_link(cl):
    login(cl, "admin")
    page = cl.get("/payments").data.decode()
    assert "wa.me/919000000001" in page and "Remind" in page and "INV/2026-27/0001%20dated" in page


def test_today_page_per_role(cl):
    for u in ("admin", "production", "owner", "accountant"):
        login(cl, u)
        page = cl.get("/today").data
        assert cl.get("/today").status_code == 200 and b"To-do" in page, u
    login(cl, "production")
    assert b"Smart reorder" in cl.get("/today").data
    login(cl, "salesman_a")
    assert cl.get("/today").status_code == 403


def test_customer_pages_and_statement(cl):
    login(cl, "admin")
    page = cl.get("/customers/1?from=2026-11-01&to=2026-11-30").data
    assert "₹3,875.00".encode() in page and b"Scan to pay" in page and b"<svg" in page
    assert cl.get("/customers/1/statement.pdf?from=2026-11-01&to=2026-11-30").data[:4] == b"%PDF"
    login(cl, "salesman_a")
    assert b"Retailer A" in cl.get("/customers").data and b"Distributor B" not in cl.get("/customers").data
    assert cl.get("/customers/2").status_code == 404      # not his customer


def test_challan_and_backup(cl):
    login(cl, "admin")
    assert cl.get("/invoices/1/challan.pdf").data[:4] == b"%PDF"
    data = cl.get("/settings/backup").data
    assert data[:15] == b"SQLite format 3"


def test_special_price_used_for_new_orders(cl):
    login(cl, "admin")
    cl.post("/masters", data={"action": "special_price", "customer_id": 2, "item_id": 6, "price": "46"})
    login(cl, "salesman_b")
    oid = cl.post("/api/orders", json={"customer_id": 2, "lines": [{"item_id": 6, "qty": 10}]}).get_json()["id"]
    conn = connect(cl.application.config["DB"])
    assert conn.execute("SELECT rate_paise FROM order_lines WHERE order_id=?", (oid,)).fetchone()[0] == 4600


def test_reorder_prefill_and_help(cl):
    login(cl, "production")
    page = cl.get("/purchases?fill=1,2").data
    assert b'value="16"' in page or b"Smart reorder" in page
    assert b"helpBtn" in page and b"Receiving raw material" in page
