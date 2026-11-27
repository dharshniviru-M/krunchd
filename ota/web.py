"""Flask routes. Thin: parse the form, call a service, show the result.
Role checks are enforced on every route with @roles(...)."""
import io
import os
from datetime import date as _date
from functools import wraps

from flask import (Flask, g, request, session, redirect, url_for, render_template, flash, abort,
                   send_file, jsonify, send_from_directory)
from werkzeug.security import check_password_hash

from . import services as S, reports as RP, exporters as EX
from .db import connect, init_schema
from .money import fmt_money, fmt_bp, parse_rupees, paise_to_rupees
from .units import fmt_qty, to_base, units_for, from_base, UnitError

HOME = {"salesman": "sales_new", "admin": "orders", "production": "runs", "accountant": "reports_index",
        "owner": "dashboard"}

NAV = [  # (endpoint, label, roles)
    ("dashboard", "Dashboard", {"owner", "admin"}),
    ("sales_new", "New order", {"salesman"}),
    ("sales_mine", "My orders", {"salesman"}),
    ("orders", "Orders", {"admin", "owner"}),
    ("invoices", "Invoices", {"admin", "accountant", "owner"}),
    ("payments", "Payments", {"admin"}),
    ("purchases", "Purchases", {"production", "admin"}),
    ("runs", "Production", {"production", "admin", "owner"}),
    ("boms", "BOM", {"production", "admin"}),
    ("stock", "Stock", {"production", "admin", "accountant", "owner"}),
    ("masters", "Masters", {"admin"}),
    ("reports_index", "Reports", {"admin", "accountant", "owner"}),
    ("audit", "Audit log", {"admin", "accountant", "owner"}),
]


def create_app(db_path=None):
    app = Flask(__name__)
    app.config["SECRET_KEY"] = os.environ.get("OTA_SECRET", "dev-only-change-me")
    app.config["DB"] = db_path or os.environ.get("OTA_DB", "ota.db")

    def db():
        if "db" not in g:
            g.db = connect(app.config["DB"])
        return g.db

    @app.teardown_appcontext
    def _close(_):
        c = g.pop("db", None)
        if c:
            c.close()

    @app.before_request
    def load_user():
        g.user = None
        if "uid" in session:
            g.user = db().execute("SELECT * FROM users WHERE id=? AND active=1", (session["uid"],)).fetchone()

    @app.context_processor
    def ctx():
        nav = [(e, l) for e, l, r in NAV if g.get("user") and g.user["role"] in r]
        return dict(nav=nav, money=fmt_money, bp=fmt_bp, qty=fmt_qty, today=S.today(), rupees=paise_to_rupees,
                    company=S.setting(db(), "company_name", "") if g.get("user") else "")

    def roles(*allowed):
        def deco(fn):
            @wraps(fn)
            def wrapper(*a, **kw):
                if not g.user:
                    return redirect(url_for("login", next=request.path))
                if g.user["role"] not in allowed:
                    abort(403)
                return fn(*a, **kw)
            return wrapper
        return deco

    @app.errorhandler(S.BusinessError)
    @app.errorhandler(UnitError)
    def business_error(e):
        if request.is_json or request.path.startswith("/api/"):
            return jsonify(error=str(e)), 400
        flash(str(e), "error")
        return redirect(request.referrer or url_for("home"))

    @app.errorhandler(403)
    def forbidden(_):
        return render_template("message.html", title="Not allowed",
                               msg="Your role does not have access to this page."), 403

    # ------------------------------------------------------------ auth
    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            u = db().execute("SELECT * FROM users WHERE username=? AND active=1",
                             (request.form["username"].strip(),)).fetchone()
            if u and check_password_hash(u["password_hash"], request.form["password"]):
                session.clear()
                session["uid"] = u["id"]
                session.permanent = True
                return redirect(request.args.get("next") or url_for("home"))
            flash("Wrong username or password", "error")
        return render_template("login.html")

    @app.route("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.route("/")
    def home():
        if not g.user:
            return redirect(url_for("login"))
        return redirect(url_for(HOME[g.user["role"]]))

    @app.route("/sw.js")
    def sw():
        r = send_from_directory(app.static_folder, "sw.js")
        r.headers["Service-Worker-Allowed"] = "/"
        r.headers["Cache-Control"] = "no-cache"
        return r

    # ------------------------------------------------------------ salesman
    @app.route("/sales/new")
    @roles("salesman")
    def sales_new():
        c = db()
        customers = c.execute("SELECT id,name,ctype,state_name FROM customers WHERE salesman_id=? ORDER BY name",
                              (g.user["id"],)).fetchall()
        if not customers:
            customers = c.execute("SELECT id,name,ctype,state_name FROM customers ORDER BY name").fetchall()
        products = c.execute("SELECT id,name,code,sale_price_paise,carton_qty FROM items WHERE kind='FG' AND active=1").fetchall()
        prices = {}
        for cu in customers:
            prices[cu["id"]] = {p["id"]: S.price_for(c, cu["id"], p["id"]) for p in products}
        return render_template("sales_new.html", customers=customers, products=products, prices=prices)

    @app.route("/api/orders", methods=["POST"])
    @roles("salesman")
    def api_create_order():
        d = request.get_json(force=True)
        cust = db().execute("SELECT * FROM customers WHERE id=?", (int(d["customer_id"]),)).fetchone()
        if not cust:
            return jsonify(error="Unknown customer"), 400
        oid = S.create_order(db(), g.user["id"], cust["id"],
                             [(l["item_id"], l["qty"]) for l in d.get("lines", [])],
                             client_uuid=d.get("client_uuid"), remarks=d.get("remarks"),
                             date=d.get("date") or None)
        o, _ = S.get_order(db(), oid)
        return jsonify(id=oid, number=o["number"], status=o["status"])

    @app.route("/sales/mine")
    @roles("salesman")
    def sales_mine():
        c = db()
        orders = c.execute(
            """SELECT o.*, cu.name customer, (SELECT SUM(qty*rate_paise) FROM order_lines WHERE order_id=o.id) value,
                      (SELECT SUM(qty) FROM order_lines WHERE order_id=o.id) pkts, i.number inv
                 FROM orders o JOIN customers cu ON cu.id=o.customer_id LEFT JOIN invoices i ON i.order_id=o.id
                WHERE o.salesman_id=? ORDER BY o.id DESC LIMIT 100""", (g.user["id"],)).fetchall()
        by_customer = c.execute(
            """SELECT cu.name, COUNT(DISTINCT i.id) n, SUM(l.qty) pkts, SUM(l.taxable_paise) taxable
                 FROM invoices i JOIN orders o ON o.id=i.order_id JOIN invoice_lines l ON l.invoice_id=i.id
                 JOIN customers cu ON cu.id=i.customer_id
                WHERE o.salesman_id=? AND i.status='POSTED' GROUP BY cu.id ORDER BY taxable DESC""",
            (g.user["id"],)).fetchall()
        return render_template("sales_mine.html", orders=orders, by_customer=by_customer)

    # ------------------------------------------------------------ admin: orders
    @app.route("/orders")
    @roles("admin", "owner")
    def orders():
        st = request.args.get("status", "OPEN")
        sql = """SELECT o.*, cu.name customer, cu.state_name, u.full_name salesman,
                        (SELECT SUM(qty*rate_paise) FROM order_lines WHERE order_id=o.id) value,
                        (SELECT SUM(qty) FROM order_lines WHERE order_id=o.id) pkts
                   FROM orders o JOIN customers cu ON cu.id=o.customer_id JOIN users u ON u.id=o.salesman_id"""
        if st == "OPEN":
            rows = db().execute(sql + " WHERE o.status IN ('SUBMITTED','ON_HOLD','APPROVED','INVOICED') ORDER BY o.id DESC").fetchall()
        else:
            rows = db().execute(sql + " ORDER BY o.id DESC LIMIT 200").fetchall()
        return render_template("orders.html", orders=rows, st=st)

    @app.route("/orders/<int:oid>", methods=["GET", "POST"])
    @roles("admin", "owner")
    def order_detail(oid):
        c = db()
        if request.method == "POST":
            if g.user["role"] != "admin":
                abort(403)
            act = request.form["action"]
            if act == "save":
                _, lines = S.get_order(c, oid)
                for l in lines:
                    S.edit_order_line(c, g.user["id"], l["id"], int(request.form[f"qty_{l['id']}"]),
                                      parse_rupees(request.form[f"rate_{l['id']}"]))
                flash("Order updated")
            elif act == "approve":
                S.approve_order(c, g.user["id"], oid)
                flash("Order approved")
            elif act == "approve_invoice":
                S.approve_order(c, g.user["id"], oid)
                inv = S.raise_invoice(c, g.user["id"], oid, request.form.get("date") or None)
                flash("Approved and invoiced")
                return redirect(url_for("invoice_detail", iid=inv))
            elif act == "invoice":
                inv = S.raise_invoice(c, g.user["id"], oid, request.form.get("date") or None)
                return redirect(url_for("invoice_detail", iid=inv))
            elif act == "hold":
                S.set_order_status(c, g.user["id"], oid, "ON_HOLD", request.form.get("reason") or "Awaiting production")
                flash("Order put on hold until stock is produced")
            elif act == "reject":
                S.set_order_status(c, g.user["id"], oid, "REJECTED", request.form.get("reason"))
                flash("Order rejected")
            return redirect(url_for("order_detail", oid=oid))
        o, lines = S.get_order(c, oid)
        inv = c.execute("SELECT * FROM invoices WHERE order_id=?", (oid,)).fetchone()
        return render_template("order_detail.html", o=o, lines=lines, check=S.stock_check(c, oid),
                               tax=S.tax_preview(c, oid), inv=inv)

    # ------------------------------------------------------------ invoices / payments
    @app.route("/invoices")
    @roles("admin", "accountant", "owner")
    def invoices():
        rows = db().execute(
            """SELECT i.*, c.name customer FROM invoices i JOIN customers c ON c.id=i.customer_id ORDER BY i.id DESC""").fetchall()
        dues = {r["id"]: S.invoice_outstanding(db(), r["id"]) for r in rows}
        return render_template("invoices.html", invoices=rows, dues=dues)

    @app.route("/invoices/<int:iid>", methods=["GET", "POST"])
    @roles("admin", "accountant", "owner")
    def invoice_detail(iid):
        c = db()
        if request.method == "POST":
            if g.user["role"] != "admin":
                abort(403)
            act = request.form["action"]
            if act == "dispatch":
                S.dispatch_invoice(c, g.user["id"], iid, request.form.get("date") or None, request.form.get("vehicle_no"))
                flash("Dispatched - finished goods stock reduced")
            elif act == "cancel":
                S.cancel_invoice(c, g.user["id"], iid, request.form.get("reason"))
                flash("Invoice cancelled with a credit note")
            return redirect(url_for("invoice_detail", iid=iid))
        inv = c.execute("""SELECT i.*, c.name customer, c.gstin, c.phone, c.state_name FROM invoices i
                            JOIN customers c ON c.id=i.customer_id WHERE i.id=?""", (iid,)).fetchone()
        if not inv:
            abort(404)
        lines = c.execute("SELECT l.*, it.name FROM invoice_lines l JOIN items it ON it.id=l.item_id WHERE invoice_id=?", (iid,)).fetchall()
        pays = c.execute("SELECT * FROM payments WHERE invoice_id=?", (iid,)).fetchall()
        cns = c.execute("SELECT * FROM credit_notes WHERE invoice_id=?", (iid,)).fetchall()
        moves = c.execute("SELECT * FROM stock_moves WHERE source_type='INVOICE' AND source_id=?", (iid,)).fetchall()
        share_text = (f"{S.setting(c, 'company_name')}: Invoice {inv['number']} dated {inv['date']} for "
                      f"{fmt_money(inv['total_paise'])}. PDF: {request.url_root.rstrip('/')}{url_for('invoice_pdf', iid=iid)}")
        return render_template("invoice_detail.html", inv=inv, lines=lines, pays=pays, cns=cns, moves=moves,
                               due=S.invoice_outstanding(c, iid), share_text=share_text)

    @app.route("/invoices/<int:iid>.pdf")
    @roles("admin", "accountant", "owner")
    def invoice_pdf(iid):
        inv = db().execute("SELECT number FROM invoices WHERE id=?", (iid,)).fetchone()
        return send_file(io.BytesIO(EX.invoice_pdf(db(), iid)), mimetype="application/pdf",
                         download_name=inv["number"].replace("/", "-") + ".pdf")

    @app.route("/payments", methods=["GET", "POST"])
    @roles("admin")
    def payments():
        c = db()
        if request.method == "POST":
            f = request.form
            S.record_payment(c, g.user["id"], customer_id=int(f["customer_id"]), amount_paise=parse_rupees(f["amount"]),
                             date=f.get("date") or None, invoice_id=int(f["invoice_id"]) if f.get("invoice_id") else None,
                             mode=f.get("mode", "CASH"), reference=f.get("reference"))
            flash("Payment recorded")
            return redirect(url_for("payments"))
        customers = c.execute("SELECT * FROM customers ORDER BY name").fetchall()
        open_inv = [(i, S.invoice_outstanding(c, i["id"])) for i in c.execute(
            "SELECT i.*, cu.name customer FROM invoices i JOIN customers cu ON cu.id=i.customer_id WHERE i.status='POSTED' ORDER BY i.id")]
        open_inv = [(i, d) for i, d in open_inv if d > 0]
        pays = c.execute("""SELECT p.*, cu.name customer, i.number inv FROM payments p JOIN customers cu ON cu.id=p.customer_id
                             LEFT JOIN invoices i ON i.id=p.invoice_id ORDER BY p.id DESC""").fetchall()
        outs = [(cu, S.customer_outstanding(c, cu["id"])) for cu in customers]
        return render_template("payments.html", customers=customers, open_inv=open_inv, pays=pays, outs=outs)

    # ------------------------------------------------------------ purchases
    @app.route("/purchases", methods=["GET", "POST"])
    @roles("production", "admin")
    def purchases():
        c = db()
        if request.method == "POST":
            f = request.form
            lines = []
            for i in range(5):
                if not f.get(f"item_{i}") or not f.get(f"qty_{i}"):
                    continue
                it = S.get_item(c, int(f[f"item_{i}"]))
                lines.append({"item_id": it["id"], "qty_base": to_base(f[f"qty_{i}"], f[f"unit_{i}"], it),
                              "rate_paise": parse_rupees(f[f"rate_{i}"]), "gst_rate_bp": it["gst_rate_bp"],
                              "batch_no": f.get(f"batch_{i}") or None, "expiry_date": f.get(f"expiry_{i}") or None})
            S.record_purchase(c, g.user["id"], int(f["supplier_id"]), f.get("date") or S.today(), f.get("supplier_invoice_no"), lines)
            flash("Purchase recorded - raw material stock increased")
            return redirect(url_for("purchases"))
        items = c.execute("SELECT * FROM items WHERE kind IN ('RAW','PACK') AND active=1 ORDER BY kind DESC, name").fetchall()
        rows = c.execute("""SELECT p.*, s.name supplier FROM purchases p JOIN suppliers s ON s.id=p.supplier_id ORDER BY p.id DESC""").fetchall()
        return render_template("purchases.html", items=items, units={i["id"]: units_for(i) for i in items},
                               suppliers=c.execute("SELECT * FROM suppliers ORDER BY name").fetchall(), purchases=rows)

    # ------------------------------------------------------------ production
    @app.route("/production")
    @roles("production", "admin", "owner")
    def runs():
        c = db()
        rows = c.execute("""SELECT r.*, i.name product FROM production_runs r JOIN items i ON i.id=r.product_id ORDER BY r.id DESC""").fetchall()
        flags = {r["id"]: c.execute("SELECT COUNT(*) FROM production_lines WHERE run_id=? AND flagged=1", (r["id"],)).fetchone()[0]
                 for r in rows}
        products = c.execute("SELECT i.* FROM items i WHERE kind='FG' AND EXISTS (SELECT 1 FROM boms b WHERE b.product_id=i.id AND b.active=1)").fetchall()
        return render_template("runs.html", runs=rows, flags=flags, products=products, plan=S.production_plan(c))

    @app.route("/production/new", methods=["GET", "POST"])
    @roles("production")
    def run_new():
        c = db()
        product_id = int(request.values["product_id"])
        batches = request.values.get("batches", "1")
        from decimal import Decimal
        batch_milli = int(Decimal(batches) * 1000)
        bom, planned_output, plan = S.plan_run(c, product_id, batch_milli)
        if request.method == "POST":
            f = request.form
            issues, damaged = {}, {}
            for p in plan:
                l = p["line"]
                it = S.get_item(c, l["item_id"])
                if l["basis"] == "PER_OUTPUT":
                    damaged[l["item_id"]] = to_base(f.get(f"damaged_{l['item_id']}") or "0", it["stock_unit"], it)
                else:
                    issues[l["item_id"]] = to_base(f[f"actual_{l['item_id']}"], f[f"unit_{l['item_id']}"], it)
            rid = S.post_production_run(
                c, g.user["id"], date=f.get("date") or S.today(), product_id=product_id, batch_milli=batch_milli,
                actual_output=int(f["actual_output"]), issues=issues, damaged=damaged,
                scrap_g=to_base(f.get("scrap_kg") or "0", "kg", {"base_unit": "g", "name": "scrap", "stock_unit": "kg", "carton_qty": None}),
                notes=f.get("notes"))
            flash("Production run posted - raw materials issued, finished goods added")
            return redirect(url_for("run_detail", rid=rid))
        product = S.get_item(c, product_id)
        return render_template("run_new.html", product=product, bom=bom, plan=plan, planned_output=planned_output,
                               batches=batches, units={p["line"]["item_id"]: units_for(S.get_item(c, p["line"]["item_id"])) for p in plan},
                               items={p["line"]["item_id"]: S.get_item(c, p["line"]["item_id"]) for p in plan},
                               defaults={p["line"]["item_id"]: f'{from_base(p["planned"], p["line"]["stock_unit"], p["line"]):f}' for p in plan})

    @app.route("/production/<int:rid>", methods=["GET", "POST"])
    @roles("production", "admin", "owner")
    def run_detail(rid):
        c = db()
        if request.method == "POST":
            if g.user["role"] not in ("production", "admin"):
                abort(403)
            f = request.form
            if f["action"] == "overhead":
                S.add_overhead(c, g.user["id"], date=f.get("date") or S.today(), category=f["category"],
                               amount_paise=parse_rupees(f["amount"]), run_id=rid, notes=f.get("notes"))
                flash("Overhead added to run")
            elif f["action"] == "reverse":
                S.reverse_production_run(c, g.user["id"], rid, f.get("reason"))
                flash("Run reversed")
            return redirect(url_for("run_detail", rid=rid))
        run = c.execute("SELECT r.*, i.name product FROM production_runs r JOIN items i ON i.id=r.product_id WHERE r.id=?", (rid,)).fetchone()
        lines = c.execute("SELECT pl.*, it.name, it.base_unit, it.stock_unit, it.carton_qty FROM production_lines pl JOIN items it ON it.id=pl.item_id WHERE run_id=?", (rid,)).fetchall()
        ohs = c.execute("SELECT * FROM overheads WHERE run_id=?", (rid,)).fetchall()
        moves = c.execute("SELECT m.*, it.name, it.base_unit, it.stock_unit, it.carton_qty FROM stock_moves m JOIN items it ON it.id=m.item_id WHERE source_type='RUN' AND source_id=? ORDER BY m.id", (rid,)).fetchall()
        return render_template("run_detail.html", run=run, lines=lines, ohs=ohs, moves=moves, cost=S.run_costing(c, rid))

    @app.route("/overheads", methods=["POST"])
    @roles("production", "admin")
    def monthly_overhead():
        f = request.form
        S.add_overhead(db(), g.user["id"], date=f.get("date") or S.today(), category=f["category"],
                       amount_paise=parse_rupees(f["amount"]), run_id=None, notes=f.get("notes"))
        flash("Monthly overhead recorded (allocated to the month's runs by output weight)")
        return redirect(url_for("runs"))

    @app.route("/bom", methods=["GET", "POST"])
    @roles("production", "admin")
    def boms():
        c = db()
        if request.method == "POST":
            f = request.form
            pid = int(f["product_id"])
            lines = []
            for i in range(8):
                if f.get(f"item_{i}") and f.get(f"qty_{i}"):
                    it = S.get_item(c, int(f[f"item_{i}"]))
                    lines.append({"item_id": it["id"], "qty_base": to_base(f[f"qty_{i}"], f[f"unit_{i}"], it),
                                  "basis": f.get(f"basis_{i}", "ISSUE")})
            S.save_bom(c, g.user["id"], pid, int(f["batch_output_qty"]), lines, f.get("notes"))
            flash("New BOM version saved")
            return redirect(url_for("boms"))
        products = c.execute("SELECT * FROM items WHERE kind='FG' AND active=1").fetchall()
        data = []
        for p in products:
            try:
                bom, lines = S.active_bom(c, p["id"])
            except S.BusinessError:
                bom, lines = None, []
            data.append((p, bom, lines))
        mats = c.execute("SELECT * FROM items WHERE kind IN ('RAW','PACK') AND active=1 ORDER BY kind DESC, name").fetchall()
        return render_template("bom.html", data=data, products=products, mats=mats, units={m["id"]: units_for(m) for m in mats})

    # ------------------------------------------------------------ stock
    @app.route("/stock", methods=["GET", "POST"])
    @roles("production", "admin", "accountant", "owner")
    def stock():
        c = db()
        if request.method == "POST":
            if g.user["role"] not in ("production", "admin"):
                abort(403)
            f = request.form
            it = S.get_item(c, int(f["item_id"]))
            q = to_base(f["qty"], f["unit"], it)
            if f["direction"] == "out":
                q = -q
            ref = S.adjust_stock(c, g.user["id"], f.get("date") or S.today(), it["id"], q, f.get("reason"))
            flash(f"Adjustment {ref} posted")
            return redirect(url_for("stock"))
        items = c.execute("SELECT * FROM items WHERE active=1 ORDER BY kind DESC, code").fetchall()
        rows = []
        for it in items:
            q, v = S.balance(c, it["id"])
            rows.append({"item": it, "qty": q, "value": v, "avg": S.avg_rate_paise(c, it["id"]),
                         "reserved": S.reserved_qty(c, it["id"]) if it["kind"] == "FG" else 0,
                         "batches": S.fg_batches(c, it["id"]) if it["kind"] == "FG" else [],
                         "low": it["reorder_level"] and q <= it["reorder_level"]})
        return render_template("stock.html", rows=rows, units={i["id"]: units_for(i) for i in items})

    # ------------------------------------------------------------ masters
    @app.route("/masters", methods=["GET", "POST"])
    @roles("admin")
    def masters():
        c = db()
        if request.method == "POST":
            f = request.form
            if f["action"] == "customer":
                c.execute("INSERT INTO customers(name,ctype,gstin,state_code,state_name,address,phone,salesman_id) VALUES (?,?,?,?,?,?,?,?)",
                          (f["name"], f["ctype"], f.get("gstin") or None, f["state_code"], f["state_name"], f.get("address"),
                           f.get("phone"), int(f["salesman_id"]) if f.get("salesman_id") else None))
                S.audit(c, g.user["id"], "CREATE", "customer", None, dict(f))
            elif f["action"] == "item":
                c.execute("""INSERT INTO items(code,name,kind,base_unit,stock_unit,hsn,gst_rate_bp,sale_price_paise,pack_weight_g,
                             carton_qty,shelf_life_days,reorder_level) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                          (f["code"].upper(), f["name"], f["kind"], {"kg": "g", "L": "ml", "pcs": "pcs", "pkt": "pkt"}[f["stock_unit"]],
                           f["stock_unit"], f.get("hsn"), int(float(f.get("gst") or 0) * 100),
                           parse_rupees(f["price"]) if f.get("price") else None, int(f["pack_g"]) if f.get("pack_g") else None,
                           int(f["carton_qty"]) if f.get("carton_qty") else None, int(f["shelf"]) if f.get("shelf") else None, 0))
                S.audit(c, g.user["id"], "CREATE", "item", None, dict(f))
            elif f["action"] == "price":
                it = S.get_item(c, int(f["item_id"]))
                newp = parse_rupees(f["price"])
                c.execute("UPDATE items SET sale_price_paise=? WHERE id=?", (newp, it["id"]))
                S.audit(c, g.user["id"], "EDIT", "item_price", it["id"], {"old": it["sale_price_paise"], "new": newp})
            elif f["action"] == "supplier":
                c.execute("INSERT INTO suppliers(name,gstin,state_code,phone) VALUES (?,?,?,?)",
                          (f["name"], f.get("gstin") or None, f.get("state_code"), f.get("phone")))
            flash("Saved")
            return redirect(url_for("masters"))
        return render_template("masters.html",
                               items=c.execute("SELECT * FROM items ORDER BY kind DESC, code").fetchall(),
                               customers=c.execute("SELECT c.*, u.full_name sm FROM customers c LEFT JOIN users u ON u.id=c.salesman_id ORDER BY name").fetchall(),
                               suppliers=c.execute("SELECT * FROM suppliers ORDER BY name").fetchall(),
                               salesmen=c.execute("SELECT * FROM users WHERE role='salesman'").fetchall())

    # ------------------------------------------------------------ reports
    def _range():
        t = _date.today()
        d1 = request.args.get("from") or t.replace(day=1).isoformat()
        d2 = request.args.get("to") or t.isoformat()
        return d1, d2

    @app.route("/reports")
    @roles("admin", "accountant", "owner")
    def reports_index():
        d1, d2 = _range()
        return render_template("reports_index.html", reports=RP.REPORTS, d1=d1, d2=d2)

    @app.route("/reports/<name>")
    @roles("admin", "accountant", "owner")
    def report(name):
        if name not in RP.REPORTS:
            abort(404)
        d1, d2 = _range()
        c = db()
        kw = {}
        if name == "stock_ledger" and request.args.get("item_id"):
            kw["item_id"] = int(request.args["item_id"])
        rep = RP.REPORTS[name][1](c, d1, d2, **kw)
        sub = f"Period {d1} to {d2}"
        fmt = request.args.get("format")
        fname = f"{name}_{d1}_{d2}"
        if fmt == "csv":
            return send_file(io.BytesIO(EX.to_csv(rep, sub)), mimetype="text/csv", download_name=fname + ".csv")
        if fmt == "xlsx":
            return send_file(io.BytesIO(EX.to_xlsx(rep, sub)), download_name=fname + ".xlsx",
                             mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if fmt == "pdf":
            return send_file(io.BytesIO(EX.to_pdf(rep, sub, S.setting(c, "company_name"))), mimetype="application/pdf",
                             download_name=fname + ".pdf")
        items = c.execute("SELECT id,name FROM items ORDER BY kind DESC, code").fetchall() if name == "stock_ledger" else []
        return render_template("report.html", rep=rep, name=name, d1=d1, d2=d2, items=items,
                               item_id=request.args.get("item_id", ""))

    @app.route("/audit")
    @roles("admin", "accountant", "owner")
    def audit():
        rows = db().execute("""SELECT a.*, u.username FROM audit_log a LEFT JOIN users u ON u.id=a.user_id
                               ORDER BY a.id DESC LIMIT 300""").fetchall()
        return render_template("audit.html", rows=rows)

    # ------------------------------------------------------------ owner
    @app.route("/dashboard")
    @roles("owner", "admin")
    def dashboard():
        c = db()
        t = S.today()
        todays = c.execute("""SELECT COUNT(*) n, COALESCE(SUM(ol.qty*ol.rate_paise),0) v FROM orders o
                               JOIN order_lines ol ON ol.order_id=o.id WHERE o.date=?""", (t,)).fetchone()
        pending = c.execute("SELECT COUNT(*) FROM orders WHERE status IN ('SUBMITTED','ON_HOLD')").fetchone()[0]
        stock_rows = []
        for it in c.execute("SELECT * FROM items WHERE active=1 ORDER BY kind DESC, code"):
            q, v = S.balance(c, it["id"])
            stock_rows.append((it, q, v))
        alerts = c.execute(
            """SELECT r.id, r.number, r.date, i.name product, it.name item, pl.variance_bp FROM production_lines pl
                 JOIN production_runs r ON r.id=pl.run_id JOIN items i ON i.id=r.product_id JOIN items it ON it.id=pl.item_id
                WHERE pl.flagged=1 AND r.status='POSTED'
               UNION ALL
               SELECT r.id, r.number, r.date, i.name, 'Yield (good packets)', r.yield_variance_bp FROM production_runs r
                 JOIN items i ON i.id=r.product_id WHERE r.yield_flagged=1 AND r.status='POSTED'
               ORDER BY 3 DESC LIMIT 20""").fetchall()
        costs = [S.run_costing(c, r["id"]) for r in c.execute(
            "SELECT id FROM production_runs WHERE status='POSTED' ORDER BY id DESC LIMIT 5")]
        outs = [(cu, S.customer_outstanding(c, cu["id"])) for cu in c.execute("SELECT * FROM customers ORDER BY name")]
        outs = [(cu, o) for cu, o in outs if o]
        return render_template("dashboard.html", todays=todays, pending=pending, stock_rows=stock_rows, alerts=alerts,
                               costs=costs, outs=outs, total_out=sum(o for _, o in outs), low=S.low_stock(c),
                               plan=S.production_plan(c))

    return app


def ensure_db(path):
    """Create and seed the database on first start."""
    if not os.path.exists(path):
        from seed import seed
        conn = connect(path)
        seed(conn)
        conn.close()
    else:
        conn = connect(path)
        init_schema(conn)
        conn.close()
