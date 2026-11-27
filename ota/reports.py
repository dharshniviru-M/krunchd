"""Monthly reports for accounts and audit. Each report returns a Report whose rows
hold plain values (money as Decimal rupees) so the same object renders to HTML,
CSV, Excel and PDF."""
from dataclasses import dataclass, field
from datetime import date as _date
from decimal import Decimal

from .money import paise_to_rupees as R, mul_div
from .units import from_base
from . import services as S


@dataclass
class Report:
    title: str
    columns: list
    rows: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    money_cols: set = field(default_factory=set)


def _q(qty_base, item):
    """Quantity in the item's stock unit as Decimal."""
    return from_base(qty_base, item["stock_unit"], item)


def sales_register(conn, d1, d2):
    rep = Report("Sales register", ["Invoice", "Date", "Customer", "GSTIN", "Place of supply", "Taxable", "CGST",
                                    "SGST", "IGST", "Total", "Status", "Dispatched"], money_cols={5, 6, 7, 8, 9})
    tot = [0] * 5
    for r in conn.execute(
            """SELECT i.*, c.name, c.gstin, c.state_name FROM invoices i JOIN customers c ON c.id=i.customer_id
                WHERE i.date BETWEEN ? AND ? ORDER BY i.number""", (d1, d2)):
        vals = [r["taxable_paise"], r["cgst_paise"], r["sgst_paise"], r["igst_paise"], r["total_paise"]]
        rep.rows.append([r["number"], r["date"], r["name"], r["gstin"] or "Unregistered",
                         f"{r['place_of_supply']}-{r['state_name']}", *map(R, vals), r["status"], r["dispatched_on"] or ""])
        if r["status"] == "POSTED":
            tot = [a + b for a, b in zip(tot, vals)]
    rep.rows.append(["TOTAL (posted)", "", "", "", "", *map(R, tot), "", ""])
    for cn in conn.execute("SELECT cn.*, i.number inv FROM credit_notes cn JOIN invoices i ON i.id=cn.invoice_id WHERE cn.date BETWEEN ? AND ?", (d1, d2)):
        rep.notes.append(f"Credit note {cn['number']} dated {cn['date']} cancels {cn['inv']}: {cn['reason']}")
    return rep


def sales_by_customer(conn, d1, d2):
    rep = Report("Customer-wise sales", ["Customer", "Type", "State", "Invoices", "Packets", "Taxable", "Tax", "Total"],
                 money_cols={5, 6, 7})
    for r in conn.execute(
            """SELECT c.name, c.ctype, c.state_name, COUNT(DISTINCT i.id) n, SUM(l.qty) q, SUM(l.taxable_paise) t,
                      SUM(l.cgst_paise+l.sgst_paise+l.igst_paise) tax
                 FROM invoices i JOIN invoice_lines l ON l.invoice_id=i.id JOIN customers c ON c.id=i.customer_id
                WHERE i.status='POSTED' AND i.date BETWEEN ? AND ? GROUP BY c.id ORDER BY t DESC""", (d1, d2)):
        rep.rows.append([r["name"], r["ctype"], r["state_name"], r["n"], r["q"], R(r["t"]), R(r["tax"]), R(r["t"] + r["tax"])])
    return rep


def sales_by_product(conn, d1, d2):
    rep = Report("Product-wise sales", ["Product", "HSN", "Packets", "Cartons", "Taxable", "Tax", "Total"],
                 money_cols={4, 5, 6})
    for r in conn.execute(
            """SELECT it.name, it.hsn, it.carton_qty, SUM(l.qty) q, SUM(l.taxable_paise) t,
                      SUM(l.cgst_paise+l.sgst_paise+l.igst_paise) tax
                 FROM invoices i JOIN invoice_lines l ON l.invoice_id=i.id JOIN items it ON it.id=l.item_id
                WHERE i.status='POSTED' AND i.date BETWEEN ? AND ? GROUP BY it.id""", (d1, d2)):
        ctn = (Decimal(r["q"]) / r["carton_qty"]).quantize(Decimal("0.01")) if r["carton_qty"] else ""
        rep.rows.append([r["name"], r["hsn"], r["q"], ctn, R(r["t"]), R(r["tax"]), R(r["t"] + r["tax"])])
    return rep


def gst_summary(conn, d1, d2):
    """Shaped like GSTR-1 tables (B2B, B2CS, CDNR, HSN) with a GSTR-3B 3.1(a) total."""
    rep = Report("GST summary of outward supplies (GSTR-1 / GSTR-3B)",
                 ["GSTR section", "Customer GSTIN / POS", "Rate %", "Invoices", "Taxable", "CGST", "SGST", "IGST", "Total tax"],
                 money_cols={4, 5, 6, 7, 8})
    q = """SELECT {key} k, l.gst_rate_bp rate, COUNT(DISTINCT i.id) n, SUM(l.taxable_paise) t, SUM(l.cgst_paise) c,
                  SUM(l.sgst_paise) s, SUM(l.igst_paise) g
             FROM invoices i JOIN invoice_lines l ON l.invoice_id=i.id JOIN customers cu ON cu.id=i.customer_id
            WHERE i.status='POSTED' AND i.date BETWEEN ? AND ? AND {cond} GROUP BY k, rate ORDER BY k"""
    grand = [0, 0, 0, 0]

    def add(section, rows):
        for r in rows:
            v = [r["t"], r["c"], r["s"], r["g"]]
            rep.rows.append([section, r["k"], Decimal(r["rate"]) / 100, r["n"], *map(R, v), R(v[1] + v[2] + v[3])])
            for i in range(4):
                grand[i] += v[i]

    add("4A B2B (registered)", conn.execute(q.format(key="cu.gstin", cond="cu.gstin IS NOT NULL"), (d1, d2)))
    add("7 B2CS (unregistered)", conn.execute(
        q.format(key="i.place_of_supply || '-' || cu.state_name", cond="cu.gstin IS NULL"), (d1, d2)))
    for r in conn.execute(
            """SELECT cn.number, cu.gstin, cn.taxable_paise t, cn.cgst_paise c, cn.sgst_paise s, cn.igst_paise g
                 FROM credit_notes cn JOIN invoices i ON i.id=cn.invoice_id JOIN customers cu ON cu.id=i.customer_id
                WHERE cn.date BETWEEN ? AND ?""", (d1, d2)):
        rep.rows.append(["9B CDNR credit note " + r["number"], r["gstin"] or "Unregistered", "", 1,
                         *[-R(x) for x in (r["t"], r["c"], r["s"], r["g"])], -R(r["c"] + r["s"] + r["g"])])
    for r in conn.execute(
            """SELECT l.hsn, l.gst_rate_bp rate, SUM(l.qty) q, SUM(l.taxable_paise) t, SUM(l.cgst_paise) c,
                      SUM(l.sgst_paise) s, SUM(l.igst_paise) g FROM invoices i JOIN invoice_lines l ON l.invoice_id=i.id
                WHERE i.status='POSTED' AND i.date BETWEEN ? AND ? GROUP BY l.hsn, rate""", (d1, d2)):
        rep.rows.append([f"12 HSN {r['hsn']}", f"{r['q']} PAC", Decimal(r["rate"]) / 100, "",
                         R(r["t"]), R(r["c"]), R(r["s"]), R(r["g"]), R(r["c"] + r["s"] + r["g"])])
    rep.rows.append(["3B 3.1(a) outward taxable supplies", "", "", "", *map(R, grand), R(grand[1] + grand[2] + grand[3])])
    rep.notes.append("Rows 4A/7/9B/12 map to GSTR-1 tables; last row is the GSTR-3B table 3.1(a) total "
                     "(posted invoices; cancelled invoices appear as CDNR credit notes).")
    return rep


def purchase_register(conn, d1, d2):
    rep = Report("Purchase register", ["Purchase", "Date", "Supplier", "Supplier inv", "Item", "Qty", "Unit",
                                       "Rate", "Taxable", "GST", "Total"], money_cols={7, 8, 9, 10})
    for r in conn.execute(
            """SELECT p.number, p.date, s.name sup, p.supplier_invoice_no, it.*, l.qty_base, l.rate_paise, l.amount_paise, l.tax_paise
                 FROM purchases p JOIN purchase_lines l ON l.purchase_id=p.id JOIN suppliers s ON s.id=p.supplier_id
                 JOIN items it ON it.id=l.item_id WHERE p.date BETWEEN ? AND ? ORDER BY p.number""", (d1, d2)):
        rep.rows.append([r["number"], r["date"], r["sup"], r["supplier_invoice_no"], r["name"], _q(r["qty_base"], r),
                         r["stock_unit"], R(r["rate_paise"]), R(r["amount_paise"]), R(r["tax_paise"]),
                         R(r["amount_paise"] + r["tax_paise"])])
    return rep


def stock_summary(conn, d1, d2, kind=None):
    rep = Report("Stock summary", ["Kind", "Code", "Item", "Unit", "Opening", "Receipts", "Issues / sales",
                                   "Adjustments", "Closing", "Closing value", "Avg rate"], money_cols={9, 10})
    sql = "SELECT * FROM items WHERE active=1" + (" AND kind=?" if kind else "") + " ORDER BY kind DESC, code"
    for it in conn.execute(sql, (kind,) if kind else ()):
        m = conn.execute(
            """SELECT
                 COALESCE(SUM(CASE WHEN date<? OR move_type='OPENING' THEN qty_base END),0) op,
                 COALESCE(SUM(CASE WHEN date BETWEEN ? AND ? AND move_type<>'OPENING' AND qty_base>0
                                    AND move_type NOT IN ('ADJUSTMENT') THEN qty_base END),0) rec,
                 COALESCE(SUM(CASE WHEN date BETWEEN ? AND ? AND qty_base<0 AND move_type NOT IN ('ADJUSTMENT')
                                   THEN -qty_base END),0) iss,
                 COALESCE(SUM(CASE WHEN date BETWEEN ? AND ? AND move_type='ADJUSTMENT' THEN qty_base END),0) adj,
                 COALESCE(SUM(CASE WHEN date<=? THEN value_paise END),0) val
               FROM stock_moves WHERE item_id=? AND date<=?""",
            (d1, d1, d2, d1, d2, d1, d2, d2, it["id"], d2)).fetchone()
        closing = m["op"] + m["rec"] - m["iss"] + m["adj"]
        from .units import factor
        _, f = factor(it["stock_unit"], it)
        avg = mul_div(m["val"], f, closing) if closing else 0
        rep.rows.append([it["kind"], it["code"], it["name"], it["stock_unit"], _q(m["op"], it), _q(m["rec"], it),
                         _q(m["iss"], it), _q(m["adj"], it), _q(closing, it), R(m["val"]), R(avg)])
    rep.notes.append("Opening + Receipts - Issues/sales +/- Adjustments = Closing, every figure summed from the stock ledger. "
                     "Valuation: perpetual weighted average.")
    return rep


def stock_ledger(conn, d1, d2, item_id=None):
    rep = Report("Stock ledger", ["Date", "Item", "Type", "Source document", "Batch", "Expiry", "In", "Out",
                                  "Balance", "Unit", "Value", "Note"], money_cols={10})
    items = conn.execute("SELECT * FROM items WHERE active=1" + (" AND id=?" if item_id else "") + " ORDER BY kind DESC, code",
                         (item_id,) if item_id else ()).fetchall()
    for it in items:
        bal = conn.execute("SELECT COALESCE(SUM(qty_base),0) FROM stock_moves WHERE item_id=? AND date<? AND move_type<>'OPENING'",
                           (it["id"], d1)).fetchone()[0]
        moves = conn.execute(
            """SELECT * FROM stock_moves WHERE item_id=? AND date<=? AND (date>=? OR move_type='OPENING')
                ORDER BY CASE move_type WHEN 'OPENING' THEN 0 ELSE 1 END, date, id""", (it["id"], d2, d1)).fetchall()
        if bal:
            rep.rows.append([d1, it["name"], "B/F", "", "", "", "", "", _q(bal, it), it["stock_unit"], "", "brought forward"])
        for m in moves:
            bal += m["qty_base"]
            q = m["qty_base"]
            rep.rows.append([m["date"], it["name"], m["move_type"], f"{m['source_type']} {m['source_ref'] or ''}".strip(),
                             m["batch_no"] or "", m["expiry_date"] or "", _q(q, it) if q > 0 else "",
                             _q(-q, it) if q < 0 else "", _q(bal, it), it["stock_unit"], R(m["value_paise"]), m["note"] or ""])
    return rep


def production_report(conn, d1, d2):
    rep = Report("Production: planned vs actual", ["Run", "Date", "Product", "Batch", "Line", "Unit", "Planned",
                                                   "Actual", "Wastage", "Variance %", "Flag", "Value"], money_cols={11})
    for run in conn.execute(
            """SELECT r.*, i.name, i.carton_qty FROM production_runs r JOIN items i ON i.id=r.product_id
                WHERE r.date BETWEEN ? AND ? ORDER BY r.number""", (d1, d2)):
        status = "" if run["status"] == "POSTED" else " (REVERSED)"
        rep.rows.append([run["number"] + status, run["date"], run["name"], run["batch_no"], "YIELD (good packets)", "pkt",
                         run["planned_output"], run["actual_output"], f"scrap {run['scrap_g']} g",
                         Decimal(run["yield_variance_bp"]) / 100, "FLAG" if run["yield_flagged"] else "", R(run["material_cost_paise"])])
        for l in conn.execute(
                """SELECT pl.*, it.* FROM production_lines pl JOIN items it ON it.id=pl.item_id WHERE pl.run_id=?""", (run["id"],)):
            rep.rows.append(["", "", "", "", l["name"], l["stock_unit"], _q(l["planned_qty_base"], l), _q(l["actual_qty_base"], l),
                             _q(l["wastage_qty_base"], l) if l["wastage_qty_base"] else "",
                             Decimal(l["variance_bp"]) / 100, "FLAG" if l["flagged"] else "", R(l["value_paise"])])
    rep.notes.append("Variance = (actual - planned) / planned. Flagged when beyond the run's tolerance (default 3%).")
    return rep


def cost_per_packet(conn, d1, d2):
    rep = Report("Cost per packet", ["Run", "Date", "Product", "Good pkts", "Materials", "Labour", "Power/gas",
                                     "Other", "Monthly overhead share", "Total", "Cost / pkt", "Selling price",
                                     "Margin / pkt", "Margin %"], money_cols={4, 5, 6, 7, 8, 9, 10, 11, 12})
    for run in conn.execute("SELECT id FROM production_runs WHERE status='POSTED' AND date BETWEEN ? AND ? ORDER BY number", (d1, d2)):
        c = S.run_costing(conn, run["id"])
        r = c["run"]
        rep.rows.append([r["number"], r["date"], r["product"], r["actual_output"], R(c["material"]), R(c["labour"]),
                         R(c["power_gas"]), R(c["other"]), R(c["allocated"]), R(c["total"]), R(c["per_packet"]),
                         R(c["sale_price"]), R(c["margin"]), Decimal(c["margin_bp"]) / 100])
    rep.notes.append("Materials at perpetual weighted-average cost. Run-specific overheads charged to that run; "
                     "month-level overheads shared across the month's runs by output weight (packets x net grams).")
    return rep


def collections(conn, d1, d2):
    rep = Report("Payments and collections", ["Receipt", "Date", "Customer", "Against invoice", "Mode", "Reference", "Amount"],
                 money_cols={6})
    tot = 0
    for r in conn.execute(
            """SELECT p.*, c.name, i.number inv FROM payments p JOIN customers c ON c.id=p.customer_id
                LEFT JOIN invoices i ON i.id=p.invoice_id WHERE p.date BETWEEN ? AND ? ORDER BY p.number""", (d1, d2)):
        rep.rows.append([r["number"], r["date"], r["name"], r["inv"] or "On account", r["mode"], r["reference"] or "", R(r["amount_paise"])])
        tot += r["amount_paise"]
    rep.rows.append(["TOTAL", "", "", "", "", "", R(tot)])
    return rep


def outstanding(conn, d1, d2):
    """Receivables by customer with ageing as on d2. Invoice-linked payments reduce that invoice;
    on-account payments are applied to the oldest invoices first."""
    as_of = _date.fromisoformat(d2)
    rep = Report(f"Outstanding receivables with ageing (as on {d2})",
                 ["Customer", "Invoiced", "Received", "Credit notes", "Outstanding", "0-30 days", "31-60", "61-90", "90+"],
                 money_cols={1, 2, 3, 4, 5, 6, 7, 8})
    for c in conn.execute("SELECT * FROM customers ORDER BY name"):
        invs = conn.execute("SELECT * FROM invoices WHERE customer_id=? AND date<=? ORDER BY date, id", (c["id"], d2)).fetchall()
        if not invs:
            continue
        due = {}
        for i in invs:
            paid = conn.execute("SELECT COALESCE(SUM(amount_paise),0) FROM payments WHERE invoice_id=? AND date<=?", (i["id"], d2)).fetchone()[0]
            cn = conn.execute("SELECT COALESCE(SUM(total_paise),0) FROM credit_notes WHERE invoice_id=? AND date<=?", (i["id"], d2)).fetchone()[0]
            due[i["id"]] = i["total_paise"] - paid - cn
        on_acct = conn.execute("SELECT COALESCE(SUM(amount_paise),0) FROM payments WHERE customer_id=? AND invoice_id IS NULL AND date<=?",
                               (c["id"], d2)).fetchone()[0]
        for i in invs:
            take = min(on_acct, max(due[i["id"]], 0))
            due[i["id"]] -= take
            on_acct -= take
        buckets = [0, 0, 0, 0]
        for i in invs:
            age = (as_of - _date.fromisoformat(i["date"])).days
            b = 0 if age <= 30 else 1 if age <= 60 else 2 if age <= 90 else 3
            buckets[b] += due[i["id"]]
        invoiced = sum(i["total_paise"] for i in invs)
        received = conn.execute("SELECT COALESCE(SUM(amount_paise),0) FROM payments WHERE customer_id=? AND date<=?", (c["id"], d2)).fetchone()[0]
        credited = conn.execute("""SELECT COALESCE(SUM(cn.total_paise),0) FROM credit_notes cn JOIN invoices i ON i.id=cn.invoice_id
                                    WHERE i.customer_id=? AND cn.date<=?""", (c["id"], d2)).fetchone()[0]
        rep.rows.append([c["name"], R(invoiced), R(received), R(credited), R(invoiced - received - credited), *map(R, buckets)])
    return rep


REPORTS = {
    "sales_register": ("Sales register", sales_register),
    "sales_by_customer": ("Customer-wise sales", sales_by_customer),
    "sales_by_product": ("Product-wise sales", sales_by_product),
    "gst_summary": ("GST summary (GSTR-1/3B)", gst_summary),
    "purchase_register": ("Purchase register", purchase_register),
    "stock_summary": ("Stock summary", stock_summary),
    "stock_ledger": ("Stock ledger", stock_ledger),
    "production": ("Production planned vs actual", production_report),
    "cost_per_packet": ("Cost per packet", cost_per_packet),
    "collections": ("Payments & collections", collections),
    "outstanding": ("Outstanding & ageing", outstanding),
}
