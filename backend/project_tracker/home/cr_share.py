"""Sharing change request documents with the client: the monthly statement pages (HTML / PDF) and
the "Email to client" pages for a change request and for a statement.

The views take the ModelAdmin that registers their URL (ChangeRequestAdmin / ProjectAdmin).
"""
import io
from datetime import date

from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.template.response import TemplateResponse
from django.urls import reverse

from . import work
from .documents import (change_request_email_subject, change_request_items, change_request_pdf_name,
                        change_request_statement, change_request_whatsapp, plain_message)
from .models import ChangeRequest, ClientEmail, Project

MONTHS_BACK = 18


def pdf_response(data, filename, download):
    response = FileResponse(io.BytesIO(data), content_type="application/pdf", as_attachment=download,
                            filename=filename)
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _can_email(user):
    return user.has_perm("home.change_changerequest")


# ── Change request ───────────────────────────────────────────────────────────
def cr_share(cr, user, message):
    """The `share` context of the change request report (Share on WhatsApp / Email to client)."""
    return {
        "ref": cr.ref,
        "message": message,
        "pdf_url": reverse("admin:changerequest_report_pdf", args=[cr.pk]),
        "pdf_name": change_request_pdf_name(cr),
        "email_url": reverse("admin:changerequest_email", args=[cr.pk]) if _can_email(user) else "",
        "last_email": cr.client_emails.first(),
    }


def cr_email_view(model_admin, request, cr_id):
    from .client_email import compose_view
    from .cr_pdf import change_request_pdf

    cr = ChangeRequest.objects.select_related("project").filter(pk=cr_id).first()
    if cr is None:
        raise Http404("Change request not found.")
    if not _can_email(request.user):
        raise PermissionDenied
    message = plain_message(change_request_whatsapp(cr, change_request_items(cr), *_cr_quote(cr)))
    return compose_view(
        model_admin, request, title=f"Email {cr.ref} to the client", kind="CR", project=cr.project,
        change_request=cr,
        initial={"to": cr.client_email, "subject": change_request_email_subject(cr), "message": message},
        attachment_name=change_request_pdf_name(cr) + ".pdf", make_pdf=lambda: change_request_pdf(cr),
        back_url=reverse("admin:changerequest_client_report", args=[cr.pk]), back_label=cr.ref,
        pdf_url=reverse("admin:changerequest_report_pdf", args=[cr.pk]),
        history=list(cr.client_emails.all()[:20]),
    )


def _cr_quote(cr):
    """(quote, calculation) used on the report, or (None, None)."""
    from .documents import change_request_report
    ctx = change_request_report(cr)
    return ctx["quote"], ctx["c"]


# ── Monthly statement ────────────────────────────────────────────────────────
def statement_args(request):
    """(year, month, include_earlier, include_drafts) from ?month=YYYY-MM&earlier=0|1&drafts=1."""
    today = work.local_today()
    year, month = today.year, today.month
    raw = request.GET.get("month", "")
    try:
        y, m = (int(x) for x in raw.split("-"))
        if 2000 <= y <= today.year + 1 and 1 <= m <= 12:
            year, month = y, m
    except ValueError:
        pass
    return year, month, request.GET.get("earlier", "1") != "0", request.GET.get("drafts") == "1"


def _query(year, month, include_earlier, include_drafts):
    q = f"month={year:04d}-{month:02d}"
    if not include_earlier:
        q += "&earlier=0"
    if include_drafts:
        q += "&drafts=1"
    return q


def month_options(project, year, month):
    """The last MONTHS_BACK months, plus any older month with change requests, newest first."""
    today = work.local_today()
    seen, options = set(), []

    def add(d):
        key = f"{d.year:04d}-{d.month:02d}"
        if key not in seen:
            seen.add(key)
            options.append((key, f"{d:%b %Y}"))

    y, m = today.year, today.month
    for _ in range(MONTHS_BACK):
        add(date(y, m, 1))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    for d in project.change_requests.dates("request_date", "month", order="DESC"):
        add(d)
    add(date(year, month, 1))
    return sorted(options, reverse=True)


def _project_for_statement(request, project_id):
    project = Project.objects.filter(pk=project_id).first()
    if project is None:
        raise Http404("Project not found.")
    if not request.user.has_perm("home.view_changerequest"):
        raise PermissionDenied
    return project


def statement_view(model_admin, request, project_id):
    project = _project_for_statement(request, project_id)
    year, month, earlier, drafts = statement_args(request)
    ctx = change_request_statement(project, year, month, earlier, drafts)
    query = _query(year, month, earlier, drafts)
    period = ctx["start"]
    ctx.update({
        **model_admin.admin_site.each_context(request),
        "month_value": f"{year:04d}-{month:02d}",
        "month_options": month_options(project, year, month),
        "share": {
            "ref": f"{ctx['period']} statement",
            "pdf_url": reverse("admin:project_cr_statement_pdf", args=[project.pk]) + "?" + query,
            "pdf_name": ctx["pdf_name"],
            "message": ctx["wa_message"],
            "email_url": (reverse("admin:project_cr_statement_email", args=[project.pk]) + "?" + query
                          if _can_email(request.user) else ""),
            "last_email": project.client_emails.filter(kind="CR_STATEMENT", period=period).first(),
        },
    })
    return TemplateResponse(request, "admin/home/reports/cr_statement.html", ctx)


def statement_pdf_view(model_admin, request, project_id):
    from .cr_pdf import statement_pdf

    project = _project_for_statement(request, project_id)
    ctx = change_request_statement(project, *statement_args(request))
    return pdf_response(statement_pdf(ctx), ctx["pdf_name"] + ".pdf", request.GET.get("download") == "1")


def statement_email_view(model_admin, request, project_id):
    from .client_email import compose_view
    from .cr_pdf import statement_pdf

    project = _project_for_statement(request, project_id)
    if not _can_email(request.user):
        raise PermissionDenied
    year, month, earlier, drafts = statement_args(request)
    ctx = change_request_statement(project, year, month, earlier, drafts)
    query = _query(year, month, earlier, drafts)
    return compose_view(
        model_admin, request, title=f"Email the {ctx['period']} statement to the client", kind="CR_STATEMENT",
        project=project, period=ctx["start"],
        initial={"to": ctx["client_email"], "subject": ctx["email_subject"], "message": plain_message(ctx["wa_message"])},
        attachment_name=ctx["pdf_name"] + ".pdf", make_pdf=lambda: statement_pdf(ctx),
        back_url=reverse("admin:project_cr_statement", args=[project.pk]) + "?" + query,
        back_label=f"{project.name}: {ctx['period']} statement",
        pdf_url=reverse("admin:project_cr_statement_pdf", args=[project.pk]) + "?" + query,
        history=list(ClientEmail.objects.filter(project=project, kind="CR_STATEMENT", period=ctx["start"])[:20]),
    )
