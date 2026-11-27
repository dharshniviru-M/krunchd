"""Data for the interactive owner dashboard (served as JSON to static/dashboard.js).
Everything is read from the same tables/ledger the reports use."""
import json
from datetime import date as _date, timedelta

from . import services as S
from .reports import outstanding
from .units import fmt_qty, factor
from .money import mul_div

PIPELINE = [("SUBMITTED", "New"), ("ON_HOLD", "On hold"), ("APPROVED", "Approved"),
            ("INVOICED", "Invoiced"), ("DISPATCHED", "Dispatched")]


def _range(key, today=None):
    t = _date.fromisoformat(today) if today else _date.today()
    if key == "today":
        d1 = t
    elif key == "7d":
        d1 = t - timedelta(days=6)
    elif key == "month":
        d1 = t.replace(day=1)
    else:  # 30d
        key, d1 = "30d", t - timedelta(days=29)
    days = (t - d1).days + 1
    p2 = d1 - timedelta(days=1)
    p1 = p2 - timedelta(days=days - 1)
    return key, d1.isoformat(), t.isoformat(), p1.isoformat(), p2.isoformat()


def _sum(conn, sql, args):
    return conn.execute(sql, args).fetchone()[0] or 0


def _sales(conn, d1, d2):
    return _sum(conn, "SELECT SUM(taxable_paise) FROM invoices WHERE status='POSTED' AND date BETWEEN ? AND ?", (d1, d2))


def _collections(conn, d1, d2):
    return _sum(conn, "SELECT SUM(amount_paise) FROM payments WHERE date BETWEEN ? AND ?", (d1, d2))


def _activity_text(a, d):
    num = d.get("number") or d.get("ref") or d.get("credit_note") or ""
    ent = a["entity"].replace("_", " ")
    verbs = {"CREATE": "created", "EDIT": "edited", "APPROVE": "approved", "POST": "posted", "DISPATCH": "dispatched",
             "CANCEL": "cancelled", "REVERSE": "reversed", "REJECTED": "rejected", "ON_HOLD": "put on hold",
             "ADJUST": "adjusted stock of"}
    text = f"{verbs.get(a['action'], a['action'].lower())} {ent} {num}".strip()
    if a["entity"] == "payment" and d.get("amount"):
        text = f"recorded payment ₹{d['amount'] / 100:,.2f}"
    if a["entity"] == "overhead" and d.get("amount_paise"):
        text = f"added {d.get('category', '').lower().replace('_', '/')} overhead ₹{d['amount_paise'] / 100:,.2f}"
    links = {"order": f"/orders/{a['entity_id']}", "invoice": f"/invoices/{a['entity_id']}",
             "production_run": f"/production/{a['entity_id']}", "payment": "/payments", "purchase": "/purchases"}
    return text, links.get(a["entity"])


def build(conn, key="30d", today=None):
    key, d1, d2, p1, p2 = _range(key, today)

    # ---------------- daily series
    d = _date.fromisoformat(d1)
    end = _date.fromisoformat(d2)
    sales_by = dict(conn.execute("SELECT date, SUM(taxable_paise) FROM invoices WHERE status='POSTED' AND date BETWEEN ? AND ? GROUP BY date", (d1, d2)).fetchall())
    coll_by = dict(conn.execute("SELECT date, SUM(amount_paise) FROM payments WHERE date BETWEEN ? AND ? GROUP BY date", (d1, d2)).fetchall())
    ord_by = dict(conn.execute("SELECT date, COUNT(*) FROM orders WHERE date BETWEEN ? AND ? GROUP BY date", (d1, d2)).fetchall())
    pk_by = dict(conn.execute("SELECT date, SUM(actual_output) FROM production_runs WHERE status='POSTED' AND date BETWEEN ? AND ? GROUP BY date", (d1, d2)).fetchall())
    daily = []
    while d <= end:
        k = d.isoformat()
        daily.append({"date": k, "sales": sales_by.get(k, 0), "collections": coll_by.get(k, 0),
                      "orders": ord_by.get(k, 0), "packets": pk_by.get(k, 0)})
        d += timedelta(days=1)

    # ---------------- KPIs
    outs = [(c, S.customer_outstanding(conn, c["id"])) for c in conn.execute("SELECT * FROM customers ORDER BY name")]
    runs_all = conn.execute("SELECT id FROM production_runs WHERE status='POSTED' ORDER BY date DESC, id DESC LIMIT 12").fetchall()
    costs = [S.run_costing(conn, r["id"]) for r in runs_all]
    alerts = conn.execute(
        """SELECT (SELECT COUNT(*) FROM production_lines pl JOIN production_runs r ON r.id=pl.run_id
                    WHERE pl.flagged=1 AND r.status='POSTED' AND r.date BETWEEN ? AND ?)
                + (SELECT COUNT(*) FROM production_runs WHERE yield_flagged=1 AND status='POSTED' AND date BETWEEN ? AND ?)""",
        (d1, d2, d1, d2)).fetchone()[0]
    fg = conn.execute("SELECT * FROM items WHERE kind='FG' AND active=1").fetchall()
    kpi = {
        "sales": _sales(conn, d1, d2), "sales_prev": _sales(conn, p1, p2),
        "collections": _collections(conn, d1, d2), "collections_prev": _collections(conn, p1, p2),
        "orders": _sum(conn, "SELECT COUNT(*) FROM orders WHERE date BETWEEN ? AND ?", (d1, d2)),
        "orders_prev": _sum(conn, "SELECT COUNT(*) FROM orders WHERE date BETWEEN ? AND ?", (p1, p2)),
        "pending": _sum(conn, "SELECT COUNT(*) FROM orders WHERE status IN ('SUBMITTED','ON_HOLD')", ()),
        "outstanding": sum(o for _, o in outs),
        "overdue": 0,
        "cpp": costs[0]["per_packet"] if costs else 0,
        "cpp_prev": costs[1]["per_packet"] if len(costs) > 1 else None,
        "cpp_run": costs[0]["run"]["number"] if costs else "",
        "margin_bp": costs[0]["margin_bp"] if costs else 0,
        "alerts": alerts,
        "fg_on_hand": sum(S.balance(conn, i["id"])[0] for i in fg),
        "packets": sum(x["packets"] for x in daily),
    }

    # ---------------- pipeline
    pipeline = []
    for st, label in PIPELINE:
        r = conn.execute(
            """SELECT COUNT(*) n, COALESCE(SUM((SELECT SUM(qty*rate_paise) FROM order_lines WHERE order_id=o.id)),0) v
                 FROM orders o WHERE status=? AND (status NOT IN ('DISPATCHED') OR date BETWEEN ? AND ?)""",
            (st, d1, d2)).fetchone()
        pipeline.append({"status": st, "label": label, "count": r["n"], "value": r["v"]})

    # ---------------- stock health
    stock = []
    for it in conn.execute("SELECT * FROM items WHERE active=1 ORDER BY CASE kind WHEN 'FG' THEN 0 WHEN 'RAW' THEN 1 ELSE 2 END, code"):
        q, v = S.balance(conn, it["id"])
        reorder = it["reorder_level"] or 0
        reserved = S.reserved_qty(conn, it["id"]) if it["kind"] == "FG" else 0
        if it["kind"] == "FG":
            pending = _sum(conn, """SELECT SUM(ol.qty) FROM order_lines ol JOIN orders o ON o.id=ol.order_id
                                    WHERE ol.item_id=? AND o.status IN ('SUBMITTED','ON_HOLD','APPROVED','INVOICED')""", (it["id"],))
            status = "critical" if q < pending else "warning" if q < pending * 1.5 else "good"
            ref, ref_label = pending, f"pending orders {pending} pkt"
        else:
            status = "critical" if q <= reorder else "warning" if q <= reorder * 1.5 else "good"
            ref, ref_label = reorder, f"reorder at {fmt_qty(reorder, it)}"
        _, f = factor(it["stock_unit"], it)
        stock.append({"id": it["id"], "code": it["code"], "name": it["name"], "kind": it["kind"],
                      "qty": q, "qty_label": fmt_qty(q, it), "ref": ref, "ref_label": ref_label,
                      "reserved": reserved, "value": v, "avg_rate": mul_div(v, f, q) if q > 0 else 0,
                      "unit": it["stock_unit"], "status": status})

    # ---------------- runs (cost build-up + variance)
    runs = []
    for c in costs:
        r = c["run"]
        lines = conn.execute(
            """SELECT pl.*, it.name, it.code, it.base_unit, it.stock_unit, it.carton_qty FROM production_lines pl
                 JOIN items it ON it.id=pl.item_id WHERE run_id=? ORDER BY pl.id""", (r["id"],)).fetchall()
        n = r["actual_output"] or 1
        parts = [{"name": l["name"].split(" (")[0], "total": l["value_paise"], "per_pkt": l["value_paise"] / n} for l in lines]
        for label, val in (("Labour", c["labour"]), ("Power / gas", c["power_gas"]),
                           ("Other overheads", c["other"] + c["allocated"])):
            parts.append({"name": label, "total": val, "per_pkt": val / n})
        runs.append({
            "id": r["id"], "number": r["number"], "date": r["date"], "product": r["product"], "batch": r["batch_no"],
            "planned": r["planned_output"], "actual": r["actual_output"], "tolerance_bp": r["tolerance_bp"],
            "yield_bp": r["yield_variance_bp"], "yield_flag": bool(r["yield_flagged"]),
            "total": c["total"], "per_packet": c["per_packet"], "sale_price": c["sale_price"], "margin": c["margin"],
            "margin_bp": c["margin_bp"], "parts": parts[:8] if len(parts) <= 8 else parts[:7] + [{
                "name": "Other", "total": sum(p["total"] for p in parts[7:]), "per_pkt": sum(p["per_pkt"] for p in parts[7:])}],
            "variance": [{"name": "Yield (good packets)", "bp": r["yield_variance_bp"], "flag": bool(r["yield_flagged"]),
                          "planned": f"{r['planned_output']} pkt", "actual": f"{r['actual_output']} pkt"}] +
                        [{"name": l["name"].split(" (")[0], "bp": l["variance_bp"], "flag": bool(l["flagged"]),
                          "planned": fmt_qty(l["planned_qty_base"], l), "actual": fmt_qty(l["actual_qty_base"], l)}
                         for l in lines],
        })

    # ---------------- receivables ageing
    rep = outstanding(conn, d2, d2)
    ageing = [{"customer": row[0], "total": int(row[4] * 100), "buckets": [int(x * 100) for x in row[5:9]]}
              for row in rep.rows if row[4]]
    kpi["overdue"] = sum(sum(a["buckets"][1:]) for a in ageing)

    # ---------------- activity
    activity = []
    for a in conn.execute("""SELECT a.*, u.full_name FROM audit_log a LEFT JOIN users u ON u.id=a.user_id
                              ORDER BY a.id DESC LIMIT 12"""):
        try:
            det = json.loads(a["details"] or "{}")
        except ValueError:
            det = {}
        if not (det.get("number") or det.get("ref")) and a["entity_id"]:
            tbl = {"order": "orders", "invoice": "invoices", "production_run": "production_runs", "purchase": "purchases"}.get(a["entity"])
            if tbl:
                r = conn.execute(f"SELECT number FROM {tbl} WHERE id=?", (a["entity_id"],)).fetchone()
                if r:
                    det["number"] = r["number"]
            if a["entity"] == "order_line":
                r = conn.execute("SELECT o.number FROM order_lines l JOIN orders o ON o.id=l.order_id WHERE l.id=?", (a["entity_id"],)).fetchone()
                if r:
                    det["number"] = r["number"]
        text, link = _activity_text(a, det)
        activity.append({"ts": a["ts"], "who": a["full_name"] or "system", "text": text, "link": link,
                         "action": a["action"], "entity": a["entity"]})

    plan = [{"item": p["item"]["name"], "pending": p["pending"], "on_hand": p["on_hand"], "short": p["short"],
             "batches": p["batches"]} for p in S.production_plan(conn)]

    month, board = S.salesman_stats(conn, d2[:7])
    return {"leaderboard": {"month": month, "rows": board},
            "range": {"key": key, "from": d1, "to": d2, "prev_from": p1, "prev_to": p2},
            "kpi": kpi, "daily": daily, "pipeline": pipeline, "stock": stock, "runs": runs,
            "ageing": ageing, "activity": activity, "plan": plan,
            "company": S.setting(conn, "company_name", "")}
