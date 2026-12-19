"""Admin: PDFs stored with a project (old quotations, pricing sheets, invoices).

Upload a PDF from the project page or from Quotation & Estimation: the details are
read from it (pdf_import.py) and shown next to a preview so they can be checked and
corrected. Files are opened through the admin only (login + permission), never as
public /media/ links.
"""
from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import path, reverse
from django.utils.html import format_html, format_html_join
from django.views.decorators.clickjacking import xframe_options_sameorigin

from . import pdf_import
from .branding import COMPANY
from .models import ProjectDocument
from .templatetags.quote_tags import inr

AUTO = "AUTO"
_SYMBOLS = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}
_READ_COLOURS = {"FULL": "#3fb950", "PARTIAL": "#d29922", "NO_TEXT": "#f85149"}


def money(amount, currency="INR"):
    if amount in (None, ""):
        return "—"
    number = inr(amount)
    symbol = _SYMBOLS.get((currency or "").upper())
    return f"{symbol}{number}" if symbol else f"{currency} {number}".strip()


def pdf_url(doc, download=False):
    url = reverse("admin:home_projectdocument_pdf", args=[doc.pk])
    return f"{url}?download=1" if download else url


def apply_parsed(doc, text, pages, keep_type=True):
    """Store the PDF's text and the details read from it on the document."""
    data = pdf_import.parse_document(text, COMPANY["name"])
    doc.extracted_text, doc.page_count = text, pages
    if not keep_type:
        doc.doc_type = data["doc_type"]
    doc.title = data["title"] or doc.original_name.rsplit(".", 1)[0][:200]
    doc.reference = data["reference"][:60]
    doc.client_name = data["client_name"][:200]
    doc.document_date = data["document_date"]
    doc.currency = data["currency"] or "INR"
    doc.total_amount = data["total_amount"]
    doc.line_items = data["line_items"]
    doc.payment_stages = data["payment_stages"]
    if len(text.strip()) < 30:
        doc.read_status = "NO_TEXT"
    elif doc.reference and doc.document_date and doc.total_amount is not None:
        doc.read_status = "FULL"
    else:
        doc.read_status = "PARTIAL"
    return data


def read_summary(doc):
    """(level, message) describing what was read, for the admin message after upload / re-read."""
    if doc.read_status == "NO_TEXT":
        return messages.WARNING, ("No text was found in this PDF (it looks like a scanned image), so nothing could be "
                                  "read from it. It is stored with the project: type the details in below.")
    found = [doc.reference and f"ref {doc.reference}",
             doc.document_date and f"{doc.document_date:%d %b %Y}",
             doc.client_name,
             doc.total_amount is not None and f"total {money(doc.total_amount, doc.currency)}",
             doc.line_items and f"{len(doc.line_items)} summary line{'s' if len(doc.line_items) != 1 else ''}",
             doc.payment_stages and f"{len(doc.payment_stages)} payment stage{'s' if len(doc.payment_stages) != 1 else ''}"]
    missing = [name for name, value in (("reference", doc.reference), ("date", doc.document_date),
                                        ("client", doc.client_name), ("total", doc.total_amount is not None))
               if not value]
    message = "Read from the PDF: " + " · ".join(str(f) for f in found if f) + "."
    if missing:
        message += f" Not found: {', '.join(missing)}: fill {'it' if len(missing) == 1 else 'them'} in below."
    message += " Check the details against the preview and correct anything that was read wrong."
    return (messages.SUCCESS if doc.read_status == "FULL" else messages.WARNING), message


class DocumentUploadForm(forms.ModelForm):
    doc_type = forms.ChoiceField(label="Type", initial=AUTO,
                                 choices=[(AUTO, "Detect from the PDF")] + ProjectDocument.TYPE_CHOICES)

    class Meta:
        model = ProjectDocument
        fields = ["project", "doc_type", "file", "notes"]
        help_texts = {"file": "A PDF, up to the size limit. Details such as the reference, date and total are "
                              "read from it after upload."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["file"].widget.attrs["accept"] = "application/pdf,.pdf"
        self.fields["file"].help_text = (f"A PDF up to {settings.DOCUMENT_MAX_MB} MB. The reference, date, client, "
                                         "total, summary lines and payment stages are read from it after upload.")
        self.pdf_text, self.pdf_pages = "", 0

    def clean_file(self):
        upload = self.cleaned_data["file"]
        limit = settings.DOCUMENT_MAX_MB
        if upload.size > limit * 1024 * 1024:
            raise ValidationError(f"This file is {upload.size / 1048576:.1f} MB; the limit is {limit} MB.")
        if not upload.name.lower().endswith(".pdf"):
            raise ValidationError("Upload a PDF file (.pdf).")
        head = upload.read(1024)
        upload.seek(0)
        if b"%PDF-" not in head:
            raise ValidationError("This file isn't a PDF.")
        try:
            self.pdf_text, self.pdf_pages = pdf_import.extract_text(upload)
        except pdf_import.PdfReadError as exc:
            raise ValidationError(str(exc))
        finally:
            upload.seek(0)
        return upload

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("doc_type") == AUTO:
            cleaned["doc_type"] = pdf_import.guess_type(self.pdf_text) if self.pdf_text else "QUOTATION"
        return cleaned


@admin.register(ProjectDocument)
class ProjectDocumentAdmin(admin.ModelAdmin):
    list_display = ("name_display", "project_display", "doc_type", "document_date", "total_display", "read_display",
                    "open_link")
    list_display_links = ("name_display",)
    list_filter = ("doc_type", "read_status", "project")
    search_fields = ("title", "reference", "client_name", "original_name", "notes", "extracted_text", "project__name")
    list_select_related = ("project",)
    readonly_fields = ("file_info", "summary_table", "stages_table", "preview", "text_display")
    actions = ["read_again"]
    change_form_template = "admin/home/projectdocument/change_form.html"

    # ── Forms ────────────────────────────────────────────────────────────────
    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            kwargs["form"] = DocumentUploadForm
        return super().get_form(request, obj, **kwargs)

    def get_fieldsets(self, request, obj=None):
        if obj is None:
            return [(None, {
                "fields": ("project", "doc_type", "file", "notes"),
                "description": "Upload an old quotation, pricing sheet or invoice as PDF. It is stored with the "
                               "project, and its details are read from the PDF for you to check on the next page.",
            })]
        return [
            (None, {"fields": ("project", "doc_type", "file_info")}),
            ("Details read from the PDF", {
                "fields": ("title", "reference", "client_name", "document_date", ("currency", "total_amount"), "notes"),
                "description": "Check these against the preview below and correct anything that was read wrong.",
            }),
            ("Commercial summary and payment stages", {"fields": ("summary_table", "stages_table")}),
            ("Preview", {"fields": ("preview",)}),
            ("Text found in the PDF", {"fields": ("text_display",), "classes": ("collapse",)}),
        ]

    def save_model(self, request, obj, form, change):
        if not change:
            upload = form.cleaned_data["file"]
            obj.original_name = upload.name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1][:255]
            obj.file_size = upload.size
            obj.uploaded_by = (request.user.get_full_name() or request.user.get_username())[:150]
            apply_parsed(obj, form.pdf_text, form.pdf_pages)
        super().save_model(request, obj, form, change)

    def response_add(self, request, obj, post_url_continue=None):
        if "_popup" in request.POST:
            return super().response_add(request, obj, post_url_continue)
        level, message = read_summary(obj)
        self.message_user(request, f"Uploaded “{obj.original_name}” to {obj.project.name}. {message}", level)
        if "_addanother" in request.POST:
            return redirect(f"{reverse('admin:home_projectdocument_add')}?project={obj.project_id}")
        return redirect(reverse("admin:home_projectdocument_change", args=[obj.pk]))

    # ── Opening the PDF ──────────────────────────────────────────────────────
    def get_urls(self):
        view = self.admin_site.admin_view(xframe_options_sameorigin(self.pdf_view))
        return [path("<int:pk>/pdf/", view, name="home_projectdocument_pdf")] + super().get_urls()

    def pdf_view(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        doc = get_object_or_404(ProjectDocument, pk=pk)
        try:
            handle = doc.file.open("rb")
        except (OSError, ValueError):
            raise Http404("The PDF file is missing on the server.")
        response = FileResponse(handle, content_type="application/pdf", as_attachment="download" in request.GET,
                                filename=doc.original_name or "document.pdf")
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response

    # ── Action ───────────────────────────────────────────────────────────────
    @admin.action(description="Read the details again from the PDF (replaces the details)", permissions=["change"])
    def read_again(self, request, queryset):
        done, failed = 0, []
        for doc in queryset.select_related("project"):
            try:
                with doc.file.open("rb") as handle:
                    text, pages = pdf_import.extract_text(handle)
            except (OSError, ValueError, pdf_import.PdfReadError) as exc:
                failed.append(f"{doc.display_name}: {exc}")
                continue
            apply_parsed(doc, text, pages)
            doc.save()
            done += 1
        if done:
            self.message_user(request, f"Read {done} document{'s' if done != 1 else ''} again.", messages.SUCCESS)
        for problem in failed:
            self.message_user(request, problem, messages.ERROR)

    # ── List columns ─────────────────────────────────────────────────────────
    @admin.display(description="Document", ordering="title")
    def name_display(self, obj):
        ref = format_html("<b>{}</b> · ", obj.reference) if obj.reference else ""
        return format_html('{}<div style="color:var(--body-quiet-color);font-size:11px;margin-top:2px;">{}{} · {} page{}</div>',
                           obj.display_name, ref, obj.original_name, obj.page_count, "" if obj.page_count == 1 else "s")

    @admin.display(description="Project / client", ordering="project__name")
    def project_display(self, obj):
        if not obj.client_name:
            return obj.project.name
        return format_html('{}<div style="color:var(--body-quiet-color);font-size:11px;margin-top:2px;">{}</div>',
                           obj.project.name, obj.client_name)

    @admin.display(description="Total", ordering="total_amount")
    def total_display(self, obj):
        return money(obj.total_amount, obj.currency)

    @admin.display(description="Read", ordering="read_status")
    def read_display(self, obj):
        if not obj.read_status:
            return "—"
        return format_html('<span style="color:{};font-weight:600;">{}</span>',
                           _READ_COLOURS.get(obj.read_status, "inherit"), obj.get_read_status_display())

    @admin.display(description="PDF")
    def open_link(self, obj):
        return format_html('<a href="{}" target="_blank" rel="noopener">Open PDF</a>', pdf_url(obj))

    # ── Change page panels ───────────────────────────────────────────────────
    @admin.display(description="File")
    def file_info(self, obj):
        size = f"{obj.file_size / 1048576:.1f} MB" if obj.file_size >= 1048576 else f"{max(1, obj.file_size // 1024)} KB"
        uploaded = f"{obj.uploaded_at:%d %b %Y}" if obj.uploaded_at else ""
        return format_html(
            '<b>{}</b> · {} · {} page{} · uploaded {}{}{}<div class="doc-buttons" style="margin-top:8px;display:flex;gap:8px;flex-wrap:wrap;">'
            '<a class="button" href="{}" target="_blank" rel="noopener">Open PDF</a>'
            '<a class="button" href="{}">Download</a>'
            '<a class="button" href="{}">Back to {}</a></div>',
            obj.original_name, size, obj.page_count, "" if obj.page_count == 1 else "s", uploaded,
            " by " if obj.uploaded_by else "", obj.uploaded_by,
            pdf_url(obj), pdf_url(obj, download=True),
            reverse("admin:home_project_change", args=[obj.project_id]), obj.project.name)

    @admin.display(description="Commercial summary")
    def summary_table(self, obj):
        rows = obj.line_items or []
        if not rows:
            return "No summary lines were found in the PDF."
        body = format_html_join("", "<tr><td>{}</td><td>{}{}</td><td style=\"text-align:right;white-space:nowrap;\">{}</td></tr>", (
            (i, r.get("name", ""),
             format_html('<div style="color:var(--body-quiet-color);font-size:12px;">{}</div>', r["description"])
             if r.get("description") else "",
             money(r.get("amount"), obj.currency))
            for i, r in enumerate(rows, 1)))
        return format_html('<table style="width:100%;max-width:820px;"><thead><tr><th>#</th><th>Item</th>'
                           '<th style="text-align:right;">Amount</th></tr></thead><tbody>{}</tbody></table>', body)

    @admin.display(description="Payment stages")
    def stages_table(self, obj):
        rows = obj.payment_stages or []
        if not rows:
            return "No payment stages were found in the PDF."
        body = format_html_join("", "<tr><td>{}</td><td>{}{}</td><td style=\"text-align:right;\">{}</td>"
                                    "<td style=\"text-align:right;white-space:nowrap;\">{}</td></tr>", (
            (i, r.get("name", ""),
             format_html(' <span style="color:var(--body-quiet-color);">{}</span>', r["description"])
             if r.get("description") else "",
             f"{r['share']}%" if r.get("share") is not None else "—",
             money(r.get("amount"), obj.currency))
            for i, r in enumerate(rows, 1)))
        return format_html('<table style="width:100%;max-width:820px;"><thead><tr><th>#</th><th>Stage</th>'
                           '<th style="text-align:right;">Share</th><th style="text-align:right;">Amount</th></tr>'
                           '</thead><tbody>{}</tbody></table>', body)

    @admin.display(description="PDF")
    def preview(self, obj):
        return format_html('<iframe src="{}" title="PDF preview" style="width:100%;max-width:1000px;height:780px;'
                           'border:1px solid var(--hairline-color);border-radius:6px;background:#fff;"></iframe>',
                           pdf_url(obj))

    @admin.display(description="Text")
    def text_display(self, obj):
        if not obj.extracted_text:
            return "No text found (scanned PDF)."
        return format_html('<pre style="white-space:pre-wrap;max-height:420px;overflow:auto;font-size:12px;'
                           'margin:0;">{}</pre>', obj.extracted_text[:30000])


# ── Used by the project page ──────────────────────────────────────────────────
def project_documents_panel(project):
    """The "Quotations & documents" table on a project's admin page."""
    upload = reverse("admin:home_projectdocument_add") + f"?project={project.pk}"
    docs = list(project.documents.all())
    button = format_html('<a class="button" href="{}" style="background:#238636;color:#fff;font-weight:700;'
                         'text-decoration:none;display:inline-block;">+ Upload PDF</a>', upload)
    if not docs:
        return format_html('<p style="margin:0 0 10px;">No documents yet. Upload old quotations, pricing sheets '
                           'or invoices (PDF) for this project; their details are read from the PDF.</p>{}', button)
    rows = format_html_join("", (
        '<tr><td><a href="{}">{}</a><div style="color:var(--body-quiet-color);font-size:11px;">{}</div></td>'
        '<td>{}</td><td>{}</td><td style="white-space:nowrap;">{}</td>'
        '<td style="text-align:right;white-space:nowrap;">{}</td>'
        '<td style="white-space:nowrap;"><a href="{}" target="_blank" rel="noopener">Open PDF</a></td></tr>'), (
        (reverse("admin:home_projectdocument_change", args=[d.pk]), d.display_name, d.original_name,
         d.get_doc_type_display(), d.reference or "—",
         f"{d.document_date:%d %b %Y}" if d.document_date else "—",
         money(d.total_amount, d.currency), pdf_url(d))
        for d in docs))
    return format_html(
        '<div style="margin-bottom:10px;">{}</div><table style="width:100%;max-width:980px;"><thead><tr>'
        '<th>Document</th><th>Type</th><th>Ref</th><th>Date</th><th style="text-align:right;">Total</th><th></th>'
        '</tr></thead><tbody>{}</tbody></table>', button, rows)
