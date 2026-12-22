"""
Content of the printable client documents, in the Tresvance quotation format:
quotation, change request report, invoice and the project change request register.
Templates live in templates/admin/home/reports/.
"""
import re
from datetime import date as dt
from datetime import timedelta

from .branding import COMPANY, bank_details, brand_context
from .quotation_calc import _r2, rupees_in_words

HEADINGS = {
    "WEBSITE": "Website Design & Development",
    "WEB_APP": "Web Application Development",
    "ECOMMERCE": "E-Commerce Platform Development",
    "ERP": "ERP Software Development",
    "MOBILE": "Mobile App Development",
    "CUSTOM": "Custom Software Development",
}
# Used in the footer line: "<CLIENT> WEBSITE PROPOSAL | DECEMBER 2026 | CONFIDENTIAL"
SHORT_NAMES = {
    "WEBSITE": "WEBSITE", "WEB_APP": "WEB APPLICATION", "ECOMMERCE": "E-COMMERCE", "ERP": "ERP",
    "MOBILE": "MOBILE APP", "CUSTOM": "SOFTWARE",
}
SUBJECTS = {
    "WEBSITE": "the corporate website", "WEB_APP": "a web application", "ECOMMERCE": "an e-commerce platform",
    "ERP": "an ERP / business software solution", "MOBILE": "a mobile application",
    "CUSTOM": "a custom software solution",
}

_MARKER = re.compile(r"^(?:[\d.)]+|[•\-*>])\s+")


def parse_points(text):
    """Split free text into points: one per bullet / numbered line, blank lines end a point."""
    points, current = [], []
    for line in (text or "").strip().splitlines():
        s = line.strip()
        if not s:
            if current:
                points.append(" ".join(current))
                current = []
            continue
        if _MARKER.match(s):
            if current:
                points.append(" ".join(current))
            current = [_MARKER.sub("", s, count=1)]
        else:
            current.append(s)
    if current:
        points.append(" ".join(current))
    return points


def paragraphs(text):
    return [p.strip() for p in re.split(r"\n\s*\n|\r\n\s*\r\n", (text or "").strip()) if p.strip()]


def month_year(d):
    return (d or dt.today()).strftime("%B %Y").upper()


def base_context(footer_line=""):
    return {**brand_context(), "footer_line": footer_line}


# ── Quotation ─────────────────────────────────────────────────────────────────
def _type_text(q, table, fallback):
    if q.project_type == "OTHER":
        return q.custom_project_type or fallback
    return table.get(q.project_type, fallback)


def quotation_document(q, c):
    cr = q.change_request if q.is_change_request else None
    project_name = (cr.project.name if cr else None) or (q.project.name if q.project_id else "") or q.project_title

    if q.is_change_request:
        heading = q.document_title or "Change Request Quotation"
        service_type = q.service_type or (f"Change Request — {project_name}" if project_name else "Change Request")
        footer_kind = "CHANGE REQUEST QUOTATION"
        total_label = "TOTAL CHANGE REQUEST COST"
        scope_title = "Requested Changes"
        if cr:
            default_overview = (
                f"This quotation covers the changes requested by {q.client_name}"
                f"{' for ' + project_name if project_name else ''} under change request {cr.ref}. "
                f"It sets out each requested change, its implementation scope and the commercial terms for the work."
            )
        else:
            default_overview = (
                f"This quotation covers the changes requested by {q.client_name}"
                f"{' for ' + project_name if project_name else ''}, with the implementation scope and commercial terms."
            )
        if c["free"]:
            note = f" ({cr.billing_note})" if cr and cr.billing_note else ""
            default_overview += f" These changes will be carried out free of charge{note}."
    else:
        type_heading = _type_text(q, HEADINGS, "Software Development")
        heading = q.document_title or type_heading
        service_type = q.service_type or type_heading
        footer_kind = _type_text(q, SHORT_NAMES, "PROJECT").upper() + " PROPOSAL"
        total_label = "TOTAL PROJECT COST (ONE-TIME)"
        scope_title = "Scope of Website Development" if q.project_type == "WEBSITE" else "Scope of Work"
        subject = f"the {q.project_title}" if q.project_title else _type_text(q, SUBJECTS, "the project")
        default_overview = (
            f"We are pleased to present this commercial quotation for the design and development of {subject} "
            f"for {q.client_name}. This proposal covers the complete scope of work, technical features, "
            f"commercials and payment terms for a fast, secure and professional solution."
        )

    has_technical = bool(q.technical_features.strip() or q.additional_features)
    has_terms = bool(q.terms or q.amc_line)
    chargeable = not c["free"] and c["grand_total"] > 0
    keys = [("overview", f"{'Change Request' if q.is_change_request else 'Project'} Overview")]
    if q.scope_sections:
        keys.append(("scope", scope_title))
    if has_technical:
        keys.append(("technical", "Technical Features"))
    if q.client_responsibilities:
        keys.append(("responsibilities", "Client Responsibilities"))
    keys.append(("commercial", "Commercial Summary"))
    if chargeable and c["schedule"]:
        keys.append(("payment_terms", "Payment Terms"))
    if has_terms:
        keys.append(("terms", "Terms & Conditions"))
    if chargeable:
        keys.append(("payment_details", "Payment Details"))

    notes = q.price_notes if isinstance(q.price_notes, dict) else {}
    if c["free"]:
        lines = [{
            "name": q.summary_title or (cr.display_title if cr else "Implementation of the requested changes"),
            "desc": paragraphs(q.summary_description) or ["Provided free of charge. No invoice will be raised for this work."],
            "price": None,
        }]
    elif q.summary_single:
        lines = [{"name": q.summary_title or heading, "desc": paragraphs(q.summary_description),
                  "price": c["quote_price"]}]
    else:
        lines = [{"name": r["name"], "desc": paragraphs(notes.get(r["name"], "")), "price": r["price"]}
                 for r in c["price_rows"]]

    payment_note = q.payment_note
    if not payment_note and c["schedule"]:
        first = c["schedule"][0]
        if "advance" in first["name"].lower() and len(c["schedule"]) > 1:
            payment_note = (f"Project work will commence only after receipt of the "
                            f"{first['share']:g}% advance payment.")

    if q.is_change_request:
        closing_2 = q.closing_note or (
            f"We look forward to delivering these changes{' for ' + project_name if project_name else ''}.")
    else:
        closing_2 = q.closing_note or "We look forward to building your digital platform with the best solutions."

    return {
        "heading": heading,
        "service_type": service_type,
        "project_name": project_name,
        "change_request": cr,
        "sections": [{"key": k, "title": t} for k, t in keys],
        "overview_paras": paragraphs(q.overview) or [default_overview],
        "technical_paras": paragraphs(q.technical_features),
        "price_lines": lines,
        "total_label": total_label,
        "schedule_total": _r2(sum(s["amount"] for s in c["schedule"])),
        "payment_note": payment_note,
        "closing_1": f"Thank you for the opportunity to serve {q.client_name}.",
        "closing_2": closing_2,
        "footer_line": f"{q.client_name.upper()} {footer_kind} | {month_year(q.quote_date)} | CONFIDENTIAL",
    }


# ── Change request report ────────────────────────────────────────────────────
def change_request_items(cr):
    """The requested changes, one per point of the description, each with the matching implementation
    note from the technical scope: [{"text", "detail"}]. Notes without a matching point come last, text ""."""
    changes = parse_points(cr.description) or ([cr.description.strip()] if cr.description.strip() else [])
    details = parse_points(cr.technical_scope)
    items = [{"text": text, "detail": details[i] if i < len(details) else ""} for i, text in enumerate(changes)]
    items += [{"text": "", "detail": extra} for extra in details[len(changes):]]
    return items


def change_request_pdf_name(cr):
    """'TRES-CR-0024 VENADFIN Change Request' (no characters Windows refuses in file names)."""
    return safe_file_name(f"{cr.ref} {cr.client_name} Change Request")


WA_MAX_POINTS = 6      # changes listed in the WhatsApp message; the rest are in the PDF
WA_POINT_CHARS = 120


def change_request_whatsapp(cr, items, quote=None, c=None):
    """Short message sent with the change request PDF on WhatsApp (*bold* is WhatsApp formatting)."""
    from .templatetags.quote_tags import inr
    lines = [f"Hello {cr.client_name} team,", "",
             f"Please find attached the change request for *{cr.project.name}*:",
             f"*{cr.ref} – {cr.display_title}*", ""]
    points = [" ".join(it["text"].split()) for it in items if it["text"]]
    if points:
        lines.append(f"Requested changes ({len(points)}):" if len(points) > 1 else "Requested change:")
        for number, text in enumerate(points[:WA_MAX_POINTS], 1):
            short = text if len(text) <= WA_POINT_CHARS else text[:WA_POINT_CHARS - 1].rstrip() + "…"
            lines.append(f"{number}. {short}")
        if len(points) > WA_MAX_POINTS:
            lines.append(f"…and {len(points) - WA_MAX_POINTS} more in the PDF.")
        lines.append("")
    if cr.target_completion_date:
        lines.append(f"Target completion: {cr.target_completion_date:%d/%m/%Y}")
    if cr.is_free:
        lines.append("Cost: Free of charge")
    elif quote and c:
        lines.append(f"Cost: Rs. {inr(c['grand_total'])} (quotation {quote.ref})")
    if lines[-1]:
        lines.append("")
    lines += ["Regards,", COMPANY["short_name"]]
    return "\n".join(lines)


def change_request_report(cr):
    """Context for the client change request report (templates/admin/home/reports/change_request.html)."""
    items = change_request_items(cr)

    quote = None
    c = None
    if not cr.is_free:
        quote = (cr.quotations.exclude(status="REJECTED").order_by("-quote_date", "-id").first())
        if quote:
            c = quote.calculate()
            if c["grand_total"] <= 0:
                quote, c = None, None

    lines = []
    if quote:
        notes = quote.price_notes if isinstance(quote.price_notes, dict) else {}
        if quote.summary_single:
            lines = [{"name": quote.summary_title or cr.display_title, "desc": paragraphs(quote.summary_description),
                      "price": c["quote_price"]}]
        else:
            lines = [{"name": r["name"], "desc": paragraphs(notes.get(r["name"], "")), "price": r["price"]}
                     for r in c["price_rows"]]

    project = cr.project.name
    keys = [("overview", "Overview"), ("changes", "Requested Changes"), ("commercials", "Commercials")]
    if quote and c["schedule"]:
        keys.append(("payment_terms", "Payment Terms"))
    keys.append(("timeline", "Timeline"))  # a record of the request: no signing section
    if quote:
        keys.append(("payment_details", "Payment Details"))

    overview = (
        f"This document records the changes requested by {cr.client_name} for {project}. "
        f"It lists each requested change with its implementation details, the commercials and the expected "
        f"timeline."
    )
    return {
        **base_context(f"{cr.client_name.upper()} CHANGE REQUEST {cr.ref} | {month_year(cr.request_date)} | CONFIDENTIAL"),
        "cr": cr,
        "items": items,
        "quote": quote,
        "c": c,
        "price_lines": lines,
        "schedule_total": _r2(sum(s["amount"] for s in c["schedule"])) if c else 0,
        "sections": [{"key": k, "title": t} for k, t in keys],
        "overview": overview,
        "bank_rows": bank_details() if quote else [],
        "generated": dt.today(),
        "wa_message": change_request_whatsapp(cr, items, quote, c),
        "pdf_name": change_request_pdf_name(cr),
    }


def plain_message(message):
    """A WhatsApp message for email: the *bold* markers taken out."""
    return re.sub(r"\*([^*\n]+)\*", r"\1", message)


def change_request_email_subject(cr):
    return f"Change request {cr.ref}: {cr.display_title} | {cr.project.name}"[:200]


def safe_file_name(name):
    """A file name without characters Windows refuses (no extension added)."""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", name)
    return re.sub(r"\s+", " ", name).strip()[:150]


# ── Monthly change request statement (payment request) ───────────────────────
def _statement_row(cr):
    """Amount, received and balance of one change request. amount is None while it isn't quoted."""
    quotes = [q for q in cr.quotations.all() if q.status != "REJECTED"]
    quote = max(quotes, key=lambda q: (q.quote_date, q.pk)) if quotes else None
    paid = _r2(sum(float(i.total) for q in cr.quotations.all() for i in q.invoices.all() if i.status == "PAID"))
    if cr.is_free:
        amount = 0.0
    elif quote and quote.grand_total:
        amount = _r2(float(quote.grand_total))
    else:
        amount = None
    balance = _r2(max((amount or 0) - paid, 0)) if amount is not None else 0.0
    return {"cr": cr, "quote": quote, "amount": amount, "paid": paid, "balance": balance,
            "changes": len(parse_points(cr.description)) or (1 if cr.description.strip() else 0)}


def statement_ref(project, start):
    return f"TRES-CRS-{start:%Y%m}-{project.pk:03d}"


def change_request_statement(project, year, month, include_earlier=True, include_drafts=False):
    """Context for a project's monthly change request statement: the change requests requested in the
    month, the earlier ones not fully paid, and the amount due (templates/admin/home/reports/cr_statement.html)."""
    start = dt(year, month, 1)
    end = (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    left_out = ["Rejected"] + ([] if include_drafts else ["Draft"])
    crs = (project.change_requests.exclude(status__in=left_out)
           .prefetch_related("quotations__invoices").order_by("request_date", "id"))
    rows = [_statement_row(cr) for cr in crs.filter(request_date__range=(start, end))]
    earlier = []
    if include_earlier:
        earlier = [row for row in (_statement_row(cr) for cr in crs.filter(request_date__lt=start)) if row["balance"] > 0]

    month_total = _r2(sum(row["amount"] or 0 for row in rows))
    month_paid = _r2(sum(row["paid"] for row in rows))
    month_due = _r2(sum(row["balance"] for row in rows))
    earlier_due = _r2(sum(row["balance"] for row in earlier))
    total_due = _r2(month_due + earlier_due)
    latest = project.change_requests.order_by("-request_date", "-id")
    client_name = next((cr.client_name for cr in latest if cr.client_name), project.name)
    client_email = next((cr.client_email for cr in latest if cr.client_email), "")
    ref = statement_ref(project, start)
    period = f"{start:%B %Y}"

    sections = [("month", f"Change Requests in {period}")]
    if earlier:
        sections.append(("earlier", "Earlier Change Requests Not Yet Paid"))
    sections.append(("summary", "Payment Summary"))
    if total_due > 0:
        sections.append(("payment_details", "Payment Details"))
    ctx = {
        **base_context(f"{client_name.upper()} CHANGE REQUEST STATEMENT {ref} | {period.upper()} | CONFIDENTIAL"),
        "project": project, "client_name": client_name, "client_email": client_email,
        "ref": ref, "start": start, "end": end, "period": period,
        "rows": rows, "earlier": earlier, "unquoted": [row for row in rows if row["amount"] is None],
        "month_total": month_total, "month_paid": month_paid, "month_due": month_due,
        "earlier_paid": _r2(sum(row["paid"] for row in earlier)),
        "earlier_total": _r2(sum(row["amount"] or 0 for row in earlier)),
        "earlier_due": earlier_due, "total_due": total_due,
        "total_due_words": rupees_in_words(total_due) if total_due > 0 else "",
        "sections": [{"key": k, "title": t} for k, t in sections],
        "bank_rows": bank_details() if total_due > 0 else [],
        "include_earlier": include_earlier, "include_drafts": include_drafts,
        "generated": dt.today(),
        "pdf_name": safe_file_name(f"{ref} {client_name} Change Request Statement {start:%b %Y}"),
    }
    ctx["wa_message"] = statement_whatsapp(ctx)
    ctx["email_subject"] = f"Change request statement, {period} | {project.name}"[:200]
    return ctx


def statement_whatsapp(ctx):
    """Short message sent with the monthly statement PDF."""
    from .templatetags.quote_tags import inr
    period = ctx["period"]
    lines = [f"Hello {ctx['client_name']} team,", "",
             f"Please find attached the change request statement for *{ctx['project'].name}*, *{period}*.", ""]
    count = len(ctx["rows"])
    if count:
        total = f" (Rs. {inr(ctx['month_total'])})" if ctx["month_total"] else ""
        lines.append(f"Change requests in {period}: {count}{total}")
    else:
        lines.append(f"No new change requests in {period}.")
    if ctx["month_paid"]:
        lines.append(f"Received: Rs. {inr(ctx['month_paid'])}")
    if ctx["earlier_due"]:
        lines.append(f"Earlier balance: Rs. {inr(ctx['earlier_due'])}")
    lines.append("")
    if ctx["total_due"] > 0:
        lines += [f"*Amount due: Rs. {inr(ctx['total_due'])}*",
                  "Kindly arrange the payment at your earliest convenience. The bank details are in the PDF."]
    else:
        lines.append("No payment is due for this period.")
    lines += ["", "Regards,", COMPANY["short_name"]]
    return "\n".join(lines)


# ── Project change request register ──────────────────────────────────────────
def change_request_register(project):
    crs = list(project.change_requests.prefetch_related("quotations__invoices").order_by("-request_date", "-id"))
    rows = []
    totals = {"count": len(crs), "free": 0, "quoted": 0.0, "invoiced": 0.0, "paid": 0.0, "pending": 0}
    for cr in crs:
        quotes = [q for q in cr.quotations.all() if q.status != "REJECTED"]
        quote = max(quotes, key=lambda q: (q.quote_date, q.pk)) if quotes else None
        invoices = [i for q in cr.quotations.all() for i in q.invoices.all() if i.status != "CANCELLED"]
        invoiced = sum(float(i.total) for i in invoices)
        paid = sum(float(i.total) for i in invoices if i.status == "PAID")
        if cr.is_free:
            totals["free"] += 1
        elif quote and quote.grand_total:
            totals["quoted"] += float(quote.grand_total)
        else:
            totals["pending"] += 1
        totals["invoiced"] += invoiced
        totals["paid"] += paid
        rows.append({"cr": cr, "quote": quote, "invoiced": invoiced, "paid": paid})
    return {
        **base_context(f"{project.name.upper()} CHANGE REQUEST REGISTER | {month_year(dt.today())} | CONFIDENTIAL"),
        "project": project,
        "rows": rows,
        "totals": totals,
        "generated": dt.today(),
    }


# ── Invoice ──────────────────────────────────────────────────────────────────
def invoice_document(inv):
    q = inv.quotation
    return {
        **base_context(f"INVOICE {inv.number} | {inv.client_name.upper()} | {month_year(inv.invoice_date)}"),
        "inv": inv,
        "q": q,
        "title": "Tax Invoice" if inv.gst_amount else "Invoice",
        "words": rupees_in_words(inv.total),
        "bank_rows": bank_details(),
        "client_lines": [line for line in (inv.client_address or "").splitlines() if line.strip()],
    }
