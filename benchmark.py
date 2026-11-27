"""Run the section-5 benchmark end to end on a fresh in-memory database and print
every number the panel checks. Same service functions the web UI calls.

    python benchmark.py
"""
from ota.db import connect
from ota import services as S
from ota.money import fmt_money, fmt_bp
from ota.units import fmt_qty
from seed import seed

DAY = "2026-11-27"


def run(conn=None, verbose=True, after_seed=None):
    conn = conn or connect(":memory:")
    users, item = seed(conn)
    if after_seed:
        after_seed(conn, users, item)
    cust = {r["name"]: r["id"] for r in conn.execute("SELECT id,name FROM customers")}
    sup = conn.execute("SELECT id FROM suppliers WHERE name LIKE 'Sri Lakshmi%'").fetchone()["id"]
    out = {}

    # 1. purchase 60 kg flour @ 45
    S.record_purchase(conn, users["production"], sup, DAY, "SLFM/889",
                      [{"item_id": item["FLOUR"], "qty_base": 60_000, "rate_paise": 4500}])
    # 2+3. production run
    run_id = S.post_production_run(
        conn, users["production"], date=DAY, product_id=item["MUR200"], batch_milli=1000, actual_output=188,
        issues={item["FLOUR"]: 40_000, item["OIL"]: 10_500, item["SPICE"]: 1_200, item["CARTON20"]: 9},
        damaged={item["POUCH200"]: 6})
    out["fg_after_run"] = S.balance(conn, item["MUR200"])[0]
    # 4+5. Retailer A order -> approve -> invoice -> dispatch
    o1 = S.create_order(conn, users["salesman_a"], cust["Retailer A"], [(item["MUR200"], 150)], date=DAY)
    S.approve_order(conn, users["admin"], o1)
    inv1 = S.raise_invoice(conn, users["admin"], o1, DAY)
    S.dispatch_invoice(conn, users["admin"], inv1, DAY, "TN45AB1234")
    out["fg_after_dispatch"] = S.balance(conn, item["MUR200"])[0]
    out["invoice"] = dict(conn.execute("SELECT * FROM invoices WHERE id=?", (inv1,)).fetchone())
    # 6. Distributor B, 120 packets -> shortage
    o2 = S.create_order(conn, users["salesman_b"], cust["Distributor B"], [(item["MUR200"], 120)], date=DAY)
    chk = S.stock_check(conn, o2)[0]
    out["dist_b_shortage"] = chk["shortage"]
    out["dist_b_batches_needed"] = chk["batches_needed"]
    try:
        S.approve_order(conn, users["admin"], o2)
        out["dist_b_blocked"] = False
    except S.BusinessError as e:
        out["dist_b_blocked"] = str(e)
    out["dist_b_tax"] = S.tax_preview(conn, o2)
    # 7. payment 4000
    S.record_payment(conn, users["admin"], customer_id=cust["Retailer A"], amount_paise=400_000, date=DAY,
                     invoice_id=inv1, mode="UPI", reference="UPI-REF-1")
    out["retailer_a_outstanding"] = S.customer_outstanding(conn, cust["Retailer A"])
    # 8. overheads
    S.add_overhead(conn, users["production"], date=DAY, category="LABOUR", amount_paise=120_000, run_id=run_id)
    S.add_overhead(conn, users["production"], date=DAY, category="POWER_GAS", amount_paise=60_000, run_id=run_id)
    out["costing"] = S.run_costing(conn, run_id)
    out["lines"] = conn.execute(
        """SELECT i.code, pl.* FROM production_lines pl JOIN items i ON i.id=pl.item_id WHERE run_id=?""",
        (run_id,)).fetchall()
    out["run"] = conn.execute("SELECT * FROM production_runs WHERE id=?", (run_id,)).fetchone()
    out["bal"] = {c: S.balance(conn, i)[0] for c, i in item.items()}

    if verbose:
        it = {c: S.get_item(conn, i) for c, i in item.items()}
        print("=== Section 5 benchmark ===")
        for c in ("FLOUR", "OIL", "SPICE", "POUCH200", "CARTON20", "MUR200"):
            print(f"  closing {c:9s} {fmt_qty(out['bal'][c], it[c])}")
        print(f"  FG after run           {out['fg_after_run']} pkt")
        print(f"  FG after Retailer A    {out['fg_after_dispatch']} pkt")
        r = out["run"]
        print(f"  Yield                  {r['actual_output']} vs {r['planned_output']} = {fmt_bp(r['yield_variance_bp'])}"
              f"{'  FLAGGED' if r['yield_flagged'] else ''}")
        for l in out["lines"]:
            print(f"  {l['code']:9s} planned {l['planned_qty_base']:>6} actual {l['actual_qty_base']:>6} "
                  f"var {fmt_bp(l['variance_bp']):>8} value {fmt_money(l['value_paise']):>10}"
                  f"{'  FLAGGED' if l['flagged'] else ''}")
        i = out["invoice"]
        print(f"  Invoice {i['number']}: taxable {fmt_money(i['taxable_paise'])} CGST {fmt_money(i['cgst_paise'])} "
              f"SGST {fmt_money(i['sgst_paise'])} total {fmt_money(i['total_paise'])}")
        print(f"  Retailer A outstanding {fmt_money(out['retailer_a_outstanding'])}")
        t = out["dist_b_tax"]
        print(f"  Distributor B: shortage {out['dist_b_shortage']} pkt, make {out['dist_b_batches_needed']} batch; "
              f"IGST if invoiced {fmt_money(t['igst'])} (intra={t['intra']})")
        print(f"     approval blocked: {out['dist_b_blocked']}")
        c = out["costing"]
        print(f"  Cost: material {fmt_money(c['material'])} + labour {fmt_money(c['labour'])} + gas/power "
              f"{fmt_money(c['power_gas'])} = {fmt_money(c['total'])} / {c['run']['actual_output']} = "
              f"{fmt_money(c['per_packet'])} per packet; margin {fmt_money(c['margin'])} ({fmt_bp(c['margin_bp'], False)})")
    return out, conn


if __name__ == "__main__":
    run()
