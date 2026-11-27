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
    doc.build(story)
    return buf.getvalue()
