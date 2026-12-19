"""
Quotation & Estimation module inside the Django admin: project quotations,
change request costing, invoices and the printable documents.

    /admin/home/quotation/builder/                    list: project quotations, change requests, invoices
    /admin/home/quotation/builder/new/                new estimate (live calculator)
    /admin/home/quotation/builder/new/?change_request=<id>
                                                      cost a change request (opens its quotation if it has one)
    /admin/home/quotation/builder/<id>/               edit estimate, payment stages and invoices
    /admin/home/quotation/builder/api/save/           POST JSON, create/update
    /admin/home/quotation/builder/api/<id>/delete/    POST
    /admin/home/quotation/builder/api/<id>/duplicate/ POST
    /admin/home/quotation/builder/api/<id>/invoice/   POST {stage: <index> | "balance"} raise an invoice
    /admin/home/quotation/builder/api/invoice/<id>/status/  POST {status: PAID | UNPAID | CANCELLED}
    /admin/home/quotation/builder/api/invoice/<id>/delete/  POST (cancelled invoices only)
    /admin/home/quotation/<id>/quotation/             printable client quotation (no internal costs)
    /admin/home/quotation/<id>/cost-sheet/            printable internal cost sheet + developer payouts
    /admin/home/quotation/invoice/<id>/               printable invoice

Free change requests are costed (the cost is absorbed) but priced at zero and never invoiced.
"""
import json
from datetime import date as dt, timedelta
from decimal import Decimal

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.http import HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse

from .branding import bank_details
from .documents import base_context, invoice_document, parse_points, quotation_document
from .models import ChangeRequest, Invoice, Project, Quotation, Task, Timesheet
from .quotation_calc import _num, _r2
from .templatetags.quote_tags import inr


MODULE_PRESETS = [
    "Requirement Analysis & Planning",
    "UI/UX Design",
    "Frontend Development",
    "Backend Development",
    "Backend / CMS Integration",
    "Backend & API Development",
    "Database Design",
    "Mobile App Development",
    "Payment Gateway Integration",
    "Third-party Integrations",
    "Testing & QA",
    "Deployment & Go-Live",
    "Training & Handover",
    "Project Management",
    "Content Upload & SEO Setup",
]

# Starting points per project type. Hours are a first guess; edit them per project.
PROJECT_TEMPLATES = {
    "WEBSITE": {
        "team": [
            ("Requirement Analysis & Planning", 6), ("UI/UX Design", 24), ("Frontend Development", 48),
            ("Backend / CMS Integration", 24), ("Testing & QA", 10), ("Deployment & Go-Live", 6),
            ("Project Management", 8),
        ],
        "scope": [
            ("Home Page", "", ["Hero banner with call-to-action", "Services / highlights section",
                               "Testimonials & trust badges", "Footer with contact details & social links"]),
            ("About Us", "", ["Company profile, vision & mission", "Team / leadership section"]),
            ("Services / Products", "", ["Service listing with individual detail pages",
                                         "Enquiry call-to-action on every service"]),
            ("Gallery / Portfolio", "", ["Categorised image gallery with lightbox"]),
            ("Contact Us", "", ["Enquiry form with email notification", "Google Map integration",
                                "Click-to-call & WhatsApp button"]),
            ("Admin Panel (CMS)", "", ["Manage pages, banners & content", "View and export enquiries"]),
        ],
        "features": ["SSL secured website (HTTPS)", "SEO optimized page & URL structure",
                     "Fully mobile-responsive design (all breakpoints)", "Google Analytics & Search Console setup",
                     "WhatsApp chat integration"],
    },
    "WEB_APP": {
        "team": [
            ("Requirement Analysis & Planning", 16), ("UI/UX Design", 40), ("Frontend Development", 100),
            ("Backend & API Development", 120), ("Database Design", 16), ("Testing & QA", 40),
            ("Deployment & Go-Live", 12), ("Project Management", 24),
        ],
        "scope": [
            ("User Authentication & Roles", "", ["Login, registration & password reset", "Role-based access control"]),
            ("Dashboard", "", ["Key metrics and summary widgets", "Recent activity"]),
            ("Core Modules", "", ["Module 1 — describe", "Module 2 — describe"]),
            ("Admin Panel", "", ["User management", "Master data & settings"]),
            ("Reports & Exports", "", ["Filterable reports", "Export to Excel / PDF"]),
            ("Notifications", "", ["Email notifications", "In-app alerts"]),
        ],
        "features": ["SSL secured application (HTTPS)", "Responsive layout for desktop, tablet & mobile",
                     "Daily automated database backups", "Audit log of key user actions"],
    },
    "ECOMMERCE": {
        "team": [
            ("Requirement Analysis & Planning", 10), ("UI/UX Design", 40), ("Frontend Development", 80),
            ("Backend Development", 80), ("Payment Gateway Integration", 16), ("Testing & QA", 24),
            ("Deployment & Go-Live", 8), ("Project Management", 16),
        ],
        "scope": [
            ("Storefront & Home Page", "", ["Banners, featured categories & products", "Search with suggestions"]),
            ("Product Catalogue", "", ["Category & filter based listing", "Product detail page with variants & gallery"]),
            ("Cart & Checkout", "", ["Cart with coupon support", "Guest & registered checkout"]),
            ("Customer Accounts", "", ["Order history & tracking", "Address book & wishlist"]),
            ("Order Management (Admin)", "", ["Order processing & status updates", "Inventory & stock alerts",
                                              "Sales reports"]),
            ("Payments & Shipping", "", ["Payment gateway (UPI / cards / net banking)", "Shipping charge rules"]),
        ],
        "features": ["SSL secured store (HTTPS)", "SEO friendly product URLs", "Fully mobile-responsive design",
                     "Order email / SMS notifications"],
    },
    "ERP": {
        "team": [
            ("Requirement Analysis & Planning", 40), ("UI/UX Design", 40), ("Frontend Development", 160),
            ("Backend & API Development", 200), ("Database Design", 30), ("Testing & QA", 60),
            ("Deployment & Go-Live", 16), ("Training & Handover", 16), ("Project Management", 40),
        ],
        "scope": [
            ("Masters & Configuration", "", ["Company, branch & financial year setup", "Customer, vendor & item masters"]),
            ("Sales & Billing", "", ["Quotation, sales order & GST invoice", "Receipts & outstanding tracking"]),
            ("Purchase & Inventory", "", ["Purchase orders & GRN", "Stock ledger, transfers & reorder alerts"]),
            ("Accounts & Finance", "", ["Ledgers, vouchers & day book", "GST reports"]),
            ("HR & Payroll", "", ["Employee records & attendance", "Salary processing & payslips"]),
            ("Reports & Dashboard", "", ["Management dashboard", "Export to Excel / PDF"]),
            ("Users, Roles & Permissions", "", ["Role-based access per module", "Activity log"]),
        ],
        "features": ["Secure cloud deployment with SSL", "Daily automated backups",
                     "Role-based access control", "Responsive interface for desktop & tablet"],
    },
    "MOBILE": {
        "team": [
            ("Requirement Analysis & Planning", 16), ("UI/UX Design", 48), ("Mobile App Development", 160),
            ("Backend & API Development", 100), ("Testing & QA", 40), ("Deployment & Go-Live", 8),
            ("Project Management", 24),
        ],
        "scope": [
            ("Onboarding & Authentication", "", ["Splash & onboarding screens", "OTP / email login"]),
            ("Home & Core Features", "", ["Home screen", "Core feature screens — describe"]),
            ("Profile & Settings", "", ["Profile management", "App settings & preferences"]),
            ("Push Notifications", "", ["Firebase push notifications"]),
            ("Admin Panel", "", ["Web admin to manage users & content", "Reports"]),
            ("Store Publishing", "", ["Google Play Store & Apple App Store submission"]),
        ],
        "features": ["Android & iOS from a single codebase", "Secure API communication (HTTPS)",
                     "Crash reporting & analytics"],
    },
}
PROJECT_TEMPLATES["CUSTOM"] = PROJECT_TEMPLATES["WEB_APP"]
PROJECT_TEMPLATES["OTHER"] = PROJECT_TEMPLATES["WEB_APP"]



# Starting content when a change request is costed.
CR_RESPONSIBILITIES = [
    "Review the changes on the staging / live link and confirm within 3 working days.",
    "Provide any content, images or access details needed for these changes.",
]
CR_PAYMENT_STAGES = [
    {"name": "Full Payment", "description": "payable on completion and delivery of the requested changes", "share": 100},
]


# ── Input cleaning ────────────────────────────────────────────────────────────
def _s(value, limit):
    return str(value if value is not None else "").strip()[:limit]


def _dec(value, hi=9999999999):
    return Decimal(str(_r2(_num(value, hi=hi))))


def _d(x):
    return Decimal(str(_r2(x)))


def _date(value, default=None):
    try:
        return dt.fromisoformat(str(value))
    except (TypeError, ValueError):
        return default


def _json_body(request):
    try:
        data = json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _err(message, status=400):
    return JsonResponse({"success": False, "error": message}, status=status)


def _clean_team(rows):
    out = []
    for r in (rows or [])[:300]:
        if not isinstance(r, dict):
            continue
        row = {
            "module": _s(r.get("module"), 120),
            "member": _s(r.get("member"), 120),
            "hours": _num(r.get("hours"), hi=100000),
            "rate": _num(r.get("rate"), hi=1000000),
        }
        if row["module"] or row["member"] or row["hours"] or row["rate"]:
            out.append(row)
    return out


def _clean_other(rows):
    out = []
    for r in (rows or [])[:100]:
        if not isinstance(r, dict):
            continue
        row = {
            "item": _s(r.get("item"), 150),
            "amount": _num(r.get("amount")),
            "show": bool(r.get("show", True)),
        }
        if row["item"] or row["amount"]:
            out.append(row)
    return out


def _clean_lines(items, limit=200, length=500):
    if isinstance(items, str):
        items = items.splitlines()
    out = []
    for item in (items or [])[:limit]:
        s = _s(item, length)
        if s:
            out.append(s)
    return out


def _clean_scope(sections):
    out = []
    for sec in (sections or [])[:60]:
        if not isinstance(sec, dict):
            continue
        row = {
            "title": _s(sec.get("title"), 200),
            "description": _s(sec.get("description"), 2000),
            "items": _clean_lines(sec.get("items"), limit=80),
        }
        if row["title"] or row["description"] or row["items"]:
            out.append(row)
    return out


def _clean_terms(terms):
    out = []
    for t in (terms or [])[:40]:
        if not isinstance(t, dict):
            continue
        row = {"heading": _s(t.get("heading"), 120), "content": _s(t.get("content"), 2000)}
        if row["heading"] or row["content"]:
            out.append(row)
    return out


def _clean_stages(rows):
    out = []
    for r in (rows or [])[:12]:
        if not isinstance(r, dict):
            continue
        row = {
            "name": _s(r.get("name"), 80),
            "description": _s(r.get("description"), 300),
            "share": _r2(_num(r.get("share"), hi=100)),
        }
        if row["name"] or row["description"] or row["share"]:
            out.append(row)
    return out


def _clean_notes(notes):
    out = {}
    if isinstance(notes, dict):
        for key, value in list(notes.items())[:80]:
            key, value = _s(key, 200), _s(value, 2000)
            if key and value:
                out[key] = value
    return out


# ── Serialisers ──────────────────────────────────────────────────────────────
def _quote_to_dict(q):
    cr = q.change_request if q.change_request_id else None
    return {
        "id": q.pk,
        "kind": q.kind,
        "change_request_id": q.change_request_id,
        "billing_type": cr.billing_type if cr else "CHARGEABLE",
        "billing_note": cr.billing_note if cr else "",
        "quote_ref": q.quote_ref,
        "ref": q.ref,
        "client_name": q.client_name,
        "client_contact": q.client_contact,
        "client_email": q.client_email,
        "client_phone": q.client_phone,
        "client_address": q.client_address,
        "project_title": q.project_title,
        "project_type": q.project_type,
        "custom_project_type": q.custom_project_type,
        "project_id": q.project_id,
        "quote_date": q.quote_date.isoformat() if q.quote_date else dt.today().isoformat(),
        "validity_days": q.validity_days,
        "status": q.status,
        "prepared_by": q.prepared_by,
        "team_lines": q.team_lines or [],
        "other_costs": q.other_costs or [],
        "contingency_pct": float(q.contingency_pct),
        "profit_pct": float(q.profit_pct),
        "discount_amount": float(q.discount_amount),
        "gst_pct": float(q.gst_pct),
        "round_to": q.round_to,
        "internal_notes": q.internal_notes,
        "document_title": q.document_title,
        "service_type": q.service_type,
        "overview": q.overview,
        "scope_sections": q.scope_sections or [],
        "technical_features": q.technical_features,
        "additional_features": q.additional_features or [],
        "client_responsibilities": q.client_responsibilities or [],
        "summary_single": q.summary_single,
        "summary_title": q.summary_title,
        "summary_description": q.summary_description,
        "price_notes": q.price_notes if isinstance(q.price_notes, dict) else {},
        "commercial_note": q.commercial_note,
        "payment_stages": q.payment_stages or [],
        "payment_note": q.payment_note,
        "terms": q.terms or [],
        "amc_line": q.amc_line,
        "closing_note": q.closing_note,
    }


def _cr_prefill(cr):
    """Starting values for a quotation that costs change request `cr`."""
    changes = parse_points(cr.description) or ([cr.description.strip()] if cr.description.strip() else [])
    details = parse_points(cr.technical_scope)
    scope = [{"title": text[:200], "description": details[i][:2000] if i < len(details) else "", "items": []}
             for i, text in enumerate(changes[:60])]
    target = cr.target_completion_date.strftime("%d/%m/%Y") if cr.target_completion_date else None
    n = len(scope)
    return {
        "kind": "CHANGE_REQUEST",
        "change_request_id": cr.pk,
        "billing_type": cr.billing_type,
        "billing_note": cr.billing_note,
        "client_name": cr.client_name,
        "client_email": cr.client_email,
        "client_contact": cr.requested_by_contact,
        "project_id": cr.project_id,
        "project_title": f"{cr.project.name} — {cr.ref}",
        "project_type": "CUSTOM",
        "validity_days": 15,
        "contingency_pct": 0.0,
        "team_lines": [{"module": "Change Implementation", "member": cr.assigned_developer,
                        "hours": float(cr.estimated_hours or 0) or "", "rate": None}],
        "other_costs": [],
        "scope_sections": scope,
        "technical_features": "",
        "additional_features": [],
        "client_responsibilities": list(CR_RESPONSIBILITIES),
        "summary_single": True,
        "summary_title": cr.display_title,
        "summary_description": (f"Implementation, testing and deployment of the {n} requested change"
                                f"{'' if n == 1 else 's'} listed in section 2." if n else ""),
        "payment_stages": [dict(s) for s in CR_PAYMENT_STAGES],
        "terms": [
            {"heading": "Timeline",
             "content": f"The changes will be delivered by {target}." if target
             else "The delivery date will be confirmed on approval."},
            {"heading": "Scope",
             "content": "Any change outside the points listed in this quotation will be handled as a new change request."},
            {"heading": "Quote Validity", "content": "This quotation is valid for 15 days from the date of issue."},
        ],
        "amc_line": "",
    }


def _invoice_to_dict(inv):
    return {
        "id": inv.pk,
        "number": inv.number,
        "title": inv.title,
        "stage_index": inv.stage_index,
        "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else "",
        "due_date": inv.due_date.isoformat() if inv.due_date else "",
        "total": float(inv.total),
        "status": inv.status,
        "status_label": inv.get_status_display(),
        "paid_on": inv.paid_on.isoformat() if inv.paid_on else "",
        "payment_ref": inv.payment_ref,
        "overdue": bool(inv.status == "UNPAID" and inv.due_date and inv.due_date < dt.today()),
        "print_url": reverse("admin:quotation_invoice_print", args=[inv.pk]),
        "status_url": reverse("admin:quotation_invoice_status", args=[inv.pk]),
        "delete_url": reverse("admin:quotation_invoice_delete", args=[inv.pk]),
    }


def _billing_state(q):
    """Payment stages of a saved quotation with the invoice raised for each, plus totals."""
    c = q.calculate()
    invoices = list(q.invoices.all().order_by("invoice_date", "id"))
    active = [i for i in invoices if i.status != "CANCELLED"]
    invoiced = _r2(sum(float(i.total) for i in active))
    paid = _r2(sum(float(i.total) for i in active if i.status == "PAID"))
    stages = []
    for idx, st in enumerate(c["schedule"]):
        inv = next((i for i in active if i.stage_index == idx), None)
        stages.append({**st, "index": idx, "invoice": _invoice_to_dict(inv) if inv else None})
    return {
        "free": c["free"],
        "status": q.status,
        "grand_total": c["grand_total"],
        "invoiced": invoiced,
        "paid": paid,
        "outstanding": _r2(invoiced - paid),
        "remaining": _r2(c["grand_total"] - invoiced),
        "share_total": c["schedule_share"],
        "stages": stages,
        "invoices": [_invoice_to_dict(i) for i in invoices],
        "create_url": reverse("admin:quotation_invoice_create", args=[q.pk]),
    }


@admin.register(Quotation)
class QuotationAdmin(admin.ModelAdmin):
    list_display = ("__str__", "kind", "project_type", "status", "grand_total", "quote_date")
    list_filter = ("kind", "status", "project_type")
    search_fields = ("client_name", "project_title", "quote_ref")

    def get_urls(self):
        wrap = self.admin_site.admin_view
        custom = [
            path("builder/", wrap(self.builder_list), name="quotation_builder"),
            path("builder/new/", wrap(self.builder_edit), name="quotation_builder_new"),
            path("builder/<int:pk>/", wrap(self.builder_edit), name="quotation_builder_edit"),
            path("builder/api/save/", wrap(self.api_save), name="quotation_builder_save"),
            path("builder/api/<int:pk>/delete/", wrap(self.api_delete), name="quotation_builder_delete"),
            path("builder/api/<int:pk>/duplicate/", wrap(self.api_duplicate), name="quotation_builder_duplicate"),
            path("builder/api/<int:pk>/invoice/", wrap(self.api_invoice_create), name="quotation_invoice_create"),
            path("builder/api/invoice/<int:pk>/status/", wrap(self.api_invoice_status), name="quotation_invoice_status"),
            path("builder/api/invoice/<int:pk>/delete/", wrap(self.api_invoice_delete), name="quotation_invoice_delete"),
            path("<int:pk>/quotation/", wrap(self.print_quotation), name="quotation_print"),
            path("<int:pk>/cost-sheet/", wrap(self.print_cost_sheet), name="quotation_cost_sheet"),
            path("invoice/<int:pk>/", wrap(self.print_invoice), name="quotation_invoice_print"),
        ]
        return custom + super().get_urls()

    # The custom screen replaces the default list / add / change forms, so the
    # sidebar "Quotations & Estimates" link and its "+ Add" open the estimator.
    def changelist_view(self, request, extra_context=None):
        return HttpResponseRedirect(reverse("admin:quotation_builder"))

    def add_view(self, request, form_url="", extra_context=None):
        return HttpResponseRedirect(reverse("admin:quotation_builder_new"))

    def change_view(self, request, object_id, form_url="", extra_context=None):
        try:
            pk = int(object_id)
        except (TypeError, ValueError):
            return HttpResponseRedirect(reverse("admin:quotation_builder"))
        return HttpResponseRedirect(reverse("admin:quotation_builder_edit", args=[pk]))

    # ── Screens ───────────────────────────────────────────────────────────────
    def builder_list(self, request):
        if not self.has_view_permission(request):
            raise PermissionDenied
        quotes = list(Quotation.objects.select_related("project", "change_request__project")
                      .prefetch_related("invoices"))
        project_quotes = [q for q in quotes if not q.is_change_request]

        quotes_by_cr = {}
        for q in quotes:
            if q.is_change_request and q.change_request_id:
                quotes_by_cr.setdefault(q.change_request_id, []).append(q)
        cr_rows = []
        for cr in ChangeRequest.objects.select_related("project").order_by("-request_date", "-id"):
            linked = sorted(quotes_by_cr.get(cr.pk, []), key=lambda q: (q.quote_date, q.pk), reverse=True)
            current = next((q for q in linked if q.status != "REJECTED"), None)
            invoices = [i for q in linked for i in q.invoices.all() if i.status != "CANCELLED"]
            cr_rows.append({
                "cr": cr,
                "quote": current,
                "quotes": linked,
                "invoiced": sum(float(i.total) for i in invoices),
                "paid": sum(float(i.total) for i in invoices if i.status == "PAID"),
            })

        invoices = list(Invoice.objects.select_related("quotation__change_request").order_by("-invoice_date", "-id"))
        from .models import ProjectDocument
        documents = list(ProjectDocument.objects.select_related("project").defer("extracted_text"))
        today = dt.today()
        chargeable = [q for q in quotes if not q.is_free]
        open_quotes = [q for q in chargeable if q.status in ("DRAFT", "SENT")]
        accepted = [q for q in chargeable if q.status == "ACCEPTED"]
        decided = [q for q in chargeable if q.status in ("ACCEPTED", "REJECTED")]
        priced = [q for q in chargeable if q.grand_total]
        unpaid = [i for i in invoices if i.status == "UNPAID"]
        free_quotes = [q for q in quotes if q.is_free]

        def total(rows, field):
            return sum((getattr(r, field) or 0) for r in rows)

        tab = request.GET.get("tab")
        context = {
            **self.admin_site.each_context(request),
            **base_context(),
            "title": "Quotation & Estimation",
            "quotes": project_quotes,
            "cr_rows": cr_rows,
            "invoices": invoices,
            "today": today,
            "tab": tab if tab in ("project", "cr", "invoices", "docs") else "project",
            "documents": documents,
            "can_upload": request.user.has_perm("home.add_projectdocument"),
            "stats": {
                "count": len(quotes),
                "pipeline_value": total(open_quotes, "grand_total"),
                "pipeline_count": len(open_quotes),
                "accepted_value": total(accepted, "grand_total"),
                "accepted_profit": total(accepted, "profit_amount"),
                "accepted_count": len(accepted),
                "win_rate": round(len(accepted) / len(decided) * 100) if decided else None,
                "avg_margin": round(sum(float(q.margin_on_price) for q in priced) / len(priced), 1) if priced else 0,
                "outstanding": total(unpaid, "total"),
                "outstanding_count": len(unpaid),
                "overdue_count": len([i for i in unpaid if i.due_date and i.due_date < today]),
                "collected": total([i for i in invoices if i.status == "PAID"], "total"),
                "free_count": len([r for r in cr_rows if r["cr"].is_free]),
                "free_cost": total(free_quotes, "total_cost"),
            },
            "can_add": self.has_add_permission(request),
            "can_change": self.has_change_permission(request),
            "can_delete": self.has_delete_permission(request),
        }
        return TemplateResponse(request, "admin/home/quotation/builder_list.html", context)

    def builder_edit(self, request, pk=None):
        quote = None
        cr = None
        if pk is not None:
            if not self.has_view_permission(request):
                raise PermissionDenied
            quote = get_object_or_404(Quotation.objects.select_related("change_request__project"), pk=pk)
            initial = _quote_to_dict(quote)
            cr = quote.change_request
        else:
            if not self.has_add_permission(request):
                raise PermissionDenied
            initial = _quote_to_dict(Quotation())
            initial["amc_line"] = "8000 (CLOUD + SSL) + 4000 (SUPPORT) = 12,000 INR/YR"
            cr_id = request.GET.get("change_request")
            project_id = request.GET.get("project")
            if cr_id and str(cr_id).isdigit():
                cr = ChangeRequest.objects.select_related("project").filter(pk=int(cr_id)).first()
                if cr:
                    existing = cr.quotations.order_by("-quote_date", "-id").first()
                    if existing and request.GET.get("new") != "1":
                        return HttpResponseRedirect(reverse("admin:quotation_builder_edit", args=[existing.pk]))
                    initial.update(_cr_prefill(cr))
            elif project_id and str(project_id).isdigit():
                p = Project.objects.filter(pk=int(project_id)).first()
                if p:
                    initial["project_id"] = p.pk
                    initial["project_title"] = p.name

        names = set(Timesheet.objects.values_list("employee_name", flat=True).distinct())
        names |= set(Task.objects.values_list("assigned_to", flat=True).distinct())
        templates = {
            key: {
                "team": [{"module": m, "hours": h} for m, h in t["team"]],
                "scope": [{"title": a, "description": b, "items": c} for a, b, c in t["scope"]],
                "features": t["features"],
            }
            for key, t in PROJECT_TEMPLATES.items()
        }
        change_requests = [
            {"id": r.pk, "label": f"{r.ref} · {r.project.name} · {r.title}"[:140], "billing_type": r.billing_type,
             "billing_note": r.billing_note}
            for r in ChangeRequest.objects.select_related("project").order_by("-request_date", "-id")[:500]
        ]
        if cr and not any(r["id"] == cr.pk for r in change_requests):
            change_requests.insert(0, {"id": cr.pk, "label": f"{cr.ref} · {cr.project.name} · {cr.display_title}"[:140],
                                       "billing_type": cr.billing_type, "billing_note": cr.billing_note})
        context = {
            **self.admin_site.each_context(request),
            **base_context(),
            "title": quote.ref if quote else ("Cost change request" if cr else "New Estimate"),
            "quote": quote,
            "initial": initial,
            "templates": templates,
            "project_types": Quotation.PROJECT_TYPE_CHOICES,
            "statuses": Quotation.STATUS_CHOICES,
            "round_choices": Quotation.ROUND_CHOICES,
            "projects": Project.objects.order_by("name").values("id", "name"),
            "change_requests": change_requests,
            "billing": _billing_state(quote) if quote else None,
            "member_names": sorted(n for n in names if n and n.strip()),
            "module_presets": MODULE_PRESETS,
            "can_save": self.has_change_permission(request) if quote else self.has_add_permission(request),
            "can_invoice": self.has_change_permission(request),
            "can_delete": self.has_delete_permission(request),
            "can_change_cr": request.user.has_perm("home.change_changerequest"),
        }
        return TemplateResponse(request, "admin/home/quotation/builder_edit.html", context)

    # ── JSON APIs ─────────────────────────────────────────────────────────────
    def api_save(self, request):
        if request.method != "POST":
            return _err("POST required.", 405)
        data = _json_body(request)
        if data is None:
            return _err("Invalid data sent.")

        pk = data.get("id")
        if pk:
            if not self.has_change_permission(request):
                return _err("You do not have permission to edit quotations.", 403)
            q = Quotation.objects.select_related("change_request").filter(pk=pk).first()
            if not q:
                return _err("Quotation not found.", 404)
        else:
            if not self.has_add_permission(request):
                return _err("You do not have permission to add quotations.", 403)
            q = Quotation()

        client_name = _s(data.get("client_name"), 200)
        if not client_name:
            return _err("Client / company name is required.")

        quote_ref = _s(data.get("quote_ref"), 60)
        if quote_ref and Quotation.objects.filter(quote_ref=quote_ref).exclude(pk=q.pk).exists():
            return _err(f"Quote reference {quote_ref} is already used by another quotation.")

        # Project quotation, or the costing of a change request.
        kind = data.get("kind") if data.get("kind") in {k for k, _ in Quotation.KIND_CHOICES} else "PROJECT"
        cr = None
        if kind == "CHANGE_REQUEST":
            cr_id = data.get("change_request_id")
            if str(cr_id or "").isdigit():
                cr = ChangeRequest.objects.select_related("project").filter(pk=int(cr_id)).first()
            if not cr:
                return _err("Choose the change request this quotation is for.")
        cr_changed = False
        billing = data.get("billing_type")
        if cr and billing in {k for k, _ in ChangeRequest.BILLING_CHOICES}:
            note = _s(data.get("billing_note"), 255)
            if billing != cr.billing_type or note != cr.billing_note:
                if not request.user.has_perm("home.change_changerequest"):
                    return _err("You do not have permission to change the billing of change requests.", 403)
                if billing == "FREE" and Invoice.objects.filter(
                        quotation__change_request=cr).exclude(status="CANCELLED").exists():
                    return _err(f"{cr.ref} already has invoices. Cancel them before making the change request free.")
                cr.billing_type, cr.billing_note = billing, note
                cr_changed = True

        valid_types = {k for k, _ in Quotation.PROJECT_TYPE_CHOICES}
        valid_status = {k for k, _ in Quotation.STATUS_CHOICES}
        valid_round = {k for k, _ in Quotation.ROUND_CHOICES}

        q.kind = kind
        q.change_request = cr
        q.client_name = client_name
        q.quote_ref = quote_ref
        q.client_contact = _s(data.get("client_contact"), 150)
        q.client_email = _s(data.get("client_email"), 150)
        q.client_phone = _s(data.get("client_phone"), 40)
        q.client_address = _s(data.get("client_address"), 1000)
        q.project_title = _s(data.get("project_title"), 200)
        q.project_type = data.get("project_type") if data.get("project_type") in valid_types else "WEBSITE"
        q.custom_project_type = _s(data.get("custom_project_type"), 120)
        q.status = data.get("status") if data.get("status") in valid_status else "DRAFT"
        q.prepared_by = _s(data.get("prepared_by"), 150) or "Tresvance Softwares"
        q.validity_days = int(_num(data.get("validity_days"), default=30, hi=3650))
        q.quote_date = _date(data.get("quote_date"), q.quote_date or dt.today())

        project_id = data.get("project_id")
        q.project = Project.objects.filter(pk=project_id).first() if str(project_id or "").isdigit() else None
        if cr and not q.project:
            q.project = cr.project

        q.team_lines = _clean_team(data.get("team_lines"))
        q.other_costs = _clean_other(data.get("other_costs"))
        q.contingency_pct = _dec(data.get("contingency_pct"), hi=1000)
        q.profit_pct = _dec(data.get("profit_pct"), hi=1000)
        q.discount_amount = _dec(data.get("discount_amount"))
        q.gst_pct = _dec(data.get("gst_pct"), hi=100)
        rt = int(_num(data.get("round_to")))
        q.round_to = rt if rt in valid_round else 0
        q.internal_notes = _s(data.get("internal_notes"), 5000)

        q.document_title = _s(data.get("document_title"), 200)
        q.service_type = _s(data.get("service_type"), 150)
        q.overview = _s(data.get("overview"), 5000)
        q.scope_sections = _clean_scope(data.get("scope_sections"))
        q.technical_features = _s(data.get("technical_features"), 5000)
        q.additional_features = _clean_lines(data.get("additional_features"))
        q.client_responsibilities = _clean_lines(data.get("client_responsibilities"), limit=40)
        q.summary_single = bool(data.get("summary_single"))
        q.summary_title = _s(data.get("summary_title"), 200)
        q.summary_description = _s(data.get("summary_description"), 3000)
        q.price_notes = _clean_notes(data.get("price_notes"))
        q.commercial_note = _s(data.get("commercial_note"), 500)
        q.payment_stages = _clean_stages(data.get("payment_stages"))
        q.payment_note = _s(data.get("payment_note"), 500)
        q.terms = _clean_terms(data.get("terms"))
        q.amc_line = _s(data.get("amc_line"), 255)
        q.closing_note = _s(data.get("closing_note"), 500)

        is_new = q.pk is None
        with transaction.atomic():
            if cr_changed:
                cr.save()
            q.save()
        return JsonResponse({
            "success": True,
            "id": q.pk,
            "ref": q.ref,
            "quote_ref": q.quote_ref,
            "message": f"{'Created' if is_new else 'Saved'} {q.ref}",
            "edit_url": reverse("admin:quotation_builder_edit", args=[q.pk]),
            "quotation_url": reverse("admin:quotation_print", args=[q.pk]),
            "cost_sheet_url": reverse("admin:quotation_cost_sheet", args=[q.pk]),
            "billing": _billing_state(q),
        })

    def api_delete(self, request, pk):
        if request.method != "POST":
            return _err("POST required.", 405)
        if not self.has_delete_permission(request):
            return _err("You do not have permission to delete quotations.", 403)
        q = Quotation.objects.filter(pk=pk).first()
        if not q:
            return _err("Quotation not found.", 404)
        ref = q.ref
        try:
            q.delete()
        except ProtectedError:
            return _err(f"{ref} has invoices. Cancel and delete its invoices first.")
        return JsonResponse({"success": True, "message": f"Deleted {ref}"})

    def api_duplicate(self, request, pk):
        if request.method != "POST":
            return _err("POST required.", 405)
        if not self.has_add_permission(request):
            return _err("You do not have permission to add quotations.", 403)
        q = Quotation.objects.filter(pk=pk).first()
        if not q:
            return _err("Quotation not found.", 404)
        q.pk = None
        q.id = None
        q.quote_ref = ""
        q.status = "DRAFT"
        q.quote_date = dt.today()
        q.save()
        return JsonResponse({"success": True, "id": q.pk,
                             "edit_url": reverse("admin:quotation_builder_edit", args=[q.pk])})

    # ── Invoices ──────────────────────────────────────────────────────────────
    def api_invoice_create(self, request, pk):
        if request.method != "POST":
            return _err("POST required.", 405)
        if not self.has_change_permission(request):
            return _err("You do not have permission to raise invoices.", 403)
        q = Quotation.objects.select_related("change_request").filter(pk=pk).first()
        if not q:
            return _err("Quotation not found.", 404)
        data = _json_body(request)
        if data is None:
            return _err("Invalid data sent.")
        if q.is_free:
            return _err("This is a free change request. Free change requests are not invoiced.")
        if q.status == "REJECTED":
            return _err("This quotation is marked as rejected. Change its status before invoicing.")
        c = q.calculate()
        grand = c["grand_total"]
        if grand <= 0:
            return _err("The quotation total is zero, so there is nothing to invoice.")

        active = list(q.invoices.exclude(status="CANCELLED"))
        invoiced = _r2(sum(float(i.total) for i in active))
        stage = data.get("stage")
        if stage in (None, "", "balance"):
            amount = _r2(grand - invoiced)
            if amount <= 0:
                return _err("The full quotation amount has already been invoiced.")
            taxable = _r2(amount * c["taxable"] / grand)
            title = "Balance payment" if active else "Full payment"
            stage_index = None
        else:
            try:
                idx = int(stage)
            except (TypeError, ValueError):
                return _err("Unknown payment stage.")
            if not 0 <= idx < len(c["schedule"]):
                return _err("Unknown payment stage.")
            st = c["schedule"][idx]
            done = next((i for i in active if i.stage_index == idx), None)
            if done:
                return _err(f"{st['name']} is already invoiced ({done.number}).")
            amount, taxable = st["amount"], st["taxable"]
            title = f"{st['name']} ({st['share']:g}%)"
            stage_index = idx
        if amount <= 0:
            return _err("This payment stage has no amount to invoice.")
        if _r2(invoiced + amount) > grand + 0.001:
            return _err(f"This invoice would take the invoiced total above the quotation total of Rs. {inr(grand)}.")

        invoice_date = _date(data.get("invoice_date"), dt.today())
        due_days = int(_num(data.get("due_days"), default=7, hi=365))
        cr = q.change_request if q.is_change_request else None
        subject = f"Change request {cr.ref} — {cr.display_title}" if cr else (q.project_title or q.project_type_label)
        gst = _r2(amount - taxable)
        fields = dict(
            quotation=q, stage_index=stage_index, title=title,
            invoice_date=invoice_date, due_date=invoice_date + timedelta(days=due_days),
            client_name=q.client_name, client_contact=q.client_contact, client_email=q.client_email,
            client_phone=q.client_phone, client_address=q.client_address,
            lines=[{"description": f"{subject} — {title}",
                    "detail": f"As per quotation {q.ref} dated {q.quote_date.strftime('%d/%m/%Y')}",
                    "amount": taxable}],
            subtotal=_d(taxable), gst_pct=q.gst_pct if gst else Decimal("0"), gst_amount=_d(gst), total=_d(amount),
        )
        with transaction.atomic():
            for attempt in range(3):
                try:
                    with transaction.atomic():
                        inv = Invoice.objects.create(number=Invoice.next_number(), **fields)
                    break
                except IntegrityError:
                    if attempt == 2:
                        raise
            accepted_now = q.status in ("DRAFT", "SENT")
            if accepted_now:
                q.status = "ACCEPTED"
                q.save()
        message = f"Created invoice {inv.number}" + (" and marked the quotation as accepted" if accepted_now else "")
        return JsonResponse({"success": True, "message": message, "invoice": _invoice_to_dict(inv),
                             "billing": _billing_state(q)})

    def api_invoice_status(self, request, pk):
        if request.method != "POST":
            return _err("POST required.", 405)
        if not self.has_change_permission(request):
            return _err("You do not have permission to update invoices.", 403)
        inv = Invoice.objects.select_related("quotation").filter(pk=pk).first()
        if not inv:
            return _err("Invoice not found.", 404)
        data = _json_body(request)
        if data is None:
            return _err("Invalid data sent.")
        status = data.get("status")
        if status not in {k for k, _ in Invoice.STATUS_CHOICES}:
            return _err("Unknown status.")
        if inv.status == "CANCELLED" and status != "CANCELLED":
            return _err("A cancelled invoice cannot be reopened. Raise a new invoice instead.")
        if status == "PAID":
            inv.paid_on = _date(data.get("paid_on"), dt.today())
            inv.payment_ref = _s(data.get("payment_ref"), 120)
        elif status == "UNPAID":
            inv.paid_on = None
            inv.payment_ref = ""
        inv.status = status
        inv.save()
        return JsonResponse({"success": True, "message": f"{inv.number}: {inv.get_status_display()}",
                             "invoice": _invoice_to_dict(inv), "billing": _billing_state(inv.quotation)})

    def api_invoice_delete(self, request, pk):
        if request.method != "POST":
            return _err("POST required.", 405)
        if not self.has_delete_permission(request):
            return _err("You do not have permission to delete invoices.", 403)
        inv = Invoice.objects.select_related("quotation").filter(pk=pk).first()
        if not inv:
            return _err("Invoice not found.", 404)
        if inv.status != "CANCELLED":
            return _err("Only cancelled invoices can be deleted. Cancel it first.")
        q, number = inv.quotation, inv.number
        inv.delete()
        return JsonResponse({"success": True, "message": f"Deleted {number}", "billing": _billing_state(q)})

    # ── Printable documents ──────────────────────────────────────────────────
    def _doc_context(self, request, q, footer_line=""):
        c = q.calculate()
        return {**self.admin_site.each_context(request), **base_context(footer_line), "q": q, "c": c,
                "bank_rows": bank_details(),
                "valid_until": q.quote_date + timedelta(days=q.validity_days or 0)}

    def print_quotation(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        q = get_object_or_404(Quotation.objects.select_related("project", "change_request__project"), pk=pk)
        ctx = self._doc_context(request, q)
        ctx["doc"] = quotation_document(q, ctx["c"])
        ctx["footer_line"] = ctx["doc"]["footer_line"]
        return TemplateResponse(request, "admin/home/quotation/quotation_print.html", ctx)

    def print_cost_sheet(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        q = get_object_or_404(Quotation.objects.select_related("project", "change_request"), pk=pk)
        ctx = self._doc_context(request, q, f"{q.client_name.upper()} COST SHEET {q.ref} | INTERNAL | CONFIDENTIAL")
        return TemplateResponse(request, "admin/home/quotation/cost_sheet.html", ctx)

    def print_invoice(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        inv = get_object_or_404(Invoice.objects.select_related("quotation__change_request"), pk=pk)
        ctx = {**self.admin_site.each_context(request), **invoice_document(inv)}
        return TemplateResponse(request, "admin/home/reports/invoice.html", ctx)
