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
