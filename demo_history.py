"""Optional: seven weeks of realistic made-up activity before the benchmark day, so the
dashboard charts have something to show.

    python seed.py --reset --demo

NOTE: with --demo the closing balances are no longer the section-5 benchmark numbers.
Use plain `python seed.py --reset` for the benchmark demo.
"""
import random
from datetime import date as _date, timedelta

from ota import services as S

DAYS = 50


def add_history(conn, users, item, end_day, seed=7):
    rnd = random.Random(seed)
    end = _date.fromisoformat(end_day)
    start = end - timedelta(days=DAYS)
    conn.execute("INSERT INTO customers(name,ctype,gstin,state_code,state_name,address,phone,salesman_id) VALUES (?,?,?,?,?,?,?,?)",
                 ("Sri Murugan Stores", "RETAILER", "33AAAPM5555E1Z5", "33", "Tamil Nadu", "Woraiyur, Trichy", "9000000004", users["salesman_a"]))
    conn.execute("INSERT INTO customers(name,ctype,gstin,state_code,state_name,address,phone,salesman_id) VALUES (?,?,?,?,?,?,?,?)",
                 ("Kerala Snacks Depot", "DISTRIBUTOR", "32AAAPK6666F1Z6", "32", "Kerala", "Palakkad", "9000000005", users["salesman_b"]))
    custs = [r["id"] for r in conn.execute("SELECT id FROM customers")]
    sup = [r["id"] for r in conn.execute("SELECT id FROM suppliers")]
    prod, adm, sm = users["production"], users["admin"], [users["salesman_a"], users["salesman_b"]]
    invoices = []

    d = start
    while d < end:
        ds = d.isoformat()
        if d.day == 1 or d == start:
            S.add_overhead(conn, adm, date=ds, category="OTHER", amount_paise=300_000, notes="Factory rent (monthly)")
        if (d - start).days % 4 == 0:
            S.record_purchase(conn, prod, sup[0], ds, f"SLFM/{rnd.randint(100, 999)}", [
                {"item_id": item["FLOUR"], "qty_base": 90_000, "rate_paise": rnd.choice([4200, 4300, 4400, 4500])}])
            S.record_purchase(conn, prod, sup[1], ds, f"KOP/{rnd.randint(100, 999)}", [
                {"item_id": item["OIL"], "qty_base": 22_000, "rate_paise": rnd.choice([13800, 14000, 14200]), "gst_rate_bp": 500},
                {"item_id": item["SPICE"], "qty_base": 3_000, "rate_paise": 20000, "gst_rate_bp": 500},
                {"item_id": item["POUCH200"], "qty_base": 450, "rate_paise": 250, "gst_rate_bp": 1800},
                {"item_id": item["CARTON20"], "qty_base": 22, "rate_paise": 1500, "gst_rate_bp": 1200}])
        if d.weekday() != 6 and (d - start).days % 2 == 0:  # run every other working day
            out = rnd.randint(186, 202)
            try:
                rid = S.post_production_run(
                    conn, prod, date=ds, product_id=item["MUR200"], batch_milli=1000, actual_output=out,
                    issues={item["FLOUR"]: 40_000 + rnd.choice([0, 0, 200, -200, 600]),
                            item["OIL"]: rnd.choice([9_800, 10_000, 10_100, 10_200, 10_400, 10_600]),
                            item["SPICE"]: 1_200, item["CARTON20"]: (out + 19) // 20},
                    damaged={item["POUCH200"]: rnd.randint(0, 6)})
                S.add_overhead(conn, prod, date=ds, category="LABOUR", amount_paise=120_000, run_id=rid)
                S.add_overhead(conn, prod, date=ds, category="POWER_GAS", amount_paise=rnd.choice([55_000, 60_000, 65_000]), run_id=rid)
            except S.BusinessError:
                pass
        if d.weekday() != 6:
            for _ in range(rnd.randint(1, 3)):
                cid = rnd.choice(custs)
                qty = rnd.choice([20, 40, 40, 60, 80])
                oid = S.create_order(conn, rnd.choice(sm), cid, [(item["MUR200"], qty)], date=ds)
                try:
                    S.approve_order(conn, adm, oid)
                    inv = S.raise_invoice(conn, adm, oid, ds)
                    S.dispatch_invoice(conn, adm, inv, ds, "TN45AB" + str(rnd.randint(1000, 9999)))
                    invoices.append((inv, cid, d))
                except S.BusinessError:
                    S.set_order_status(conn, adm, oid, "ON_HOLD", "Awaiting production")
        # collections: some invoices 3-12 days old get paid
        for inv, cid, idate in list(invoices):
            if (d - idate).days >= rnd.randint(3, 12) and rnd.random() < 0.5:
                due = S.invoice_outstanding(conn, inv)
                if due > 0:
                    amt = due if rnd.random() < 0.7 else due // 2
                    S.record_payment(conn, adm, customer_id=cid, amount_paise=amt, date=ds, invoice_id=inv,
                                     mode=rnd.choice(["UPI", "NEFT", "CASH"]))
                if S.invoice_outstanding(conn, inv) <= 0:
                    invoices.remove((inv, cid, idate))
        d += timedelta(days=1)
    # orders still on hold are approved later in real life; leave them for the dashboard pipeline
