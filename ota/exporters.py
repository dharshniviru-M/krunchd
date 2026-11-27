"""Render a Report (or an invoice) to CSV, Excel and PDF."""
import csv
import re
import io
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Font
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer

from .money import fmt_money


def _cell(v):
    if isinstance(v, Decimal):
        return f"{v:f}"
    return "" if v is None else str(v)


def to_csv(rep, subtitle=""):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([rep.title, subtitle])
    w.writerow(rep.columns)
    for r in rep.rows:
        w.writerow([_cell(v) for v in r])
    for n in rep.notes:
        w.writerow([n])
    return buf.getvalue().encode("utf-8-sig")


def to_xlsx(rep, subtitle=""):
    wb = Workbook()
    ws = wb.active
    ws.title = re.sub(r"[\\/*?:\[\]]", "-", rep.title)[:30]
    ws.append([rep.title, subtitle])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append(rep.columns)
    for c in ws[2]:
        c.font = Font(bold=True)
    for r in rep.rows:
        ws.append([float(v) if isinstance(v, Decimal) else v for v in r])
        # Excel numbers: money shown with 2 decimals
        for idx in rep.money_cols:
            cell = ws.cell(row=ws.max_row, column=idx + 1)
            if isinstance(cell.value, float):
                cell.number_format = "#,##0.00"
    for n in rep.notes:
        ws.append([n])
    for col in ws.columns:
        width = max(len(str(c.value or "")) for c in col[1:]) if len(col) > 1 else 10
        ws.column_dimensions[col[0].column_letter].width = min(max(width + 2, 8), 40)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_pdf(rep, subtitle="", company=""):
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=10 * mm, bottomMargin=10 * mm, title=rep.title)
    ss = getSampleStyleSheet()
    small = ss["BodyText"].clone("small", fontSize=7, leading=8.5)
    head = [Paragraph(f"<b>{c}</b>", small) for c in rep.columns]
    data = [head] + [[Paragraph(_cell(v), small) for v in r] for r in rep.rows]
    t = Table(data, repeatRows=1)
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef5")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story = [Paragraph(f"<b>{company}</b>", ss["BodyText"]), Paragraph(rep.title, ss["Heading2"]),
             Paragraph(subtitle, ss["BodyText"]), Spacer(1, 4 * mm), t]
    for n in rep.notes:
        story += [Spacer(1, 2 * mm), Paragraph(n, small)]
    doc.build(story)
    return buf.getvalue()


def _amount_in_words(paise):
    ones = "Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen Fourteen Fifteen Sixteen Seventeen Eighteen Nineteen".split()
    tens = "_ _ Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()

    def two(n):
        return ones[n] if n < 20 else tens[n // 10] + ("" if n % 10 == 0 else " " + ones[n % 10])

    def three(n):
        h, r = divmod(n, 100)
        return ((ones[h] + " Hundred" + (" " if r else "")) if h else "") + (two(r) if r or not h else "")

    def words(n):
        if n == 0:
            return "Zero"
        parts = []
        for div, name in ((10 ** 7, "Crore"), (10 ** 5, "Lakh"), (1000, "Thousand")):
            q, n = divmod(n, div)
            if q:
                parts.append(f"{words(q) if q >= 100 else two(q)} {name}")
        if n:
            parts.append(three(n))
        return " ".join(parts)

    r, p = divmod(paise, 100)
    return "Rupees " + words(r) + (f" and {two(p)} Paise" if p else "") + " Only"


def invoice_pdf(conn, invoice_id, title="TAX INVOICE"):
    from .services import setting
    inv = conn.execute(
        """SELECT i.*, c.name, c.gstin, c.address, c.state_name, c.phone FROM invoices i JOIN customers c ON c.id=i.customer_id
            WHERE i.id=?""", (invoice_id,)).fetchone()
    lines = conn.execute("SELECT l.*, it.name FROM invoice_lines l JOIN items it ON it.id=l.item_id WHERE invoice_id=?",
                         (invoice_id,)).fetchall()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm,
                            bottomMargin=12 * mm, title=inv["number"])
    ss = getSampleStyleSheet()
    b = ss["BodyText"]
    m = lambda p: fmt_money(p, "Rs. ")
    story = [
        Paragraph(f"<b>{title}</b>" + (" &nbsp; <font color='red'>CANCELLED</font>" if inv["status"] == "CANCELLED" else ""), ss["Title"]),
        Paragraph(f"<font size=16 color='#e0441d'><b>{setting(conn, 'company_name')}</b></font><br/>{setting(conn, 'company_address')}<br/>"
                  f"{setting(conn, 'company_phone', '') or ''} {setting(conn, 'company_email', '') or ''}<br/>"
                  f"GSTIN: {setting(conn, 'company_gstin')} &nbsp; State: {setting(conn, 'company_state')} "
                  f"({setting(conn, 'company_state_code')})", b),
        Spacer(1, 4 * mm),
    ]
    meta = Table([
        [Paragraph(f"<b>Bill to</b><br/>{inv['name']}<br/>{inv['address'] or ''}<br/>GSTIN: {inv['gstin'] or 'Unregistered'}"
                   f"<br/>State: {inv['state_name']} ({inv['place_of_supply']})", b),
         Paragraph(f"<b>Invoice No:</b> {inv['number']}<br/><b>Date:</b> {inv['date']}<br/>"
                   f"<b>Place of supply:</b> {inv['state_name']} ({inv['place_of_supply']})<br/>"
                   f"<b>Supply:</b> {'Intra-state (CGST+SGST)' if inv['intra_state'] else 'Inter-state (IGST)'}<br/>"
                   f"<b>Reverse charge:</b> No", b)]], colWidths=[90 * mm, 90 * mm])
    meta.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, colors.black), ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.black),
                              ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [meta, Spacer(1, 4 * mm)]
    hdr = ["#", "Item", "HSN", "Qty", "Rate", "Taxable", "GST %"] + (["CGST", "SGST"] if inv["intra_state"] else ["IGST"])
    rows = [hdr]
    for n, l in enumerate(lines, 1):
        row = [n, l["name"], l["hsn"], f"{l['qty']} pkt", m(l["rate_paise"]), m(l["taxable_paise"]), f"{l['gst_rate_bp'] / 100:g}"]
        row += [m(l["cgst_paise"]), m(l["sgst_paise"])] if inv["intra_state"] else [m(l["igst_paise"])]
        rows.append(row)
    tot = ["", "Total", "", f"{sum(l['qty'] for l in lines)} pkt", "", m(inv["taxable_paise"]), ""]
    tot += [m(inv["cgst_paise"]), m(inv["sgst_paise"])] if inv["intra_state"] else [m(inv["igst_paise"])]
    rows.append(tot)
    t = Table(rows, repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef5")),
                           ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"), ("ALIGN", (3, 1), (-1, -1), "RIGHT"),
                           ("FONTSIZE", (0, 0), (-1, -1), 8.5)]))
    story += [t, Spacer(1, 3 * mm),
              Paragraph(f"<b>Invoice total: {m(inv['total_paise'])}</b>", ss["Heading3"]),
              Paragraph(_amount_in_words(inv["total_paise"]), b), Spacer(1, 4 * mm),
              Paragraph(setting(conn, "bank_details", "") or "", b),
              Paragraph(f"<i>{setting(conn, 'invoice_footer', '') or ''}</i>", b), Spacer(1, 8 * mm),
              Paragraph("Certified that the particulars given above are true and correct. &nbsp;&nbsp; For "
                        f"{setting(conn, 'company_name')} &mdash; Authorised signatory", b)]
    from .services import upi_link, invoice_outstanding
    due = invoice_outstanding(conn, invoice_id)
    link = upi_link(conn, due, inv["number"]) if inv["status"] == "POSTED" and due > 0 else None
    if link:
        story += [Spacer(1, 4 * mm), Table([[qr_drawing(link, 28), Paragraph(f"<b>Scan to pay {m(due)} by UPI</b><br/>"
                  f"{setting(conn, 'upi_id')}<br/>Any UPI app: GPay, PhonePe, Paytm, BHIM", b)]], colWidths=[34 * mm, 120 * mm],
                  style=[("VALIGN", (0, 0), (-1, -1), "MIDDLE")])]
    doc.build(story)
    return buf.getvalue()


# ---------------------------------------------------------------- QR, statement, challan
def qr_drawing(text, size_mm=32):
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    w = QrCodeWidget(text)
    x1, y1, x2, y2 = w.getBounds()
    s = size_mm * mm
    d = Drawing(s, s, transform=[s / (x2 - x1), 0, 0, s / (y2 - y1), 0, 0])
    d.add(w)
    return d


def qr_svg(text, px=180):
    from reportlab.graphics import renderSVG
    d = qr_drawing(text, size_mm=px / mm * 0.75)
    return renderSVG.drawToString(d)


def _header(conn, title, ss):
    from .services import setting
    return [Paragraph(f"<font size=16 color='#e0441d'><b>{setting(conn, 'company_name')}</b></font>", ss["BodyText"]),
            Paragraph(f"{setting(conn, 'company_address', '')}<br/>GSTIN {setting(conn, 'company_gstin', '')} · "
                      f"{setting(conn, 'company_phone', '') or ''}", ss["BodyText"]),
            Spacer(1, 3 * mm), Paragraph(title, ss["Heading2"])]


def statement_pdf(conn, customer, st, d1, d2):
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f"Statement {customer['name']}")
    ss = getSampleStyleSheet()
    m = lambda p: fmt_money(p, "Rs. ")
    story = _header(conn, "Statement of account", ss)
    story.append(Paragraph(f"<b>{customer['name']}</b> · GSTIN {customer['gstin'] or 'Unregistered'} · {customer['state_name']}<br/>"
                           f"Period {d1} to {d2}", ss["BodyText"]))
    story.append(Spacer(1, 4 * mm))
    rows = [["Date", "Particulars", "Reference", "Debit", "Credit", "Balance"],
            [d1, "Opening balance", "", "", "", m(st["opening"])]]
    for r in st["rows"]:
        rows.append([r["date"], r["kind"], r["ref"], m(r["dr"]) if r["dr"] else "", m(r["cr"]) if r["cr"] else "", m(r["balance"])])
    rows.append(["", "Total / closing", "", m(st["dr"]), m(st["cr"]), m(st["closing"])])
    t = Table(rows, repeatRows=1, colWidths=[22 * mm, 34 * mm, 48 * mm, 26 * mm, 26 * mm, 28 * mm])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#fff1ea")),
                           ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("ALIGN", (3, 1), (-1, -1), "RIGHT"),
                           ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold")]))
    story += [t, Spacer(1, 5 * mm)]
    from .services import upi_link
    link = upi_link(conn, st["closing"], f"{customer['name']} dues") if st["closing"] > 0 else None
    note = f"<b>Balance due: {m(st['closing'])}</b>" if st["closing"] > 0 else "<b>No balance due. Thank you!</b>"
    story.append(Paragraph(note, ss["Heading3"]))
    if link:
        story += [Paragraph("Scan to pay by UPI:", ss["BodyText"]), qr_drawing(link, 30)]
    doc.build(story)
    return buf.getvalue()


def challan_pdf(conn, invoice_id):
    from .services import setting
    inv = conn.execute("""SELECT i.*, c.name, c.address, c.phone, c.state_name FROM invoices i JOIN customers c ON c.id=i.customer_id
                           WHERE i.id=?""", (invoice_id,)).fetchone()
    lines = conn.execute("""SELECT l.qty, it.name, it.carton_qty, it.hsn FROM invoice_lines l JOIN items it ON it.id=l.item_id
                             WHERE invoice_id=?""", (invoice_id,)).fetchall()
    batches = conn.execute("""SELECT m.batch_no, m.expiry_date, -SUM(m.qty_base) q, it.name FROM stock_moves m JOIN items it ON it.id=m.item_id
                               WHERE m.source_type='INVOICE' AND m.source_id=? GROUP BY m.item_id, m.batch_no""", (invoice_id,)).fetchall()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f"Delivery challan {inv['number']}")
    ss = getSampleStyleSheet()
    story = _header(conn, "Delivery challan / packing slip", ss)
    story.append(Paragraph(f"Against invoice <b>{inv['number']}</b> dated {inv['date']}<br/>Deliver to: <b>{inv['name']}</b>, "
                           f"{inv['address'] or ''}, {inv['state_name']} · {inv['phone'] or ''}<br/>"
                           f"Vehicle: {inv['vehicle_no'] or '________'} · Dispatch date: {inv['dispatched_on'] or '________'}", ss["BodyText"]))
    story.append(Spacer(1, 4 * mm))
    rows = [["Item", "HSN", "Packets", "Full cartons", "Loose packets"]]
    for l in lines:
        c, r = divmod(l["qty"], l["carton_qty"]) if l["carton_qty"] else (0, l["qty"])
        rows.append([l["name"], l["hsn"], str(l["qty"]), str(c), str(r)])
    t = Table(rows, colWidths=[60 * mm, 22 * mm, 25 * mm, 30 * mm, 30 * mm])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#fff1ea")),
                           ("FONTSIZE", (0, 0), (-1, -1), 10), ("ALIGN", (2, 1), (-1, -1), "CENTER")]))
    story += [t, Spacer(1, 4 * mm)]
    if batches:
        brow = [["Batch", "Item", "Expiry", "Packets"]] + [[b["batch_no"], b["name"], b["expiry_date"] or "", str(b["q"])] for b in batches]
        bt = Table(brow, colWidths=[55 * mm, 50 * mm, 30 * mm, 25 * mm])
        bt.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey), ("FONTSIZE", (0, 0), (-1, -1), 9)]))
        story += [Paragraph("Batches packed (first-expiry-first-out)", ss["Heading4"]), bt]
    else:
        story.append(Paragraph("<i>Batches are assigned when dispatch is recorded.</i>", ss["BodyText"]))
    story += [Spacer(1, 16 * mm), Table([["Packed by", "Driver", "Received by (sign & seal)"]], colWidths=[60 * mm, 55 * mm, 60 * mm],
                                        style=[("LINEABOVE", (0, 0), (-1, 0), 0.6, colors.black), ("FONTSIZE", (0, 0), (-1, -1), 9)])]
    doc.build(story)
    return buf.getvalue()
