"""Business logic. Every function that changes data runs inside one transaction,
writes its stock movements to the ledger with a link to the source document,
and writes an audit_log row. The web layer only calls these functions.
"""
import json
import math
from datetime import date as _date, datetime, timedelta

from .db import tx
from .money import mul_div, gst_split, change_bp, fmt_money
from .units import factor, fmt_qty

DEFAULT_TOLERANCE_BP = 300  # 3 %


class BusinessError(Exception):
    """A rule of the business was broken (shown to the user, not a crash)."""


# ---------------------------------------------------------------- helpers
def now():
    return datetime.now().isoformat(timespec="seconds")


def today():
    return _date.today().isoformat()


def setting(conn, key, default=None):
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def audit(conn, user_id, action, entity, entity_id, details=None):
    conn.execute(
        "INSERT INTO audit_log(ts,user_id,action,entity,entity_id,details) VALUES (?,?,?,?,?,?)",
        (now(), user_id, action, entity, entity_id, json.dumps(details or {}, default=str)),
    )


def fy_of(d: str) -> str:
    """Indian financial year (April-March): '2026-11-27' -> '2026-27'."""
    y, m = int(d[:4]), int(d[5:7])
    start = y if m >= 4 else y - 1
    return f"{start}-{str(start + 1)[2:]}"


def next_number(conn, prefix, d):
    fy = fy_of(d)
    r = conn.execute("SELECT last FROM sequences WHERE prefix=? AND fy=?", (prefix, fy)).fetchone()
    n = (r["last"] if r else 0) + 1
    conn.execute(
        "INSERT INTO sequences(prefix,fy,last) VALUES (?,?,?) "
        "ON CONFLICT(prefix,fy) DO UPDATE SET last=excluded.last",
        (prefix, fy, n),
    )
    return f"{prefix}/{fy}/{n:04d}"


def get_item(conn, item_id):
    it = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    if not it:
        raise BusinessError(f"Unknown item {item_id}")
    return it


def item_by_code(conn, code):
    return conn.execute("SELECT * FROM items WHERE code=?", (code,)).fetchone()


# ---------------------------------------------------------------- stock ledger
def balance(conn, item_id, upto=None):
    """(qty_base, value_paise) derived from the ledger, optionally up to a date (inclusive)."""
    sql = "SELECT COALESCE(SUM(qty_base),0) q, COALESCE(SUM(value_paise),0) v FROM stock_moves WHERE item_id=?"
    args = [item_id]
    if upto:
        sql += " AND date<=?"
        args.append(upto)
    r = conn.execute(sql, args).fetchone()
    return r["q"], r["v"]


def post_move(conn, *, date, item_id, qty, value, move_type, source_type, source_id,
              source_ref, user_id, batch_no=None, expiry_date=None, note=None):
    conn.execute(
        """INSERT INTO stock_moves(date,item_id,qty_base,value_paise,move_type,source_type,source_id,
               source_ref,batch_no,expiry_date,note,created_by,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (date, item_id, qty, value, move_type, source_type, source_id, source_ref,
         batch_no, expiry_date, note, user_id, now()),
    )


def issue_value(conn, item_id, qty):
    """Value of taking `qty` out of stock at the current weighted-average cost.
    Refuses to go negative. Taking the whole balance takes the whole value,
    so no rounding residue is ever left behind."""
    it = get_item(conn, item_id)
    q, v = balance(conn, item_id)
    if qty > q:
        raise BusinessError(
            f"Insufficient stock of {it['name']}: need {fmt_qty(qty, it)}, have {fmt_qty(q, it)}")
    if qty == q:
        return v
    return mul_div(qty, v, q)


def avg_rate_paise(conn, item_id):
    """Weighted-average rate per stock unit (for display)."""
    it = get_item(conn, item_id)
    q, v = balance(conn, item_id)
    if q <= 0:
        return 0
    _, f = factor(it["stock_unit"], it)
    return mul_div(v, f, q)


def fg_batches(conn, item_id):
    """Batch-wise balances of a finished good, earliest expiry first (FEFO)."""
    return conn.execute(
        """SELECT batch_no, MIN(expiry_date) expiry_date, SUM(qty_base) qty
             FROM stock_moves WHERE item_id=? AND qty_base<>0
            GROUP BY batch_no HAVING SUM(qty_base) > 0
            ORDER BY COALESCE(MIN(expiry_date),'9999-12-31'), batch_no""",
        (item_id,),
    ).fetchall()


def post_opening(conn, user_id, date, item_id, qty_base, rate_paise, batch_no=None, expiry_date=None):
    it = get_item(conn, item_id)
    _, f = factor(it["stock_unit"], it)
    value = mul_div(qty_base, rate_paise, f)
    with tx(conn):
        post_move(conn, date=date, item_id=item_id, qty=qty_base, value=value, move_type="OPENING",
                  source_type="OPENING", source_id=None, source_ref="Opening balance",
                  user_id=user_id, batch_no=batch_no or ("OPENING" if it["kind"] == "FG" else None),
                  expiry_date=expiry_date)


def adjust_stock(conn, user_id, date, item_id, qty_base, reason):
    """Physical-count correction. Positive adds at average rate; negative removes at average rate."""
    if not reason:
        raise BusinessError("Reason is required for a stock adjustment")
    it = get_item(conn, item_id)
    with tx(conn):
        if qty_base < 0:
            value = -issue_value(conn, item_id, -qty_base)
        else:
            q, v = balance(conn, item_id)
            value = mul_div(qty_base, v, q) if q > 0 else 0
        num = next_number(conn, "ADJ", date)
        post_move(conn, date=date, item_id=item_id, qty=qty_base, value=value, move_type="ADJUSTMENT",
                  source_type="ADJUSTMENT", source_id=None, source_ref=num, user_id=user_id,
                  batch_no="ADJ" if it["kind"] == "FG" else None, note=reason)
        audit(conn, user_id, "ADJUST", "item", item_id, {"qty_base": qty_base, "reason": reason, "ref": num})
        return num


# ---------------------------------------------------------------- purchases
def record_purchase(conn, user_id, supplier_id, date, supplier_invoice_no, lines):
    """lines: [{item_id, qty_base, rate_paise (per stock unit), gst_rate_bp, batch_no, expiry_date}]

    Inventory is valued at the taxable amount: input GST is claimed as credit,
    so it is not part of the cost of the material."""
    if not lines:
        raise BusinessError("Add at least one line")
    with tx(conn):
        number = next_number(conn, "PUR", date)
        cur = conn.execute(
            "INSERT INTO purchases(number,supplier_id,date,supplier_invoice_no,created_by,created_at) VALUES (?,?,?,?,?,?)",
            (number, supplier_id, date, supplier_invoice_no, user_id, now()))
        pid = cur.lastrowid
        taxable = tax = 0
        for l in lines:
            it = get_item(conn, l["item_id"])
            if it["kind"] == "FG":
                raise BusinessError("Finished goods are produced, not purchased")
            if l["qty_base"] <= 0:
                raise BusinessError("Quantity must be positive")
            _, f = factor(it["stock_unit"], it)
            amount = mul_div(l["qty_base"], l["rate_paise"], f)
            t = mul_div(amount, l.get("gst_rate_bp", 0), 10000)
            conn.execute(
                """INSERT INTO purchase_lines(purchase_id,item_id,qty_base,rate_paise,amount_paise,gst_rate_bp,tax_paise,batch_no,expiry_date)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (pid, it["id"], l["qty_base"], l["rate_paise"], amount, l.get("gst_rate_bp", 0), t,
                 l.get("batch_no"), l.get("expiry_date")))
            post_move(conn, date=date, item_id=it["id"], qty=l["qty_base"], value=amount,
                      move_type="PURCHASE", source_type="PURCHASE", source_id=pid, source_ref=number,
                      user_id=user_id, batch_no=l.get("batch_no"), expiry_date=l.get("expiry_date"))
            taxable += amount
            tax += t
        conn.execute("UPDATE purchases SET taxable_paise=?, tax_paise=?, total_paise=? WHERE id=?",
                     (taxable, tax, taxable + tax, pid))
        audit(conn, user_id, "CREATE", "purchase", pid, {"number": number, "lines": lines})
        return pid


# ---------------------------------------------------------------- BOM
def active_bom(conn, product_id):
    bom = conn.execute("SELECT * FROM boms WHERE product_id=? AND active=1 ORDER BY version DESC LIMIT 1",
                       (product_id,)).fetchone()
    if not bom:
        raise BusinessError("This product has no active BOM")
    lines = conn.execute(
        """SELECT bl.*, i.name, i.code, i.kind, i.base_unit, i.stock_unit, i.carton_qty
             FROM bom_lines bl JOIN items i ON i.id=bl.item_id WHERE bl.bom_id=? ORDER BY i.kind DESC, bl.id""",
        (bom["id"],)).fetchall()
    return bom, lines


def save_bom(conn, user_id, product_id, batch_output_qty, lines, notes=None):
    """Creates a new BOM version (old runs keep pointing at the version they used)."""
    if batch_output_qty <= 0 or not lines:
        raise BusinessError("BOM needs an expected output and at least one line")
    with tx(conn):
        r = conn.execute("SELECT COALESCE(MAX(version),0) v FROM boms WHERE product_id=?", (product_id,)).fetchone()
        conn.execute("UPDATE boms SET active=0 WHERE product_id=?", (product_id,))
        cur = conn.execute("INSERT INTO boms(product_id,version,batch_output_qty,active,notes) VALUES (?,?,?,1,?)",
                           (product_id, r["v"] + 1, batch_output_qty, notes))
        for l in lines:
            conn.execute("INSERT INTO bom_lines(bom_id,item_id,qty_base,basis) VALUES (?,?,?,?)",
                         (cur.lastrowid, l["item_id"], l["qty_base"], l.get("basis", "ISSUE")))
        audit(conn, user_id, "CREATE", "bom", cur.lastrowid, {"product_id": product_id, "version": r["v"] + 1,
                                                               "batch_output_qty": batch_output_qty, "lines": lines})
        return cur.lastrowid


def plan_run(conn, product_id, batch_milli=1000):
    """Standard quantities for a proposed run (used to pre-fill the production form)."""
    bom, lines = active_bom(conn, product_id)
    out = []
    for l in lines:
        planned = mul_div(l["qty_base"], batch_milli, 1000)
        q, _ = balance(conn, l["item_id"])
        out.append({"line": l, "planned": planned, "on_hand": q})
    return bom, mul_div(bom["batch_output_qty"], batch_milli, 1000), out


# ---------------------------------------------------------------- production
def post_production_run(conn, user_id, *, date, product_id, batch_milli, actual_output,
                        issues, damaged=None, scrap_g=0, notes=None, tolerance_bp=None):
    """Post one production run.

    issues  : {item_id: actual qty_base}   for BOM lines with basis ISSUE
    damaged : {item_id: damaged qty_base}  for BOM lines with basis PER_OUTPUT
              (actual pouches = good packets x std-per-packet + damaged)

    Effects, all in one transaction:
      * each material: stock -actual at weighted-average cost   (PROD_ISSUE)
      * finished good: stock +actual_output, valued at material cost (PROD_OUTPUT)
      * planned vs actual for every line and for yield, flagged beyond tolerance
    """
    damaged = damaged or {}
    if tolerance_bp is None:
        tolerance_bp = int(setting(conn, "variance_tolerance_bp", DEFAULT_TOLERANCE_BP))
    if batch_milli <= 0:
        raise BusinessError("Batch size must be positive")
    if actual_output < 0:
        raise BusinessError("Output cannot be negative")
    product = get_item(conn, product_id)
    bom, lines = active_bom(conn, product_id)
    planned_output = mul_div(bom["batch_output_qty"], batch_milli, 1000)

    with tx(conn):
        number = next_number(conn, "RUN", date)
        seq = number.rsplit("/", 1)[1]
        batch_no = f"{product['code']}-{date.replace('-', '')}-{seq}"
        expiry = None
        if product["shelf_life_days"]:
            expiry = (_date.fromisoformat(date) + timedelta(days=product["shelf_life_days"])).isoformat()
        cur = conn.execute(
            """INSERT INTO production_runs(number,date,product_id,bom_id,batch_milli,planned_output,actual_output,
                   scrap_g,batch_no,expiry_date,tolerance_bp,notes,created_by,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (number, date, product_id, bom["id"], batch_milli, planned_output, actual_output, scrap_g,
             batch_no, expiry, tolerance_bp, notes, user_id, now()))
        run_id = cur.lastrowid
        material = 0
        for l in lines:
            planned = mul_div(l["qty_base"], batch_milli, 1000)
            if l["basis"] == "PER_OUTPUT":
                wasted = int(damaged.get(l["item_id"], 0))
                actual = mul_div(l["qty_base"], actual_output, bom["batch_output_qty"]) + wasted
            else:
                wasted = 0
                if l["item_id"] not in issues:
                    raise BusinessError(f"Enter the actual quantity issued for {l['name']}")
                actual = int(issues[l["item_id"]])
            if actual < 0:
                raise BusinessError("Quantities cannot be negative")
            value = issue_value(conn, l["item_id"], actual) if actual else 0
            var = change_bp(actual, planned)
            flagged = 1 if abs(var) > tolerance_bp else 0
            conn.execute(
                """INSERT INTO production_lines(run_id,item_id,planned_qty_base,actual_qty_base,wastage_qty_base,
                       value_paise,variance_bp,flagged) VALUES (?,?,?,?,?,?,?,?)""",
                (run_id, l["item_id"], planned, actual, wasted, value, var, flagged))
            if actual:
                post_move(conn, date=date, item_id=l["item_id"], qty=-actual, value=-value,
                          move_type="PROD_ISSUE", source_type="RUN", source_id=run_id, source_ref=number,
                          user_id=user_id, note=f"Issued to {number}" + (f", {wasted} damaged" if wasted else ""))
            material += value
        yvar = change_bp(actual_output, planned_output)
        yflag = 1 if abs(yvar) > tolerance_bp else 0
        if actual_output:
            post_move(conn, date=date, item_id=product_id, qty=actual_output, value=material,
                      move_type="PROD_OUTPUT", source_type="RUN", source_id=run_id, source_ref=number,
                      user_id=user_id, batch_no=batch_no, expiry_date=expiry)
        conn.execute("UPDATE production_runs SET material_cost_paise=?, yield_variance_bp=?, yield_flagged=? WHERE id=?",
                     (material, yvar, yflag, run_id))
        audit(conn, user_id, "POST", "production_run", run_id,
              {"number": number, "actual_output": actual_output, "issues": issues, "damaged": damaged})
        return run_id


def reverse_production_run(conn, user_id, run_id, reason):
    """Runs are never edited or deleted: a wrong run is reversed (mirror movements) and re-entered."""
    if not reason:
        raise BusinessError("Reason is required")
    run = conn.execute("SELECT * FROM production_runs WHERE id=?", (run_id,)).fetchone()
    if run["status"] != "POSTED":
        raise BusinessError("Run is already reversed")
    with tx(conn):
        moves = conn.execute("SELECT * FROM stock_moves WHERE source_type='RUN' AND source_id=?", (run_id,)).fetchall()
        for m in moves:
            if m["qty_base"] > 0:  # output: make sure it hasn't been sold
                q, _ = balance(conn, m["item_id"])
                if q < m["qty_base"]:
                    raise BusinessError("Output of this run has already been dispatched; cannot reverse")
            post_move(conn, date=today(), item_id=m["item_id"], qty=-m["qty_base"], value=-m["value_paise"],
                      move_type="REVERSAL", source_type="RUN", source_id=run_id, source_ref=run["number"],
                      user_id=user_id, batch_no=m["batch_no"], expiry_date=m["expiry_date"],
                      note=f"Reversal: {reason}")
        conn.execute("UPDATE production_runs SET status='REVERSED' WHERE id=?", (run_id,))
        audit(conn, user_id, "REVERSE", "production_run", run_id, {"reason": reason})


def add_overhead(conn, user_id, *, date, category, amount_paise, run_id=None, notes=None):
    """Run-specific overheads are absorbed into that run's finished-goods value (ledger
    move with qty 0). Month-level overheads (run_id=None) are allocated in the costing
    report by output weight."""
    with tx(conn):
        cur = conn.execute(
            "INSERT INTO overheads(date,month,run_id,category,amount_paise,notes,created_by,created_at) VALUES (?,?,?,?,?,?,?,?)",
            (date, date[:7], run_id, category, amount_paise, notes, user_id, now()))
        if run_id:
            run = conn.execute("SELECT * FROM production_runs WHERE id=?", (run_id,)).fetchone()
            if run["status"] != "POSTED":
                raise BusinessError("Run is reversed")
            post_move(conn, date=date, item_id=run["product_id"], qty=0, value=amount_paise,
                      move_type="OVERHEAD_ABSORB", source_type="OVERHEAD", source_id=cur.lastrowid,
                      source_ref=run["number"], user_id=user_id, batch_no=run["batch_no"],
                      note=f"{category} absorbed into {run['number']}")
        audit(conn, user_id, "CREATE", "overhead", cur.lastrowid,
              {"category": category, "amount_paise": amount_paise, "run_id": run_id})
        return cur.lastrowid


def run_costing(conn, run_id):
    """Cost per packet = (materials at weighted average + run overheads + share of monthly overheads)
    / good packets. Monthly overheads are shared by output weight (packets x net grams)."""
    run = conn.execute(
        "SELECT r.*, i.name product, i.pack_weight_g, i.sale_price_paise FROM production_runs r JOIN items i ON i.id=r.product_id WHERE r.id=?",
        (run_id,)).fetchone()
    direct = conn.execute("SELECT category, SUM(amount_paise) a FROM overheads WHERE run_id=? GROUP BY category",
                          (run_id,)).fetchall()
    direct_by = {r["category"]: r["a"] for r in direct}
    month = run["date"][:7]
    pool = conn.execute("SELECT COALESCE(SUM(amount_paise),0) a FROM overheads WHERE run_id IS NULL AND month=?",
                        (month,)).fetchone()["a"]
    allocated = 0
    if pool:
        runs = conn.execute(
            """SELECT r.id, r.actual_output*COALESCE(i.pack_weight_g,1) w FROM production_runs r JOIN items i ON i.id=r.product_id
                WHERE substr(r.date,1,7)=? AND r.status='POSTED'""", (month,)).fetchall()
        total_w = sum(r["w"] for r in runs)
        mine = next((r["w"] for r in runs if r["id"] == run_id), 0)
        allocated = mul_div(pool, mine, total_w) if total_w else 0
    total = run["material_cost_paise"] + sum(direct_by.values()) + allocated
    per_packet = mul_div(total, 1, run["actual_output"]) if run["actual_output"] else 0
    sp = run["sale_price_paise"] or 0
    margin = sp - per_packet
    return {
        "run": run,
        "material": run["material_cost_paise"],
        "labour": direct_by.get("LABOUR", 0),
        "power_gas": direct_by.get("POWER_GAS", 0),
        "other": direct_by.get("OTHER", 0),
        "allocated": allocated,
        "total": total,
        "per_packet": per_packet,
        "sale_price": sp,
        "margin": margin,
        "margin_bp": mul_div(margin, 10000, sp) if sp else 0,
    }


# ---------------------------------------------------------------- sales
def price_for(conn, customer_id, item_id):
    r = conn.execute("SELECT price_paise FROM customer_prices WHERE customer_id=? AND item_id=?",
                     (customer_id, item_id)).fetchone()
    if r:
        return r["price_paise"]
    return get_item(conn, item_id)["sale_price_paise"]


def create_order(conn, user_id, customer_id, lines, *, date=None, client_uuid=None, remarks=None):
    """lines: [(item_id, qty_packets)]. Prices come from the price list, not the salesman.
    client_uuid makes offline re-sends idempotent."""
    date = date or today()
    if client_uuid:
        r = conn.execute("SELECT id FROM orders WHERE client_uuid=?", (client_uuid,)).fetchone()
        if r:
            return r["id"]
    lines = [(int(i), int(q)) for i, q in lines if int(q) > 0]
    if not lines:
        raise BusinessError("Order has no quantities")
    with tx(conn):
        number = next_number(conn, "SO", date)
        cur = conn.execute(
            "INSERT INTO orders(number,client_uuid,date,salesman_id,customer_id,status,remarks,created_at) VALUES (?,?,?,?,?,?,?,?)",
            (number, client_uuid, date, user_id, customer_id, "SUBMITTED", remarks, now()))
        oid = cur.lastrowid
        for item_id, qty in lines:
            it = get_item(conn, item_id)
            if it["kind"] != "FG":
                raise BusinessError("Only finished goods can be ordered")
            conn.execute("INSERT INTO order_lines(order_id,item_id,qty,rate_paise) VALUES (?,?,?,?)",
                         (oid, item_id, qty, price_for(conn, customer_id, item_id)))
        audit(conn, user_id, "CREATE", "order", oid, {"number": number, "lines": lines})
        return oid


def get_order(conn, order_id):
    o = conn.execute(
        """SELECT o.*, c.name customer, c.state_code, c.state_name, c.gstin, c.ctype, u.full_name salesman
             FROM orders o JOIN customers c ON c.id=o.customer_id JOIN users u ON u.id=o.salesman_id WHERE o.id=?""",
        (order_id,)).fetchone()
    if not o:
        raise BusinessError("Order not found")
    lines = conn.execute(
        """SELECT ol.*, i.name, i.code, i.hsn, i.gst_rate_bp, i.carton_qty, i.base_unit, i.stock_unit
             FROM order_lines ol JOIN items i ON i.id=ol.item_id WHERE ol.order_id=?""", (order_id,)).fetchall()
    return o, lines


def reserved_qty(conn, item_id, exclude_order=None):
    """Packets promised to approved / invoiced orders that have not left the factory yet."""
    r = conn.execute(
        """SELECT COALESCE(SUM(ol.qty),0) q FROM order_lines ol JOIN orders o ON o.id=ol.order_id
            WHERE ol.item_id=? AND o.status IN ('APPROVED','INVOICED') AND o.id<>?""",
        (item_id, exclude_order or 0)).fetchone()
    return r["q"]


def stock_check(conn, order_id):
    o, lines = get_order(conn, order_id)
    out = []
    for l in lines:
        on_hand, _ = balance(conn, l["item_id"])
        reserved = reserved_qty(conn, l["item_id"], exclude_order=order_id)
        available = on_hand - reserved
        shortage = max(0, l["qty"] - available)
        bom_yield = None
        try:
            bom, _ = active_bom(conn, l["item_id"])
            bom_yield = bom["batch_output_qty"]
        except BusinessError:
            pass
        out.append({
            "line": l, "on_hand": on_hand, "reserved": reserved, "available": available,
            "shortage": shortage,
            "batches_needed": math.ceil(shortage / bom_yield) if shortage and bom_yield else 0,
        })
    return out


def tax_preview(conn, order_id):
    o, lines = get_order(conn, order_id)
    intra = o["state_code"] == setting(conn, "company_state_code", "33")
    taxable = cg = sg = ig = 0
    for l in lines:
        t = l["qty"] * l["rate_paise"]
        c, s, i = gst_split(t, l["gst_rate_bp"], intra)
        taxable += t; cg += c; sg += s; ig += i
    return {"intra": intra, "taxable": taxable, "cgst": cg, "sgst": sg, "igst": ig, "total": taxable + cg + sg + ig}


def edit_order_line(conn, user_id, line_id, qty, rate_paise):
    with tx(conn):
        l = conn.execute("SELECT ol.*, o.status FROM order_lines ol JOIN orders o ON o.id=ol.order_id WHERE ol.id=?",
                         (line_id,)).fetchone()
        if l["status"] not in ("SUBMITTED", "ON_HOLD"):
            raise BusinessError("Only orders awaiting approval can be edited")
        if qty <= 0 or rate_paise < 0:
            raise BusinessError("Quantity must be positive")
        conn.execute("UPDATE order_lines SET qty=?, rate_paise=? WHERE id=?", (qty, rate_paise, line_id))
        audit(conn, user_id, "EDIT", "order_line", line_id,
              {"order_id": l["order_id"], "old": {"qty": l["qty"], "rate": l["rate_paise"]},
               "new": {"qty": qty, "rate": rate_paise}})


def credit_check(conn, order_id):
    """Would this order push the customer past their credit limit?
    exposure = unpaid invoices + approved/invoiced-but-unbilled orders + this order (with GST)."""
    o, _ = get_order(conn, order_id)
    limit = conn.execute("SELECT credit_limit_paise FROM customers WHERE id=?", (o["customer_id"],)).fetchone()[0]
    outstanding = customer_outstanding(conn, o["customer_id"])
    pending = 0
    for r in conn.execute("SELECT id FROM orders WHERE customer_id=? AND status='APPROVED' AND id<>?", (o["customer_id"], order_id)):
        pending += tax_preview(conn, r["id"])["total"]
    this = tax_preview(conn, order_id)["total"]
    after = outstanding + pending + this
    return {"limit": limit, "outstanding": outstanding, "pending": pending, "this": this, "after": after,
            "over": bool(limit) and after > limit, "headroom": (limit - outstanding - pending) if limit else None}


def approve_order(conn, user_id, order_id, credit_override=None):
    with tx(conn):
        o, _ = get_order(conn, order_id)
        if o["status"] not in ("SUBMITTED", "ON_HOLD"):
            raise BusinessError(f"Order is {o['status']}, cannot approve")
        short = [c for c in stock_check(conn, order_id) if c["shortage"] > 0]
        if short:
            msg = "; ".join(f"{c['line']['name']}: short by {c['shortage']} pkt (available {c['available']})"
                            for c in short)
            raise BusinessError("Insufficient finished-goods stock - " + msg)
        cr = credit_check(conn, order_id)
        if cr["over"]:
            if not credit_override:
                raise BusinessError(f"Credit limit exceeded: {o['customer']} would owe {fmt_money(cr['after'])} "
                                    f"against a limit of {fmt_money(cr['limit'])}. Give an override reason to approve anyway.")
            audit(conn, user_id, "CREDIT_OVERRIDE", "order", order_id,
                  {"reason": credit_override, "limit": cr["limit"], "after": cr["after"]})
        conn.execute("UPDATE orders SET status='APPROVED' WHERE id=?", (order_id,))
        audit(conn, user_id, "APPROVE", "order", order_id)


def set_order_status(conn, user_id, order_id, status, reason=None):
    """Reject or put on hold (waiting for production)."""
    assert status in ("REJECTED", "ON_HOLD")
    with tx(conn):
        o, _ = get_order(conn, order_id)
        if o["status"] not in ("SUBMITTED", "ON_HOLD"):
            raise BusinessError(f"Order is {o['status']}")
        conn.execute("UPDATE orders SET status=?, remarks=COALESCE(?,remarks) WHERE id=?", (status, reason, order_id))
        audit(conn, user_id, status, "order", order_id, {"reason": reason})


def raise_invoice(conn, user_id, order_id, date=None):
    date = date or today()
    with tx(conn):
        o, lines = get_order(conn, order_id)
        if o["status"] != "APPROVED":
            raise BusinessError("Only approved orders can be invoiced")
        intra = o["state_code"] == setting(conn, "company_state_code", "33")
        number = next_number(conn, "INV", date)
        cur = conn.execute(
            """INSERT INTO invoices(number,fy,date,order_id,customer_id,place_of_supply,intra_state,taxable_paise,
                   cgst_paise,sgst_paise,igst_paise,total_paise,created_by,created_at)
               VALUES (?,?,?,?,?,?,?,0,0,0,0,0,?,?)""",
            (number, fy_of(date), date, order_id, o["customer_id"], o["state_code"], 1 if intra else 0, user_id, now()))
        inv = cur.lastrowid
        T = C = S = I = 0
        for l in lines:
            taxable = l["qty"] * l["rate_paise"]
            c, s, i = gst_split(taxable, l["gst_rate_bp"], intra)
            conn.execute(
                """INSERT INTO invoice_lines(invoice_id,item_id,hsn,qty,rate_paise,taxable_paise,gst_rate_bp,cgst_paise,sgst_paise,igst_paise)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (inv, l["item_id"], l["hsn"], l["qty"], l["rate_paise"], taxable, l["gst_rate_bp"], c, s, i))
            T += taxable; C += c; S += s; I += i
        conn.execute("UPDATE invoices SET taxable_paise=?,cgst_paise=?,sgst_paise=?,igst_paise=?,total_paise=? WHERE id=?",
                     (T, C, S, I, T + C + S + I, inv))
        conn.execute("UPDATE orders SET status='INVOICED' WHERE id=?", (order_id,))
        audit(conn, user_id, "CREATE", "invoice", inv, {"number": number, "total": T + C + S + I})
        return inv


def dispatch_invoice(conn, user_id, invoice_id, date=None, vehicle_no=None):
    """Finished goods leave the factory: stock goes down batch by batch, earliest expiry first."""
    date = date or today()
    with tx(conn):
        inv = conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
        if inv["status"] != "POSTED" or inv["dispatched_on"]:
            raise BusinessError("Invoice is cancelled or already dispatched")
        lines = conn.execute("SELECT * FROM invoice_lines WHERE invoice_id=?", (invoice_id,)).fetchall()
        for l in lines:
            value_total = issue_value(conn, l["item_id"], l["qty"])  # also checks stock
            remaining, value_left = l["qty"], value_total
            for b in fg_batches(conn, l["item_id"]):
                if remaining == 0:
                    break
                take = min(remaining, b["qty"])
                v = value_left if take == remaining else mul_div(value_total, take, l["qty"])
                post_move(conn, date=date, item_id=l["item_id"], qty=-take, value=-v, move_type="SALE_DISPATCH",
                          source_type="INVOICE", source_id=invoice_id, source_ref=inv["number"], user_id=user_id,
                          batch_no=b["batch_no"], expiry_date=b["expiry_date"])
                remaining -= take
                value_left -= v
        conn.execute("UPDATE invoices SET dispatched_on=?, vehicle_no=? WHERE id=?", (date, vehicle_no, invoice_id))
        conn.execute("UPDATE orders SET status='DISPATCHED' WHERE id=?", (inv["order_id"],))
        audit(conn, user_id, "DISPATCH", "invoice", invoice_id, {"vehicle_no": vehicle_no})


def invoice_outstanding(conn, invoice_id):
    inv = conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
    paid = conn.execute("SELECT COALESCE(SUM(amount_paise),0) a FROM payments WHERE invoice_id=?",
                        (invoice_id,)).fetchone()["a"]
    credited = conn.execute("SELECT COALESCE(SUM(total_paise),0) a FROM credit_notes WHERE invoice_id=?",
                            (invoice_id,)).fetchone()["a"]
    return inv["total_paise"] - paid - credited


def record_payment(conn, user_id, *, customer_id, amount_paise, date=None, invoice_id=None, mode="CASH", reference=None):
    date = date or today()
    if amount_paise <= 0:
        raise BusinessError("Amount must be positive")
    with tx(conn):
        if invoice_id:
            inv = conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
            if inv["customer_id"] != customer_id:
                raise BusinessError("Invoice belongs to another customer")
            due = invoice_outstanding(conn, invoice_id)
            if amount_paise > due:
                raise BusinessError(f"Payment {fmt_money(amount_paise)} exceeds invoice balance {fmt_money(due)}")
        number = next_number(conn, "RCPT", date)
        cur = conn.execute(
            """INSERT INTO payments(number,date,customer_id,invoice_id,amount_paise,mode,reference,created_by,created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (number, date, customer_id, invoice_id, amount_paise, mode, reference, user_id, now()))
        audit(conn, user_id, "CREATE", "payment", cur.lastrowid, {"amount": amount_paise, "invoice_id": invoice_id})
        return cur.lastrowid


def customer_outstanding(conn, customer_id):
    inv = conn.execute("SELECT COALESCE(SUM(total_paise),0) a FROM invoices WHERE customer_id=?", (customer_id,)).fetchone()["a"]
    cn = conn.execute("""SELECT COALESCE(SUM(cn.total_paise),0) a FROM credit_notes cn JOIN invoices i ON i.id=cn.invoice_id
                          WHERE i.customer_id=?""", (customer_id,)).fetchone()["a"]
    paid = conn.execute("SELECT COALESCE(SUM(amount_paise),0) a FROM payments WHERE customer_id=?", (customer_id,)).fetchone()["a"]
    return inv - cn - paid


def cancel_invoice(conn, user_id, invoice_id, reason, date=None):
    """Posted invoices are not deleted. A credit note reverses the tax and the receivable;
    if goods had left, they come back into stock at the value they went out."""
    date = date or today()
    if not reason:
        raise BusinessError("Reason is required")
    with tx(conn):
        inv = conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
        if inv["status"] != "POSTED":
            raise BusinessError("Already cancelled")
        paid = conn.execute("SELECT COALESCE(SUM(amount_paise),0) a FROM payments WHERE invoice_id=?",
                            (invoice_id,)).fetchone()["a"]
        if paid:
            raise BusinessError("Payments are recorded against this invoice; refund/reallocate them first")
        number = next_number(conn, "CN", date)
        cur = conn.execute(
            """INSERT INTO credit_notes(number,date,invoice_id,reason,taxable_paise,cgst_paise,sgst_paise,igst_paise,total_paise,created_by,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (number, date, invoice_id, reason, inv["taxable_paise"], inv["cgst_paise"], inv["sgst_paise"],
             inv["igst_paise"], inv["total_paise"], user_id, now()))
        for m in conn.execute("SELECT * FROM stock_moves WHERE source_type='INVOICE' AND source_id=?", (invoice_id,)).fetchall():
            post_move(conn, date=date, item_id=m["item_id"], qty=-m["qty_base"], value=-m["value_paise"],
                      move_type="SALE_RETURN", source_type="CREDIT_NOTE", source_id=cur.lastrowid, source_ref=number,
                      user_id=user_id, batch_no=m["batch_no"], expiry_date=m["expiry_date"], note=reason)
        conn.execute("UPDATE invoices SET status='CANCELLED' WHERE id=?", (invoice_id,))
        conn.execute("UPDATE orders SET status='CANCELLED' WHERE id=?", (inv["order_id"],))
        audit(conn, user_id, "CANCEL", "invoice", invoice_id, {"credit_note": number, "reason": reason})
        return cur.lastrowid


# ---------------------------------------------------------------- dashboard helpers
def low_stock(conn):
    out = []
    for it in conn.execute("SELECT * FROM items WHERE active=1 AND reorder_level>0").fetchall():
        q, _ = balance(conn, it["id"])
        if q <= it["reorder_level"]:
            out.append((it, q))
    return out


def production_plan(conn):
    """'To fulfil pending orders, make N batches' per product."""
    rows = conn.execute(
        """SELECT ol.item_id, SUM(ol.qty) q FROM order_lines ol JOIN orders o ON o.id=ol.order_id
            WHERE o.status IN ('SUBMITTED','ON_HOLD','APPROVED','INVOICED') GROUP BY ol.item_id""").fetchall()
    out = []
    for r in rows:
        it = get_item(conn, r["item_id"])
        on_hand, _ = balance(conn, it["id"])
        short = max(0, r["q"] - on_hand)
        try:
            bom, _ = active_bom(conn, it["id"])
            batches = math.ceil(short / bom["batch_output_qty"]) if short else 0
        except BusinessError:
            batches = None
        out.append({"item": it, "pending": r["q"], "on_hand": on_hand, "short": short, "batches": batches})
    return out


# ---------------------------------------------------------------- batch traceability (recall)
def batch_trace(conn, batch_no):
    """Where did a finished-goods batch come from and where did it go?"""
    run = conn.execute("""SELECT r.*, i.name product FROM production_runs r JOIN items i ON i.id=r.product_id
                           WHERE r.batch_no=?""", (batch_no,)).fetchone()
    moves = conn.execute("""SELECT m.*, i.name item FROM stock_moves m JOIN items i ON i.id=m.item_id
                             WHERE m.batch_no=? ORDER BY m.date, m.id""", (batch_no,)).fetchall()
    if not moves:
        raise BusinessError(f"No stock movements for batch {batch_no}")
    shipments = conn.execute(
        """SELECT inv.id invoice_id, inv.number, inv.date, inv.status, c.name customer, c.phone, c.state_name,
                  -SUM(m.qty_base) qty
             FROM stock_moves m JOIN invoices inv ON inv.id=m.source_id JOIN customers c ON c.id=inv.customer_id
            WHERE m.batch_no=? AND m.source_type='INVOICE' GROUP BY inv.id ORDER BY inv.date""", (batch_no,)).fetchall()
    returned = conn.execute("SELECT COALESCE(SUM(qty_base),0) FROM stock_moves WHERE batch_no=? AND move_type='SALE_RETURN'",
                            (batch_no,)).fetchone()[0]
    materials = []
    if run:
        for pl in conn.execute(
                """SELECT pl.*, it.name, it.base_unit, it.stock_unit, it.carton_qty FROM production_lines pl
                     JOIN items it ON it.id=pl.item_id WHERE pl.run_id=?""", (run["id"],)).fetchall():
            buys = conn.execute(
                """SELECT DISTINCT p.number, p.date, s.name FROM purchase_lines l JOIN purchases p ON p.id=l.purchase_id
                     JOIN suppliers s ON s.id=p.supplier_id WHERE l.item_id=? AND p.date<=? ORDER BY p.date DESC, p.id DESC""",
                (pl["item_id"], run["date"])).fetchall()
            m = dict(pl)
            m["recent"] = [f"{b['number']} · {b['name']} · {b['date']}" for b in buys[:3]]
            m["older"] = max(0, len(buys) - 3)
            materials.append(m)
    on_hand = sum(m["qty_base"] for m in moves)
    return {"run": run, "moves": moves, "shipments": shipments, "on_hand": on_hand, "returned": returned,
            "materials": materials, "expiry": moves[0]["expiry_date"]}


def all_batches(conn):
    return conn.execute(
        """SELECT m.batch_no, MIN(m.expiry_date) expiry, i.name product, SUM(m.qty_base) on_hand,
                  SUM(CASE WHEN m.move_type IN ('PROD_OUTPUT','OPENING') THEN m.qty_base ELSE 0 END) made,
                  COUNT(DISTINCT CASE WHEN m.source_type='INVOICE' THEN m.source_id END) invoices
             FROM stock_moves m JOIN items i ON i.id=m.item_id
            WHERE i.kind='FG' AND m.batch_no IS NOT NULL GROUP BY m.batch_no ORDER BY MIN(m.date) DESC, m.batch_no DESC""").fetchall()


# ---------------------------------------------------------------- salesman targets
def salesman_stats(conn, month=None):
    """Invoiced taxable value per salesman for a month vs their monthly target."""
    month = month or today()[:7]
    rows = []
    for u in conn.execute("SELECT * FROM users WHERE role='salesman' AND active=1 ORDER BY full_name"):
        r = conn.execute(
            """SELECT COALESCE(SUM(i.taxable_paise),0) sales, COUNT(DISTINCT i.id) n,
                      COUNT(DISTINCT i.customer_id) shops
                 FROM invoices i JOIN orders o ON o.id=i.order_id
                WHERE o.salesman_id=? AND i.status='POSTED' AND substr(i.date,1,7)=?""", (u["id"], month)).fetchone()
        orders = conn.execute("SELECT COUNT(*) FROM orders WHERE salesman_id=? AND substr(date,1,7)=?",
                              (u["id"], month)).fetchone()[0]
        target = u["monthly_target_paise"]
        rows.append({"id": u["id"], "name": u["full_name"], "sales": r["sales"], "invoices": r["n"], "shops": r["shops"],
                     "orders": orders, "target": target, "pct": mul_div(r["sales"], 100, target) if target else None})
    rows.sort(key=lambda x: -x["sales"])
    return month, rows


# ---------------------------------------------------------------- notifications
def alerts(conn, role, user_id=None):
    """Things that need someone's attention, for the bell in the top bar."""
    out = []

    def add(level, icon, title, sub, url):
        out.append({"level": level, "icon": icon, "title": title, "sub": sub, "url": url})

    if role in ("admin", "owner"):
        for o in conn.execute("""SELECT o.id, o.number, c.name, o.status FROM orders o JOIN customers c ON c.id=o.customer_id
                                  WHERE o.status IN ('SUBMITTED','ON_HOLD') ORDER BY o.id"""):
            short = any(x["shortage"] for x in stock_check(conn, o["id"]))
            if o["status"] == "SUBMITTED":
                add("warning", "🧾", f"{o['number']} waiting for approval", o["name"] + (" · stock short" if short else ""), f"/orders/{o['id']}")
            elif not short:
                add("good", "✅", f"{o['number']} can now be approved", f"{o['name']} · stock is available again", f"/orders/{o['id']}")
        for i in conn.execute("""SELECT i.id, i.number, i.date, c.name FROM invoices i JOIN customers c ON c.id=i.customer_id
                                  WHERE i.status='POSTED' AND julianday(?) - julianday(i.date) > 30""", (today(),)):
            due = invoice_outstanding(conn, i["id"])
            if due > 0:
                add("critical", "⏰", f"{i['name']} overdue {fmt_money(due)}", f"{i['number']} from {i['date']}", f"/invoices/{i['id']}")
        for c in conn.execute("SELECT * FROM customers WHERE credit_limit_paise>0"):
            o = customer_outstanding(conn, c["id"])
            if o > c["credit_limit_paise"]:
                add("critical", "💳", f"{c['name']} over credit limit", f"owes {fmt_money(o)} · limit {fmt_money(c['credit_limit_paise'])}", "/payments")
        for i in conn.execute("SELECT id, number FROM invoices WHERE status='POSTED' AND dispatched_on IS NULL"):
            add("warning", "🚚", f"{i['number']} not dispatched yet", "goods still in the factory", f"/invoices/{i['id']}")
    if role in ("production", "admin", "owner"):
        for it, q in low_stock(conn):
            add("critical", "📦", f"Low stock: {it['name']}", f"{fmt_qty(q, it)} left · reorder at {fmt_qty(it['reorder_level'], it)}",
                "/purchases" if role != "owner" else "/stock")
        for p in production_plan(conn):
            if p["short"]:
                add("warning", "🏭", f"Make {p['batches']} batch(es) of {p['item']['name']}", f"{p['short']} pkt short for pending orders", "/production")
        for b in conn.execute("""SELECT batch_no, MIN(expiry_date) e, SUM(qty_base) q FROM stock_moves m JOIN items i ON i.id=m.item_id
                                  WHERE i.kind='FG' AND expiry_date IS NOT NULL GROUP BY batch_no
                                 HAVING SUM(qty_base)>0 AND julianday(MIN(expiry_date)) - julianday(?) <= 30""", (today(),)):
            add("warning", "⌛", f"Batch {b['batch_no']} expires {b['e']}", f"{b['q']} pkt still in stock", f"/trace?batch={b['batch_no']}")
    if role in ("owner", "production", "admin"):
        for r in conn.execute("""SELECT id, number, yield_variance_bp FROM production_runs WHERE status='POSTED' AND yield_flagged=1
                                  AND julianday(?) - julianday(date) <= 7 ORDER BY id DESC LIMIT 5""", (today(),)):
            add("warning", "⚠", f"{r['number']} yield {r['yield_variance_bp'] / 100:+.2f}%", "beyond tolerance", f"/production/{r['id']}")
    if role == "salesman":
        month, rows = salesman_stats(conn)
        me = next((r for r in rows if r["id"] == user_id), None)
        if me and me["target"]:
            add("good" if (me["pct"] or 0) >= 100 else "warning", "🎯", f"{me['pct']}% of this month's target",
                f"{fmt_money(me['sales'])} of {fmt_money(me['target'])}", "/sales/mine")
        for o in conn.execute("SELECT id, number, status FROM orders WHERE salesman_id=? AND status IN ('ON_HOLD','REJECTED') ORDER BY id DESC LIMIT 5", (user_id,)):
            add("warning", "⏸" if o["status"] == "ON_HOLD" else "✕", f"{o['number']} {o['status'].replace('_', ' ').lower()}", "check with the factory", "/sales/mine")
    order = {"critical": 0, "warning": 1, "good": 2}
    out.sort(key=lambda a: order[a["level"]])
    return out


# ---------------------------------------------------------------- customer statement
def customer_statement(conn, customer_id, d1, d2):
    """Running-balance ledger for one customer: invoices (Dr), credit notes and payments (Cr)."""
    def bal_before(d):
        inv = conn.execute("SELECT COALESCE(SUM(total_paise),0) FROM invoices WHERE customer_id=? AND date<?", (customer_id, d)).fetchone()[0]
        cn = conn.execute("""SELECT COALESCE(SUM(cn.total_paise),0) FROM credit_notes cn JOIN invoices i ON i.id=cn.invoice_id
                              WHERE i.customer_id=? AND cn.date<?""", (customer_id, d)).fetchone()[0]
        pay = conn.execute("SELECT COALESCE(SUM(amount_paise),0) FROM payments WHERE customer_id=? AND date<?", (customer_id, d)).fetchone()[0]
        return inv - cn - pay
    opening = bal_before(d1)
    rows = []
    for r in conn.execute("SELECT id, date, number, total_paise FROM invoices WHERE customer_id=? AND date BETWEEN ? AND ?", (customer_id, d1, d2)):
        rows.append({"date": r["date"], "kind": "Invoice", "ref": r["number"], "dr": r["total_paise"], "cr": 0, "url": f"/invoices/{r['id']}"})
    for r in conn.execute("""SELECT cn.date, cn.number, cn.total_paise, i.id iid FROM credit_notes cn JOIN invoices i ON i.id=cn.invoice_id
                              WHERE i.customer_id=? AND cn.date BETWEEN ? AND ?""", (customer_id, d1, d2)):
        rows.append({"date": r["date"], "kind": "Credit note", "ref": r["number"], "dr": 0, "cr": r["total_paise"], "url": f"/invoices/{r['iid']}"})
    for r in conn.execute("""SELECT p.date, p.number, p.amount_paise, p.mode, i.number inv FROM payments p LEFT JOIN invoices i ON i.id=p.invoice_id
                              WHERE p.customer_id=? AND p.date BETWEEN ? AND ?""", (customer_id, d1, d2)):
        rows.append({"date": r["date"], "kind": f"Payment ({r['mode']})", "ref": r["number"] + (f" → {r['inv']}" if r["inv"] else ""),
                     "dr": 0, "cr": r["amount_paise"], "url": None})
    order = {"Invoice": 0, "Credit note": 1}
    rows.sort(key=lambda x: (x["date"], order.get(x["kind"], 2), x["ref"]))
    bal = opening
    for x in rows:
        bal += x["dr"] - x["cr"]
        x["balance"] = bal
    return {"opening": opening, "rows": rows, "closing": bal,
            "dr": sum(x["dr"] for x in rows), "cr": sum(x["cr"] for x in rows)}


# ---------------------------------------------------------------- smart reorder
def reorder_suggestions(conn, cover_days=15, window_days=30):
    """For each raw / packing item: average daily use over the last `window_days`, days of stock left,
    and how much to buy so stock covers `cover_days` plus the reorder level."""
    t = _date.fromisoformat(today())
    since = (t - timedelta(days=window_days)).isoformat()
    out = []
    for it in conn.execute("SELECT * FROM items WHERE kind IN ('RAW','PACK') AND active=1 ORDER BY kind DESC, name"):
        q, _ = balance(conn, it["id"])
        used = -conn.execute("SELECT COALESCE(SUM(qty_base),0) FROM stock_moves WHERE item_id=? AND move_type='PROD_ISSUE' AND date>?",
                             (it["id"], since)).fetchone()[0]
        first = conn.execute("SELECT MIN(date) FROM stock_moves WHERE item_id=? AND move_type='PROD_ISSUE' AND date>?", (it["id"], since)).fetchone()[0]
        days = max(7, (t - _date.fromisoformat(first)).days + 1) if first else window_days   # >=1 week, so one run is not read as a daily rate
        per_day = used / days if used else 0
        need = per_day * cover_days + it["reorder_level"] - q
        _, f = factor(it["stock_unit"], it)
        step = f if f > 1 else (50 if it["base_unit"] == "pcs" else 1)      # whole kg / L, 50s of pcs
        suggest = int(math.ceil(need / step) * step) if need > 0 else 0
        last = conn.execute("""SELECT l.rate_paise, p.supplier_id, s.name, p.date FROM purchase_lines l JOIN purchases p ON p.id=l.purchase_id
                                JOIN suppliers s ON s.id=p.supplier_id WHERE l.item_id=? ORDER BY p.date DESC, p.id DESC LIMIT 1""",
                            (it["id"],)).fetchone()
        rate = last["rate_paise"] if last else avg_rate_paise(conn, it["id"])
        out.append({"item": it, "on_hand": q, "per_day": per_day, "days_left": (q / per_day) if per_day else None,
                    "suggest": suggest, "rate": rate, "cost": mul_div(suggest, rate, f),
                    "supplier_id": last["supplier_id"] if last else None, "supplier": last["name"] if last else None,
                    "urgent": bool(per_day) and q / per_day < 7 or q <= it["reorder_level"]})
    return out


# ---------------------------------------------------------------- daily summary (WhatsApp)
def daily_summary(conn, day=None):
    day = day or today()
    company = setting(conn, "company_name", "")
    sales = conn.execute("SELECT COALESCE(SUM(taxable_paise),0), COUNT(*) FROM invoices WHERE status='POSTED' AND date=?", (day,)).fetchone()
    coll = conn.execute("SELECT COALESCE(SUM(amount_paise),0) FROM payments WHERE date=?", (day,)).fetchone()[0]
    orders = conn.execute("SELECT COUNT(*) FROM orders WHERE date=?", (day,)).fetchone()[0]
    pending = conn.execute("SELECT COUNT(*) FROM orders WHERE status IN ('SUBMITTED','ON_HOLD')").fetchone()[0]
    runs = conn.execute("""SELECT r.id, r.number, r.actual_output, r.planned_output, r.yield_variance_bp, i.name FROM production_runs r
                            JOIN items i ON i.id=r.product_id WHERE r.status='POSTED' AND r.date=?""", (day,)).fetchall()
    outstanding = sum(customer_outstanding(conn, c["id"]) for c in conn.execute("SELECT id FROM customers"))
    lines = [f"📊 *{company}* — {day}", "",
             f"🧾 Orders taken: {orders} (waiting approval: {pending})",
             f"💰 Sales invoiced: {fmt_money(sales[0])} ({sales[1]} invoices, before GST)",
             f"⇣ Collected: {fmt_money(coll)}",
             f"⏳ Total outstanding: {fmt_money(outstanding)}", ""]
    if runs:
        for r in runs:
            c = run_costing(conn, r["id"])
            lines.append(f"🏭 {r['number']} {r['name']}: {r['actual_output']}/{r['planned_output']} pkt "
                         f"({r['yield_variance_bp'] / 100:+.1f}%), cost {fmt_money(c['per_packet'])}/pkt")
    else:
        lines.append("🏭 No production today")
    low = low_stock(conn)
    if low:
        lines.append("")
        lines.append("📦 Low stock: " + ", ".join(f"{it['name']} ({fmt_qty(q, it)})" for it, q in low))
    lines += ["", "— sent from krunchd"]
    return "\n".join(lines)


# ---------------------------------------------------------------- UPI
def upi_link(conn, amount_paise, note):
    from urllib.parse import quote
    vpa = setting(conn, "upi_id", "")
    if not vpa:
        return None
    return (f"upi://pay?pa={quote(vpa)}&pn={quote(setting(conn, 'company_name', ''))}"
            f"&am={amount_paise / 100:.2f}&cu=INR&tn={quote(note)}")
