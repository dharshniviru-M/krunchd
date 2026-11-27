"""Flask routes. Thin: parse the form, call a service, show the result.
Role checks are enforced on every route with @roles(...)."""
import io
import os
from datetime import date as _date, timedelta
from functools import wraps

from flask import (Flask, g, request, session, redirect, url_for, render_template, flash, abort,
                   send_file, jsonify, send_from_directory)
from werkzeug.security import check_password_hash

from . import services as S, reports as RP, exporters as EX
from .db import connect, init_schema
from .money import fmt_money, fmt_bp, parse_rupees, paise_to_rupees
from .units import fmt_qty, to_base, units_for, from_base, UnitError
from .i18n import translate
from .help import tips_for

HOME = {"salesman": "sales_new", "admin": "today", "production": "today", "accountant": "reports_index",
        "owner": "dashboard"}

NAV = [  # (group, endpoint, label, icon, roles)
    ("Overview", "today", "Today", "check", {"admin", "production", "owner", "accountant"}),
    ("Overview", "dashboard", "Dashboard", "dashboard", {"owner", "admin"}),
    ("Sell", "sales_new", "New order", "cart", {"salesman"}),
    ("Sell", "sales_mine", "My orders", "list", {"salesman"}),
    ("Sell", "orders", "Orders", "orders", {"admin", "owner"}),
    ("Sell", "customers", "Customers", "users", {"admin", "accountant", "owner", "salesman"}),
    ("Sell", "invoices", "Invoices", "invoice", {"admin", "accountant", "owner"}),
    ("Sell", "payments", "Payments", "rupee", {"admin"}),
    ("Make", "purchases", "Purchases", "truck", {"production", "admin"}),
    ("Make", "runs", "Production", "factory", {"production", "admin", "owner"}),
    ("Make", "boms", "Recipes (BOM)", "recipe", {"production", "admin"}),
    ("Make", "stock", "Stock", "box", {"production", "admin", "accountant", "owner"}),
    ("Make", "trace", "Batch trace", "search", {"production", "admin", "accountant", "owner"}),
    ("Books", "reports_index", "Reports", "chart", {"admin", "accountant", "owner"}),
    ("Books", "audit", "Audit log", "shield", {"admin", "accountant", "owner"}),
    ("Admin", "masters", "Masters", "users", {"admin"}),
    ("Admin", "settings", "Settings", "settings", {"admin"}),
]
SUB_EPS = {"customers": ("customer_detail",), "orders": ("order_detail",), "invoices": ("invoice_detail",), "runs": ("run_detail", "run_new"),
           "reports_index": ("report",)}
APP_NAME = "krunchd"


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
        lang = session.get("lang", "en")
        nav = []
        if g.get("user"):
            pending = 0
            if g.user["role"] in ("admin", "owner"):
                pending = db().execute("SELECT COUNT(*) FROM orders WHERE status IN ('SUBMITTED','ON_HOLD')").fetchone()[0]
            for grp, ep, label, ic, r in NAV:
                if g.user["role"] in r:
                    if not nav or nav[-1][0] != grp:
                        nav.append((grp, []))
                    nav[-1][1].append((ep, label, ic, pending if ep == "orders" else 0))
        return dict(nav=nav, sub_eps=SUB_EPS, money=fmt_money, bp=fmt_bp, qty=fmt_qty, today=S.today(),
                    rupees=paise_to_rupees, lang=lang, t=lambda x: translate(x, lang), app_name=APP_NAME,
                    help_tips=tips_for(request.endpoint, lang) if g.get("user") else None,
                    company=S.setting(db(), "company_name", ""))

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
        last = {}
        for cu in customers:
            o = c.execute("SELECT id, number, date FROM orders WHERE customer_id=? AND status NOT IN ('REJECTED','CANCELLED') ORDER BY id DESC LIMIT 1",
                          (cu["id"],)).fetchone()
            if o:
                last[cu["id"]] = {"number": o["number"], "date": o["date"], "lines": [
                    {"item_id": l["item_id"], "qty": l["qty"], "name": l["name"]} for l in c.execute(
                        "SELECT ol.item_id, ol.qty, i.name FROM order_lines ol JOIN items i ON i.id=ol.item_id WHERE order_id=?", (o["id"],))]}
        return render_template("sales_new.html", customers=customers, products=products, prices=prices, last=last,
                               preselect=request.args.get("customer", type=int))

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
        month, stats = S.salesman_stats(c)
        me = next((r for r in stats if r["id"] == g.user["id"]), None)
        rank = [r["id"] for r in stats].index(g.user["id"]) + 1 if me else None
        return render_template("sales_mine.html", orders=orders, by_customer=by_customer, me=me, rank=rank, nstats=len(stats), month=month)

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
        elif st in ("SUBMITTED", "ON_HOLD", "APPROVED", "INVOICED", "DISPATCHED", "REJECTED", "CANCELLED"):
            rows = db().execute(sql + " WHERE o.status=? ORDER BY o.id DESC LIMIT 200", (st,)).fetchall()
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
                S.approve_order(c, g.user["id"], oid, request.form.get("credit_override") or None)
                flash("Order approved")
            elif act == "approve_invoice":
                S.approve_order(c, g.user["id"], oid, request.form.get("credit_override") or None)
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
                               tax=S.tax_preview(c, oid), inv=inv, credit=S.credit_check(c, oid))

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
        due = S.invoice_outstanding(c, iid)
        upi = S.upi_link(c, due, inv["number"]) if inv["status"] == "POSTED" and due > 0 else None
        if upi:
            share_text += f"\nPay by UPI to {S.setting(c, 'upi_id')} (amount {fmt_money(due)})."
        return render_template("invoice_detail.html", inv=inv, lines=lines, pays=pays, cns=cns, moves=moves,
                               due=due, share_text=share_text, qr=EX.qr_svg(upi) if upi else None)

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
        company = S.setting(c, "company_name", "")
        reminders = {}
        for cu, o in outs:
            if o > 0:
                invs = [(i, d) for i, d in open_inv if i["customer_id"] == cu["id"]]
                lines = "\n".join(f"• {i['number']} dated {i['date']}: {fmt_money(d)}" for i, d in invs)
                reminders[cu["id"]] = (f"Vanakkam {cu['name']} 🙏\nGentle reminder from {company}: {fmt_money(o)} is pending.\n"
                                       f"{lines}\nPlease pay by UPI/NEFT and share the reference. Thank you!")
        return render_template("payments.html", customers=customers, open_inv=open_inv, pays=pays, outs=outs, reminders=reminders)

    # ------------------------------------------------------------ purchases
    @app.route("/purchases", methods=["GET", "POST"])
    @roles("production", "admin")
    def purchases():
        c = db()
        if request.method == "POST":
            f = request.form
            lines = []
            for i in range(6):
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
        sugg = S.reorder_suggestions(c)
        prefill = []
        if request.args.get("fill"):
            want = {int(x) for x in request.args.get("fill").split(",") if x.isdigit()}
            for r in sugg:
                if r["item"]["id"] in want and r["suggest"] > 0 and len(prefill) < 5:
                    prefill.append({"item_id": r["item"]["id"], "unit": r["item"]["stock_unit"],
                                    "qty": f'{from_base(r["suggest"], r["item"]["stock_unit"], r["item"]):f}', "rate": f'{paise_to_rupees(r["rate"])}'})
        return render_template("purchases.html", items=items, units={i["id"]: units_for(i) for i in items}, sugg=sugg, prefill=prefill,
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
            elif f["action"] == "special_price":
                cid, iid = int(f["customer_id"]), int(f["item_id"])
                old = c.execute("SELECT price_paise FROM customer_prices WHERE customer_id=? AND item_id=?", (cid, iid)).fetchone()
                if f.get("price"):
                    new = parse_rupees(f["price"])
                    c.execute("INSERT OR REPLACE INTO customer_prices(customer_id,item_id,price_paise) VALUES (?,?,?)", (cid, iid, new))
                else:
                    new = None
                    c.execute("DELETE FROM customer_prices WHERE customer_id=? AND item_id=?", (cid, iid))
                S.audit(c, g.user["id"], "EDIT", "special_price", cid, {"item_id": iid, "old": old[0] if old else None, "new": new})
            elif f["action"] == "credit":
                cu = c.execute("SELECT * FROM customers WHERE id=?", (int(f["customer_id"]),)).fetchone()
                new = parse_rupees(f["limit"] or "0")
                c.execute("UPDATE customers SET credit_limit_paise=? WHERE id=?", (new, cu["id"]))
                S.audit(c, g.user["id"], "EDIT", "credit_limit", cu["id"], {"old": cu["credit_limit_paise"], "new": new})
            elif f["action"] == "supplier":
                c.execute("INSERT INTO suppliers(name,gstin,state_code,phone) VALUES (?,?,?,?)",
                          (f["name"], f.get("gstin") or None, f.get("state_code"), f.get("phone")))
            flash("Saved")
            return redirect(url_for("masters"))
        return render_template("masters.html",
                               items=c.execute("SELECT * FROM items ORDER BY kind DESC, code").fetchall(),
                               customers=c.execute("SELECT c.*, u.full_name sm FROM customers c LEFT JOIN users u ON u.id=c.salesman_id ORDER BY name").fetchall(),
                               suppliers=c.execute("SELECT * FROM suppliers ORDER BY name").fetchall(),
                               salesmen=c.execute("SELECT * FROM users WHERE role='salesman'").fetchall(),
                               specials=c.execute("""SELECT cp.*, cu.name customer, it.name item, it.sale_price_paise list FROM customer_prices cp
                                                     JOIN customers cu ON cu.id=cp.customer_id JOIN items it ON it.id=cp.item_id ORDER BY cu.name""").fetchall())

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
        return render_template("dashboard.html", summary=S.daily_summary(db()))

    @app.route("/api/dashboard")
    @roles("owner", "admin")
    def api_dashboard():
        from .dashboard import build
        return jsonify(build(db(), request.args.get("range", "30d"), request.args.get("today") or None))


    # ------------------------------------------------------------ preferences / account
    @app.route("/lang/<code>")
    def set_lang(code):
        session["lang"] = "ta" if code == "ta" else "en"
        nxt = request.args.get("next") or "/"
        return redirect(nxt if nxt.startswith("/") else "/")

    @app.route("/account/password", methods=["GET", "POST"])
    @roles("salesman", "admin", "production", "accountant", "owner")
    def password():
        if request.method == "POST":
            f = request.form
            if not check_password_hash(g.user["password_hash"], f["current"]):
                flash("Current password is wrong", "error")
            elif len(f["new"]) < 6 or f["new"] != f["confirm"]:
                flash("New password must be at least 6 characters and match the confirmation", "error")
            else:
                from werkzeug.security import generate_password_hash
                db().execute("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(f["new"]), g.user["id"]))
                S.audit(db(), g.user["id"], "EDIT", "user_password", g.user["id"])
                flash("Password changed")
                return redirect(url_for("home"))
        return render_template("password.html")

    @app.route("/settings", methods=["GET", "POST"])
    @roles("admin")
    def settings():
        c = db()
        keys = ["company_name", "company_gstin", "company_address", "company_state", "company_state_code", "company_phone",
                "company_email", "bank_details", "invoice_footer", "upi_id"]
        if request.method == "POST" and request.form.get("action") == "targets":
            for u in c.execute("SELECT * FROM users WHERE role='salesman'").fetchall():
                if f"target_{u['id']}" in request.form:
                    new = parse_rupees(request.form[f"target_{u['id']}"] or "0")
                    if new != u["monthly_target_paise"]:
                        c.execute("UPDATE users SET monthly_target_paise=? WHERE id=?", (new, u["id"]))
                        S.audit(c, g.user["id"], "EDIT", "sales_target", u["id"], {"old": u["monthly_target_paise"], "new": new})
            flash("Targets saved")
            return redirect(url_for("settings"))
        if request.method == "POST":
            f = request.form
            old = {k: S.setting(c, k, "") for k in keys + ["variance_tolerance_bp"]}
            for k in keys:
                c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)", (k, f.get(k, "").strip()))
            from decimal import Decimal
            tol = int(Decimal(f.get("tolerance") or "3") * 100)
            if not 0 < tol <= 5000:
                raise S.BusinessError("Tolerance must be between 0 and 50 %")
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES ('variance_tolerance_bp',?)", (str(tol),))
            S.audit(c, g.user["id"], "EDIT", "settings", None, {"old": old, "new": {k: f.get(k) for k in keys}, "tolerance_bp": tol})
            flash("Settings saved")
            return redirect(url_for("settings"))
        vals = {k: S.setting(c, k, "") for k in keys}
        vals["tolerance"] = int(S.setting(c, "variance_tolerance_bp", "300")) / 100
        users = c.execute("SELECT id, username, full_name, role, active, monthly_target_paise FROM users ORDER BY role, username").fetchall()
        return render_template("settings.html", v=vals, users=users)

    # ------------------------------------------------------------ global search (Ctrl+K)
    @app.route("/api/search")
    @roles("salesman", "admin", "production", "accountant", "owner")
    def api_search():
        c, q, role = db(), request.args.get("q", "").strip(), g.user["role"]
        like = f"%{q}%"
        res = []
        allowed = {e for _, e, _, _, r in NAV if role in r}
        for grp, ep, label, ic, r in NAV:
            if role in r and (not q or q.lower() in label.lower()):
                res.append({"kind": "page", "title": label, "sub": grp, "url": url_for(ep)})
        if q:
            if "orders" in allowed:
                for o in c.execute("""SELECT o.id, o.number, o.status, cu.name FROM orders o JOIN customers cu ON cu.id=o.customer_id
                                      WHERE o.number LIKE ? OR cu.name LIKE ? ORDER BY o.id DESC LIMIT 6""", (like, like)):
                    res.append({"kind": "order", "title": o["number"], "sub": f"{o['name']} · {o['status'].lower()}", "url": url_for("order_detail", oid=o["id"])})
            if "invoices" in allowed:
                for i in c.execute("""SELECT i.id, i.number, i.total_paise, cu.name FROM invoices i JOIN customers cu ON cu.id=i.customer_id
                                      WHERE i.number LIKE ? OR cu.name LIKE ? ORDER BY i.id DESC LIMIT 6""", (like, like)):
                    res.append({"kind": "invoice", "title": i["number"], "sub": f"{i['name']} · {fmt_money(i['total_paise'])}", "url": url_for("invoice_detail", iid=i["id"])})
            if "runs" in allowed:
                for r in c.execute("""SELECT r.id, r.number, r.batch_no, r.date FROM production_runs r
                                      WHERE r.number LIKE ? OR r.batch_no LIKE ? ORDER BY r.id DESC LIMIT 5""", (like, like)):
                    res.append({"kind": "run", "title": r["number"], "sub": f"batch {r['batch_no']} · {r['date']}", "url": url_for("run_detail", rid=r["id"])})
                    if q.upper() in r["batch_no"].upper():
                        res.append({"kind": "batch", "title": r["batch_no"], "sub": "trace where this batch went", "url": url_for("trace", batch=r["batch_no"])})
            if "stock" in allowed:
                for it in c.execute("SELECT id, name, code FROM items WHERE name LIKE ? OR code LIKE ? LIMIT 5", (like, like)):
                    q_, _ = S.balance(c, it["id"])
                    res.append({"kind": "item", "title": it["name"], "sub": f"on hand {fmt_qty(q_, S.get_item(c, it['id']))}",
                                "url": url_for("report", name="stock_ledger", item_id=it["id"], **{"from": "2000-01-01"}) if "reports_index" in allowed else url_for("stock")})
            cust_sql = "SELECT id, name, state_name, gstin FROM customers WHERE (name LIKE ? OR gstin LIKE ?)"
            args = [like, like]
            if role == "salesman":
                cust_sql += " AND salesman_id=?"; args.append(g.user["id"])
            for cu in c.execute(cust_sql + " LIMIT 5", args):
                url = url_for("sales_new", customer=cu["id"]) if role == "salesman" else (url_for("payments") if role == "admin" else url_for("home"))
                res.append({"kind": "customer", "title": cu["name"], "sub": f"{cu['state_name']} · {cu['gstin'] or 'unregistered'}"
                            + (f" · due {fmt_money(S.customer_outstanding(c, cu['id']))}" if role != "salesman" else ""), "url": url})
        return jsonify(results=res[:20])

    # ------------------------------------------------------------ integrations
    @app.route("/invoices/<int:iid>/einvoice.json")
    @roles("admin", "accountant", "owner")
    def einvoice_json(iid):
        from .integrations import einvoice
        data = einvoice(db(), iid)
        r = jsonify(data)
        r.headers["Content-Disposition"] = f"attachment; filename={data['DocDtls']['No'].replace('/', '-')}-einvoice.json"
        return r

    @app.route("/exports/tally.xml")
    @roles("admin", "accountant", "owner")
    def tally_xml():
        from .integrations import tally_sales_xml
        d1, d2 = _range()
        return send_file(io.BytesIO(tally_sales_xml(db(), d1, d2)), mimetype="application/xml",
                         download_name=f"tally_sales_{d1}_{d2}.xml")


    # ------------------------------------------------------------ notifications, batch trace
    @app.route("/api/alerts")
    @roles("salesman", "admin", "production", "accountant", "owner")
    def api_alerts():
        return jsonify(alerts=S.alerts(db(), g.user["role"], g.user["id"]))

    @app.route("/trace")
    @roles("production", "admin", "accountant", "owner")
    def trace():
        c = db()
        b = request.args.get("batch", "").strip()
        data = None
        if b:
            data = S.batch_trace(c, b)
        return render_template("trace.html", batch=b, data=data, batches=S.all_batches(c))


    # ------------------------------------------------------------ Today (action centre)
    @app.route("/today")
    @roles("admin", "production", "owner", "accountant")
    def today():
        c, role = db(), g.user["role"]
        t = S.today()
        k = {
            "orders_today": c.execute("SELECT COUNT(*) FROM orders WHERE date=?", (t,)).fetchone()[0],
            "to_approve": c.execute("SELECT COUNT(*) FROM orders WHERE status='SUBMITTED'").fetchone()[0],
            "to_invoice": c.execute("SELECT COUNT(*) FROM orders WHERE status='APPROVED'").fetchone()[0],
            "to_dispatch": c.execute("SELECT COUNT(*) FROM invoices WHERE status='POSTED' AND dispatched_on IS NULL").fetchone()[0],
            "collected": c.execute("SELECT COALESCE(SUM(amount_paise),0) FROM payments WHERE date=?", (t,)).fetchone()[0],
            "made": c.execute("SELECT COALESCE(SUM(actual_output),0) FROM production_runs WHERE status='POSTED' AND date=?", (t,)).fetchone()[0],
            "fg": sum(S.balance(c, i["id"])[0] for i in c.execute("SELECT id FROM items WHERE kind='FG'")),
        }
        tasks = S.alerts(c, "admin" if role in ("owner", "accountant") else role, g.user["id"])
        reorder = [r for r in S.reorder_suggestions(c) if r["urgent"] or r["suggest"]] if role in ("production", "admin") else []
        return render_template("today.html", k=k, tasks=tasks, reorder=reorder, summary=S.daily_summary(c))

    # ------------------------------------------------------------ customers
    @app.route("/customers")
    @roles("admin", "accountant", "owner", "salesman")
    def customers():
        c = db()
        sql = "SELECT c.*, u.full_name sm FROM customers c LEFT JOIN users u ON u.id=c.salesman_id"
        rows = c.execute(sql + (" WHERE c.salesman_id=?" if g.user["role"] == "salesman" else "") + " ORDER BY c.name",
                         (g.user["id"],) if g.user["role"] == "salesman" else ()).fetchall()
        data = []
        for cu in rows:
            last = c.execute("SELECT MAX(date) FROM orders WHERE customer_id=?", (cu["id"],)).fetchone()[0]
            sales = c.execute("SELECT COALESCE(SUM(taxable_paise),0) FROM invoices WHERE status='POSTED' AND customer_id=?", (cu["id"],)).fetchone()[0]
            data.append({"c": cu, "due": S.customer_outstanding(c, cu["id"]), "last": last, "sales": sales})
        return render_template("customers.html", data=data)

    def _customer_allowed(cid):
        cu = db().execute("SELECT * FROM customers WHERE id=?", (cid,)).fetchone()
        if not cu or (g.user["role"] == "salesman" and cu["salesman_id"] != g.user["id"]):
            abort(404)
        return cu

    @app.route("/customers/<int:cid>")
    @roles("admin", "accountant", "owner", "salesman")
    def customer_detail(cid):
        c, cu = db(), _customer_allowed(cid)
        d2 = request.args.get("to") or S.today()
        d1 = request.args.get("from") or _date.fromisoformat(d2).replace(day=1).isoformat()   # this month; older shown as opening balance
        st = S.customer_statement(c, cid, d1, d2)
        monthly = c.execute("""SELECT substr(date,1,7) m, SUM(taxable_paise) v, SUM((SELECT SUM(qty) FROM invoice_lines WHERE invoice_id=i.id)) q
                                FROM invoices i WHERE customer_id=? AND status='POSTED' GROUP BY m ORDER BY m DESC LIMIT 6""", (cid,)).fetchall()
        orders = c.execute("""SELECT o.*, (SELECT SUM(qty*rate_paise) FROM order_lines WHERE order_id=o.id) value FROM orders o
                               WHERE customer_id=? ORDER BY id DESC LIMIT 8""", (cid,)).fetchall()
        special = c.execute("""SELECT cp.price_paise, it.name, it.sale_price_paise FROM customer_prices cp JOIN items it ON it.id=cp.item_id
                                WHERE customer_id=?""", (cid,)).fetchall()
        due = S.customer_outstanding(c, cid)
        upi = S.upi_link(c, due, f"{cu['name']} dues") if due > 0 else None
        share = (f"Vanakkam {cu['name']} 🙏\nYour statement from {S.setting(c, 'company_name')} ({d1} to {d2}): balance due {fmt_money(st['closing'])}.\n"
                 f"Statement PDF: {request.url_root.rstrip('/')}{url_for('statement_pdf', cid=cid, **{'from': d1, 'to': d2})}")
        return render_template("customer_detail.html", cu=cu, st=st, d1=d1, d2=d2, monthly=monthly, orders=orders, special=special,
                               due=due, credit=cu["credit_limit_paise"], share=share,
                               qr=EX.qr_svg(upi) if upi else None)

    @app.route("/customers/<int:cid>/statement.pdf")
    @roles("admin", "accountant", "owner", "salesman")
    def statement_pdf(cid):
        c, cu = db(), _customer_allowed(cid)
        d1, d2 = request.args.get("from", "2000-01-01"), request.args.get("to", S.today())
        pdf = EX.statement_pdf(c, cu, S.customer_statement(c, cid, d1, d2), d1, d2)
        return send_file(io.BytesIO(pdf), mimetype="application/pdf", download_name=f"statement-{cu['name'].replace(' ', '_')}-{d2}.pdf")

    @app.route("/invoices/<int:iid>/challan.pdf")
    @roles("admin", "accountant", "owner")
    def challan_pdf(iid):
        inv = db().execute("SELECT number FROM invoices WHERE id=?", (iid,)).fetchone()
        return send_file(io.BytesIO(EX.challan_pdf(db(), iid)), mimetype="application/pdf",
                         download_name="challan-" + inv["number"].replace("/", "-") + ".pdf")

    # ------------------------------------------------------------ backup
    @app.route("/settings/backup")
    @roles("admin", "owner")
    def backup():
        import sqlite3, tempfile
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        dst = sqlite3.connect(tmp.name)
        db().backup(dst)
        dst.close()
        with open(tmp.name, "rb") as fh:
            data = fh.read()
        os.unlink(tmp.name)
        S.audit(db(), g.user["id"], "BACKUP", "database", None, {"bytes": len(data)})
        return send_file(io.BytesIO(data), mimetype="application/octet-stream",
                         download_name=f"krunchd-backup-{S.today()}.db")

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
        conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES ('upi_id','krunchd@examplebank')")
        # one-time rename for databases created before the krunchd rebrand
        r = conn.execute("SELECT value FROM settings WHERE key='company_name'").fetchone()
        if r and r["value"] == "Sri Annapoorna Snacks (demo)":
            for k, v in {"company_name": "Krunchd Snacks Pvt. Ltd.", "company_gstin": "33AAKCK2026R1Z8",
                         "company_address": "Plot 12, SIPCOT Industrial Park, Tiruchirappalli 620015",
                         "company_phone": "+91 90000 12345", "company_email": "hello@krunchd.example",
                         "invoice_footer": "Thank you for crunching with us!"}.items():
                conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)", (k, v))
        conn.close()
