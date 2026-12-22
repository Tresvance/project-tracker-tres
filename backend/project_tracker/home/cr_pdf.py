"""Change request documents as PDF files, so they can be attached when sharing (WhatsApp, email):
the change request report and the monthly change request statement.

Same content as the printable pages (documents.change_request_report / change_request_statement); the
layout follows templates/admin/home/reports/change_request.html and cr_statement.html: letterhead on the
first page, the footer and a page number on every page. Built with ReportLab and its standard fonts.
"""
import io
import unicodedata
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (BaseDocTemplate, Flowable, Frame, Image, KeepTogether, PageTemplate,
                                Paragraph, Spacer, Table, TableStyle)

from .branding import COMPANY
from .documents import change_request_pdf_name, change_request_report
from .templatetags.quote_tags import inr, num

LOGO = Path(__file__).resolve().parent / "static" / "home" / "brand" / "tresvance-logo.png"
BRAND = colors.HexColor("#06A3DA")
INK = colors.HexColor("#111111")
MUTED = colors.HexColor("#4b4b4b")
FILL = colors.HexColor("#ececec")
FILL_SOFT = colors.HexColor("#f6f6f6")
FREE_GREEN = colors.HexColor("#1d7a3a")
FOOT_GREY = colors.HexColor("#6b6b6b")

PAGE_W, PAGE_H = A4
MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 15 * mm, 13 * mm, 11 * mm
FOOTER_H = 20 * mm
CONTENT_W = PAGE_W - 2 * MARGIN_X


def plain(value):
    """Text limited to what the standard PDF fonts can show (anything else becomes "?")."""
    s = unicodedata.normalize("NFKC", str(value if value is not None else ""))
    s = s.replace("₹", "Rs.").replace("\u2212", "-")
    return s.encode("cp1252", "replace").decode("cp1252")


def t(value):
    """Text for a Paragraph: plain() and escaped (Paragraph reads a little markup)."""
    return escape(plain(value))


def _style(name, **kw):
    base = dict(fontName="Helvetica", fontSize=10.5, leading=15.2, textColor=INK, alignment=TA_LEFT)
    base.update(kw)
    return ParagraphStyle(name, **base)


S = {
    "addr": _style("addr", fontName="Courier", fontSize=9, leading=13.5, textColor=colors.HexColor("#1a1a1a")),
    "title": _style("title", fontName="Helvetica-Bold", fontSize=20, leading=24, spaceBefore=8 * mm, spaceAfter=1.5 * mm),
    "subtitle": _style("subtitle", fontName="Helvetica-Bold", fontSize=12, leading=15, textColor=colors.HexColor("#333333"),
                       spaceAfter=1 * mm),
    "meta": _style("meta", leading=14.4, spaceBefore=0.6 * mm, spaceAfter=0.6 * mm),
    "sec": _style("sec", fontName="Helvetica-Bold", fontSize=13, leading=16, spaceBefore=7 * mm, spaceAfter=2.5 * mm),
    "p": _style("p", alignment=TA_JUSTIFY, spaceAfter=2.5 * mm),
    "strong": _style("strong", fontName="Helvetica-Bold", spaceBefore=2.5 * mm, spaceAfter=2.5 * mm),
    "no": _style("no"),
    "item": _style("item", fontName="Helvetica-Bold", alignment=TA_JUSTIFY),
    "impl": _style("impl", textColor=MUTED, alignment=TA_JUSTIFY, spaceBefore=1 * mm),
    "cell": _style("cell", fontSize=10, leading=14),
    "cell_b": _style("cell_b", fontName="Helvetica-Bold", fontSize=10, leading=14),
    "cell_d": _style("cell_d", fontSize=10, leading=14, textColor=colors.HexColor("#2b2b2b"), alignment=TA_JUSTIFY,
                     spaceBefore=1 * mm),
    "cell_r": _style("cell_r", fontSize=10, leading=14, alignment=TA_RIGHT),
    "cell_rb": _style("cell_rb", fontName="Helvetica-Bold", fontSize=10, leading=14, alignment=TA_RIGHT),
    "cell_c": _style("cell_c", fontSize=10, leading=14, alignment=TA_CENTER),
    "cell_cb": _style("cell_cb", fontName="Helvetica-Bold", fontSize=10, leading=14, alignment=TA_CENTER),
    "close_b": _style("close_b", fontName="Helvetica-Bold", spaceAfter=1.2 * mm),
    "close": _style("close", spaceAfter=1.2 * mm),
}


class BrandRule(Flowable):
    """The letterhead's black rule with the short blue bar under it."""

    def wrap(self, avail_w, avail_h):
        self.width = avail_w
        return avail_w, 4.2

    def draw(self):
        c = self.canv
        c.setStrokeColor(colors.black)
        c.setLineWidth(1.2)
        c.line(0, 3.6, self.width, 3.6)
        c.setFillColor(BRAND)
        c.rect(0, 0.2, 34 * mm, 2.2, stroke=0, fill=1)


def _logo(width):
    w, h = ImageReader(str(LOGO)).getSize()
    return Image(str(LOGO), width=width, height=width * h / w)


def _letterhead():
    addr = [Paragraph(f"<font name='Courier-Bold'>{t(COMPANY['name'])}</font>", S["addr"])]
    addr += [Paragraph(t(line), S["addr"]) for line in COMPANY["address_lines"]]
    addr.append(Paragraph(f"<font name='Courier-Bold'>{t(COMPANY['email'])}</font>", S["addr"]))
    table = Table([[addr, _logo(62 * mm)]], colWidths=[CONTENT_W - 62 * mm, 62 * mm])
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (1, 0), (1, 0), "RIGHT"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 4 * mm),
    ]))
    return [table, BrandRule()]


def _grid(rows, col_widths, total_rows=(), subtle_rows=(), header=True):
    """A bordered table like table.grid in the report (header and total rows shaded)."""
    table = Table(rows, colWidths=col_widths, repeatRows=1 if header else 0)
    style = [
        ("GRID", (0, 0), (-1, -1), 0.75, colors.black),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 2.6 * mm), ("RIGHTPADDING", (0, 0), (-1, -1), 2.6 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 2 * mm), ("BOTTOMPADDING", (0, 0), (-1, -1), 2 * mm),
    ]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), FILL))
    for r in total_rows:
        style.append(("BACKGROUND", (0, r), (-1, r), FILL))
    for r in subtle_rows:
        style.append(("BACKGROUND", (0, r), (-1, r), FILL_SOFT))
    table.setStyle(TableStyle(style))
    return table


def _total_row(label, value, cols):
    """A total row whose label spans every column but the last."""
    return [Paragraph(t(label), S["cell_b"])] + [""] * (cols - 2) + [Paragraph(t(value), S["cell_rb"])]


def _span_totals(table, rows, cols):
    table.setStyle(TableStyle([("SPAN", (0, r), (cols - 2, r)) for r in rows]))
    return table


def _section_changes(ctx, number):
    out = []
    for i, item in enumerate(ctx["items"], 1):
        body = []
        if item["text"]:
            body.append(Paragraph(t(item["text"]), S["item"]))
        if item["detail"]:
            body.append(Paragraph(f"<font name='Helvetica-Bold' color='#111111'>Implementation:</font> {t(item['detail'])}",
                                  S["impl"]))
        row = Table([[Paragraph(f"{number}.{i}", S["no"]), body]], colWidths=[9 * mm, CONTENT_W - 9 * mm])
        row.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                                 ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                                 ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.4 * mm)]))
        out.append(row)
    return out or [Paragraph("No change points recorded.", S["p"])]


def _section_commercials(ctx):
    cr, quote, c = ctx["cr"], ctx["quote"], ctx["c"]
    widths = [11 * mm, CONTENT_W - 11 * mm - 32 * mm, 32 * mm]
    head = [Paragraph("Sl.", S["cell_cb"]), Paragraph("Description", S["cell_b"])]
    if cr.is_free:
        count = len(ctx["items"])
        desc = f"{count} change point{'' if count == 1 else 's'} as listed above"
        if cr.billing_note:
            desc += f" — {cr.billing_note}"
        rows = [head + [Paragraph("Amount (Rs)", S["cell_rb"])],
                [Paragraph("1", S["cell_c"]),
                 [Paragraph("Implementation of the requested changes", S["cell_b"]), Paragraph(t(desc + "."), S["cell_d"])],
                 Paragraph("Free", S["cell_r"])],
                _total_row("TOTAL CHANGE REQUEST COST", "Rs. 0", 3)]
        table = _span_totals(_grid(rows, widths, total_rows=[2]), [2], 3)
        return [table, Paragraph("This change request is provided free of charge. No invoice will be raised for this work.",
                                 S["strong"])]
    if quote:
        rows = [head + [Paragraph("Price (Rs)", S["cell_rb"])]]
        for i, line in enumerate(ctx["price_lines"], 1):
            cell = [Paragraph(t(line["name"]), S["cell_b"])]
            cell += [Paragraph(t(d).replace("\n", "<br/>"), S["cell_d"]) for d in line["desc"]]
            rows.append([Paragraph(str(i), S["cell_c"]), cell, Paragraph(inr(line["price"]), S["cell_r"])])
        subtle = []
        if c["discount"]:
            subtle.append(len(rows))
            rows.append(["", Paragraph("Less: Discount", S["cell"]), Paragraph(f"- {inr(c['discount'])}", S["cell_r"])])
        if c["gst_amount"]:
            subtle.append(len(rows))
            rows.append(["", Paragraph(f"GST @ {num(c['gst_pct'])}%", S["cell"]), Paragraph(inr(c["gst_amount"]), S["cell_r"])])
        total = len(rows)
        rows.append(_total_row("TOTAL CHANGE REQUEST COST", f"Rs. {inr(c['grand_total'])}", 3))
        table = _span_totals(_grid(rows, widths, total_rows=[total], subtle_rows=subtle), [total], 3)
        return [Paragraph(f"As per quotation <b>{t(quote.ref)}</b> dated {quote.quote_date:%d/%m/%Y}:", S["p"]), table,
                Paragraph(f"Total Amount: Rs. {inr(c['grand_total'])} ({t(c['amount_in_words'])})", S["strong"])]
    text = "The cost of this change request will be shared in a separate quotation."
    if cr.estimated_hours:
        text += f" Estimated effort: <b>{num(cr.estimated_hours)} hours</b>."
    return [Paragraph(text, S["p"])]


def _section_payment_terms(ctx):
    c = ctx["c"]
    widths = [17 * mm, CONTENT_W - 17 * mm - 18 * mm - 32 * mm, 18 * mm, 32 * mm]
    rows = [[Paragraph("Stage", S["cell_cb"]), Paragraph("Milestone", S["cell_b"]), Paragraph("Share", S["cell_cb"]),
             Paragraph("Amount (Rs)", S["cell_rb"])]]
    for i, stage in enumerate(c["schedule"], 1):
        name = f"<b>{t(stage['name'])}</b>" + (f" — {t(stage['description'])}" if stage.get("description") else "")
        rows.append([Paragraph(str(i), S["cell_c"]), Paragraph(name, S["cell"]),
                     Paragraph(f"{num(stage['share'])}%", S["cell_c"]), Paragraph(inr(stage["amount"]), S["cell_r"])])
    total = len(rows)
    rows.append([Paragraph("Total", S["cell_b"]), "", Paragraph(f"{num(c['schedule_share'])}%", S["cell_cb"]),
                 Paragraph(inr(ctx["schedule_total"]), S["cell_rb"])])
    table = _grid(rows, widths, total_rows=[total])
    table.setStyle(TableStyle([("SPAN", (0, total), (1, total))]))
    return [table]


def _section_timeline(ctx):
    cr = ctx["cr"]
    if cr.target_completion_date:
        text = f"The changes are planned for completion by <b>{cr.target_completion_date:%d/%m/%Y}</b>."
    else:
        text = "The completion date will be confirmed separately."
    return [Paragraph(text + " Any change outside the points listed above will be handled as a new change request.", S["p"])]


def _section_payment_details(ctx):
    rows = [[Paragraph(t(label), S["cell_b"]), Paragraph(t(value), S["cell"])] for label, value in ctx["bank_rows"]]
    table = Table(rows, colWidths=[CONTENT_W * 0.42, CONTENT_W * 0.58])
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.75, colors.black),
        ("BACKGROUND", (0, 0), (0, -1), FILL),
        ("LEFTPADDING", (0, 0), (-1, -1), 2.6 * mm), ("RIGHTPADDING", (0, 0), (-1, -1), 2.6 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 1.7 * mm), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.7 * mm),
    ]))
    return [table]


def _story(ctx):
    cr = ctx["cr"]
    story = _letterhead()
    story += [Paragraph("CHANGE REQUEST", S["title"]), Paragraph(t(cr.display_title), S["subtitle"]), Spacer(1, 2.5 * mm)]
    meta = [("Client", cr.client_name), ("Project", cr.project.name), ("Change Request No", cr.ref),
            ("Request Date", f"{cr.request_date:%d/%m/%Y}")]
    if cr.requested_by_contact:
        meta.append(("Requested By", cr.requested_by_contact))
    if cr.client_approved_by or cr.client_approval_date:
        approved = " · ".join(x for x in (cr.client_approved_by,
                                          f"{cr.client_approval_date:%d/%m/%Y}" if cr.client_approval_date else "") if x)
        meta.append(("Approved", approved))
    meta.append(("Target Completion",
                 f"{cr.target_completion_date:%d/%m/%Y}" if cr.target_completion_date else "To be confirmed"))
    story += [Paragraph(f"<b>{label}:</b> {t(value)}", S["meta"]) for label, value in meta]
    billing = ("<font color='#1d7a3a'><b>FREE OF CHARGE</b></font>" if cr.is_free else "Chargeable")
    story.append(Paragraph(f"<b>Billing:</b> {billing}", S["meta"]))

    builders = {
        "overview": lambda: [Paragraph(t(ctx["overview"]), S["p"])],
        "commercials": lambda: _section_commercials(ctx),
        "payment_terms": lambda: _section_payment_terms(ctx),
        "timeline": lambda: _section_timeline(ctx),
        "payment_details": lambda: _section_payment_details(ctx),
    }
    for number, section in enumerate(ctx["sections"], 1):
        heading = Paragraph(f"{number}. {t(section['title'])}", S["sec"])
        body = _section_changes(ctx, number) if section["key"] == "changes" else builders[section["key"]]()
        # Keep each heading with the start of its section.
        story.append(KeepTogether([heading, body[0]]))
        story += body[1:]
    story.append(Spacer(1, 9 * mm))
    story.append(KeepTogether([
        Paragraph(f"Thank you for the opportunity to serve {t(cr.client_name)}.", S["close_b"]),
        Paragraph(f"We look forward to delivering these changes for {t(cr.project.name)}.", S["close"]),
    ]))
    return story


def _page_decor(footer_line):
    company_line = f"{COMPANY['name']} | {COMPANY['website']} | {COMPANY['email']} | {COMPANY['phone']}"
    logo_w, logo_h = ImageReader(str(LOGO)).getSize()
    foot_logo_h = 6.5 * mm
    foot_logo_w = foot_logo_h * logo_w / logo_h

    def draw(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 9)
        canvas.setFillColor(colors.HexColor("#444444"))
        canvas.drawRightString(PAGE_W - MARGIN_X, PAGE_H - 8 * mm, str(doc.page))
        canvas.setFont("Courier", 7.6)
        canvas.setFillColor(FOOT_GREY)
        y = MARGIN_BOTTOM + foot_logo_h + 1.6 * mm + 2
        lines = [company_line] + ([footer_line] if footer_line else [])
        for line in reversed(lines):
            canvas.drawCentredString(PAGE_W / 2, y, plain(line))
            y += 11.4
        canvas.drawImage(str(LOGO), (PAGE_W - foot_logo_w) / 2, MARGIN_BOTTOM, width=foot_logo_w, height=foot_logo_h,
                         mask="auto")
        canvas.restoreState()

    return draw


def filename(cr):
    """'TRES-CR-0024 VENADFIN Change Request.pdf'."""
    return change_request_pdf_name(cr) + ".pdf"


def _build(story, *, title, subject, footer_line):
    buf = io.BytesIO()
    doc = BaseDocTemplate(
        buf, pagesize=A4, leftMargin=MARGIN_X, rightMargin=MARGIN_X, topMargin=MARGIN_TOP,
        bottomMargin=MARGIN_BOTTOM + FOOTER_H, title=title, author=COMPANY["short_name"],
        subject=subject, creator=COMPANY["short_name"],
    )
    frame = Frame(MARGIN_X, MARGIN_BOTTOM + FOOTER_H, CONTENT_W, PAGE_H - MARGIN_TOP - MARGIN_BOTTOM - FOOTER_H,
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="body")
    doc.addPageTemplates([PageTemplate(id="page", frames=[frame], onPage=_page_decor(footer_line))])
    doc.build(story)
    return buf.getvalue()


def change_request_pdf(cr):
    """The change request report as PDF bytes."""
    ctx = change_request_report(cr)
    return _build(_story(ctx), title=filename(cr)[:-4], subject=f"Change request {cr.ref}",
                  footer_line=ctx.get("footer_line", ""))


# ── Monthly change request statement ─────────────────────────────────────────
def _statement_table(rows, totals):
    """Change requests with amount, received and balance (like the table on cr_statement.html)."""
    # Wide enough that "Sl.", "TRES-CR-0097", "05/11/2026" and "Amount (Rs)" stay on one line.
    fixed = [10 * mm, 29 * mm, None, 22 * mm, 25 * mm, 22 * mm, 22 * mm]
    widths = [w if w else CONTENT_W - sum(x for x in fixed if x) for w in fixed]
    small = dict(fontSize=9, leading=12.5)
    st = {k: ParagraphStyle(k + "_s", parent=S[k], **small) for k in ("cell", "cell_b", "cell_c", "cell_cb", "cell_r",
                                                                       "cell_rb")}
    st["cell_d"] = ParagraphStyle("cell_d_s", parent=S["cell_d"], alignment=TA_LEFT, **small)  # short line: no justify
    head = [Paragraph("Sl.", st["cell_cb"]), Paragraph("CR No", st["cell_b"]), Paragraph("Change request", st["cell_b"]),
            Paragraph("Date", st["cell_b"]), Paragraph("Amount (Rs)", st["cell_rb"]), Paragraph("Received", st["cell_rb"]),
            Paragraph("Balance", st["cell_rb"])]
    data = [head]
    for i, row in enumerate(rows, 1):
        cr = row["cr"]
        desc = f"{row['changes']} change{'' if row['changes'] == 1 else 's'} · {cr.status}"
        if row["quote"] and not cr.is_free and row["amount"] is not None:
            desc += f" · Quotation {row['quote'].ref}"
        amount = "Free" if cr.is_free else ("To be quoted" if row["amount"] is None else inr(row["amount"]))
        data.append([Paragraph(str(i), st["cell_c"]), Paragraph(f"<b>{t(cr.ref)}</b>", st["cell"]),
                     [Paragraph(t(cr.display_title), st["cell_b"]), Paragraph(t(desc), st["cell_d"])],
                     Paragraph(f"{cr.request_date:%d/%m/%Y}", st["cell"]), Paragraph(t(amount), st["cell_r"]),
                     Paragraph(inr(row["paid"]) if row["paid"] else "—", st["cell_r"]),
                     Paragraph(inr(row["balance"]) if row["balance"] else "—", st["cell_r"])])
    if not rows:
        data.append([Paragraph("No change requests in this period.", st["cell"])] + [""] * 6)
        table = _grid(data, widths)
        table.setStyle(TableStyle([("SPAN", (0, 1), (-1, 1))]))
        return table
    total = len(data)
    data.append([Paragraph("TOTAL", st["cell_b"]), "", "", ""]
                + [Paragraph(inr(x) if x else "—", st["cell_rb"]) for x in totals])
    table = _grid(data, widths, total_rows=[total])
    table.setStyle(TableStyle([("SPAN", (0, total), (3, total))]))
    return table


def _statement_summary(ctx):
    rows = [[Paragraph(f"Change requests in {t(ctx['period'])}", S["cell"]), Paragraph(inr(ctx["month_total"]), S["cell_r"])]]
    if ctx["month_paid"]:
        rows.append([Paragraph("Less: received", S["cell"]), Paragraph(f"- {inr(ctx['month_paid'])}", S["cell_r"])])
    if ctx["earlier"]:
        rows.append([Paragraph("Earlier change requests: balance", S["cell"]), Paragraph(inr(ctx["earlier_due"]), S["cell_r"])])
    total = len(rows)
    rows.append([Paragraph("TOTAL AMOUNT DUE", S["cell_b"]), Paragraph(f"Rs. {inr(ctx['total_due'])}", S["cell_rb"])])
    table = Table(rows, colWidths=[CONTENT_W - 45 * mm, 45 * mm])
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.75, colors.black), ("BACKGROUND", (0, total), (-1, total), FILL),
        ("LEFTPADDING", (0, 0), (-1, -1), 2.6 * mm), ("RIGHTPADDING", (0, 0), (-1, -1), 2.6 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 1.7 * mm), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.7 * mm),
    ]))
    out = [table]
    if ctx["total_due"] > 0:
        out += [Paragraph(f"Total Amount Due: Rs. {inr(ctx['total_due'])} ({t(ctx['total_due_words'])})", S["strong"]),
                Paragraph(f"Kindly arrange the payment to the account below, quoting the statement number "
                          f"<b>{t(ctx['ref'])}</b>.", S["p"])]
    else:
        out.append(Paragraph("No payment is due for this period.", S["strong"]))
    if ctx["unquoted"]:
        n = len(ctx["unquoted"])
        out.append(Paragraph(f"{n} change request{'' if n == 1 else 's'} still to be quoted "
                             f"{'is' if n == 1 else 'are'} not included in the amount due.",
                             ParagraphStyle("note", parent=S["p"], fontSize=9.5, textColor=MUTED)))
    return out


def statement_pdf(ctx):
    """The monthly change request statement (documents.change_request_statement) as PDF bytes."""
    story = _letterhead()
    story += [Paragraph("CHANGE REQUEST STATEMENT", S["title"]),
              Paragraph(f"Payment request · {t(ctx['period'])}", S["subtitle"]), Spacer(1, 2.5 * mm)]
    meta = [("Client", ctx["client_name"]), ("Project", ctx["project"].name), ("Statement No", ctx["ref"]),
            ("Period", f"{ctx['start']:%d/%m/%Y} – {ctx['end']:%d/%m/%Y}"), ("Date", f"{ctx['generated']:%d/%m/%Y}")]
    story += [Paragraph(f"<b>{label}:</b> {t(value)}", S["meta"]) for label, value in meta]
    builders = {
        "month": lambda: [_statement_table(ctx["rows"], (ctx["month_total"], ctx["month_paid"], ctx["month_due"]))],
        "earlier": lambda: [_statement_table(ctx["earlier"], (ctx["earlier_total"], ctx["earlier_paid"], ctx["earlier_due"]))],
        "summary": lambda: _statement_summary(ctx),
        "payment_details": lambda: _section_payment_details(ctx),
    }
    for number, section in enumerate(ctx["sections"], 1):
        body = builders[section["key"]]()
        story.append(KeepTogether([Paragraph(f"{number}. {t(section['title'])}", S["sec"]), body[0]]))
        story += body[1:]
    story.append(Spacer(1, 9 * mm))
    story.append(KeepTogether([
        Paragraph(f"Thank you for your continued business, {t(ctx['client_name'])}.", S["close_b"]),
        Paragraph(f"For any questions about this statement, write to {t(COMPANY['email'])} or call {t(COMPANY['phone'])}.",
                  S["close"]),
    ]))
    return _build(story, title=ctx["pdf_name"], subject=f"Change request statement {ctx['ref']}",
                  footer_line=ctx.get("footer_line", ""))
