"""Admin: tasks with assigned developers, developers, and task timesheets.

Create a task, add developers in its "Developers" table and save: each developer
is emailed a personal link to the task, where they log their hours (work_views).
"""
from datetime import date

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, DecimalField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join

from . import work
from .documents import base_context
from .models import Developer, Project, Task, TaskAssignment, TaskWorkLog

EMAIL_NOT_SET_UP = ("Email isn't set up on the server yet, so no email was sent. Copy each developer's link "
                    "from the task's Developers table, or add the SMTP settings to backend/project_tracker/.env "
                    "(see .env.example) and use \"Email link\".")


def _hours_sum(queryset_filter):
    """Subquery: total TaskWorkLog hours matching queryset_filter (uses OuterRef)."""
    sub = (TaskWorkLog.objects.filter(**queryset_filter).order_by().values(next(iter(queryset_filter)))
           .annotate(total=Sum("hours")).values("total")[:1])
    return Coalesce(Subquery(sub), Value(0), output_field=DecimalField(max_digits=10, decimal_places=2))


def _time_range(entry):
    if entry.start_time is None or entry.end_time is None:
        return "—"
    return f"{entry.start_time:%H:%M}–{entry.end_time:%H:%M}"


def _local(dt_value, fmt="%d %b %Y, %H:%M"):
    return timezone.localtime(dt_value, work.work_tz()).strftime(fmt) if dt_value else ""


# ── Tasks ─────────────────────────────────────────────────────────────────────
class TaskAdminForm(forms.ModelForm):
    checklist_text = forms.CharField(
        label="Checklist", required=False, widget=forms.Textarea(attrs={"rows": 5, "cols": 80}),
        help_text="One item per line. Developers can tick items off on their task page.",
    )
    notify_developers = forms.BooleanField(
        label="Email the task link to newly added developers when I save", required=False, initial=True,
    )

    class Meta:
        model = Task
        fields = ["project", "name", "milestone", "priority", "status", "due_date", "estimated_hours",
                  "description", "assigned_by"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["checklist_text"].initial = "\n".join(i["text"] for i in work.checklist_items(self.instance))

    def clean_checklist_text(self):
        lines = (line.strip() for line in self.cleaned_data.get("checklist_text", "").splitlines())
        return [line[:300] for line in lines if line]

    def save(self, commit=True):
        task = super().save(commit=False)
        ticked = {i["text"]: i["checked"] for i in work.checklist_items(task)}  # keep ticks on unchanged items
        task.checklist = [{"text": text, "checked": ticked.get(text, False)}
                          for text in self.cleaned_data.get("checklist_text", [])]
        if commit:
            task.save()
        return task


class TaskAssignmentInline(admin.TabularInline):
    model = TaskAssignment
    extra = 1
    fields = ("developer", "is_active", "email_status", "link_tools")
    readonly_fields = ("email_status", "link_tools")
    verbose_name = "Developer"
    verbose_name_plural = "Developers — each gets a personal link to this task by email"

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        field = super().formfield_for_foreignkey(db_field, request, **kwargs)
        if db_field.name == "developer":
            field.queryset = Developer.objects.order_by("-is_active", "name")
            field.label_from_instance = (
                lambda d: f"{d.name} — {d.email}" if d.is_active else f"{d.name} (inactive)")
        return field

    @admin.display(description="Email")
    def email_status(self, obj):
        if not obj.pk:
            return "—"
        if obj.email_error:
            return format_html('<span style="color:#f85149" title="{}">Failed: {}</span>', obj.email_error,
                               obj.email_error[:80])
        if not obj.email_sent_at:
            return format_html('<span style="color:#8b949e">Not sent</span>')
        opened = (f" · opened {_local(obj.last_opened_at, '%d %b %H:%M')}" if obj.last_opened_at
                  else " · not opened yet")
        times = f" ({obj.email_count}×)" if obj.email_count > 1 else ""
        return format_html('<span style="color:#3fb950">Sent {}{}</span><span style="color:#8b949e">{}</span>',
                           _local(obj.email_sent_at, "%d %b %H:%M"), times, opened)

    @admin.display(description="Task link")
    def link_tools(self, obj):
        if not obj.pk:
            return "Saved first, then emailed"
        return format_html(
            '<span class="tv-link"><input type="text" readonly value="{}" onclick="this.select()">'
            '<button type="button" class="button" onclick="tvCopy(this)">Copy</button>'
            '<button type="button" class="button" onclick="tvPost(\'{}\')">Email link</button></span>',
            work.task_link(obj), reverse("admin:home_task_assignment_email", args=[obj.pk]),
        )


class TaskWorkLogInline(admin.TabularInline):
    model = TaskWorkLog
    extra = 0
    max_num = 0
    can_delete = False
    show_change_link = True
    fields = ("work_date", "developer", "time_range", "hours", "description")
    readonly_fields = fields
    ordering = ("-work_date", "-start_time")
    verbose_name = "Timesheet entry"
    verbose_name_plural = "Timesheet entries for this task"

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description="Time")
    def time_range(self, obj):
        return _time_range(obj)


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    form = TaskAdminForm
    change_form_template = "admin/home/task/change_form.html"
    inlines = [TaskAssignmentInline, TaskWorkLogInline]
    list_display = ("name", "project", "developers_display", "priority", "status", "due_date", "hours_display")
    list_filter = ("status", "priority", "project", "assignments__developer")
    search_fields = ("name", "description", "assigned_to", "project__name", "assignments__developer__name")
    list_select_related = ("project",)
    readonly_fields = ("hours_summary", "activity_display", "change_request_link")
    actions = ["email_task_links"]

    def get_inlines(self, request, obj):
        # Timesheet entries only exist once the task does.
        return self.inlines if obj is not None else [TaskAssignmentInline]

    def get_fieldsets(self, request, obj=None):
        fieldsets = [
            (None, {"fields": ("project", "name", "milestone", ("priority", "status"),
                               ("due_date", "estimated_hours"))}),
            ("Details", {"fields": ("description", "checklist_text")}),
            ("Assignment", {
                "fields": ("assigned_by", "notify_developers"),
                "description": "Add developers in the Developers table below. When you save, each new "
                               "developer is emailed a personal link to log time on this task.",
            }),
        ]
        if obj is not None and obj.change_request_id:
            fieldsets[0][1]["fields"] = ("change_request_link",) + fieldsets[0][1]["fields"]
        if obj is not None:
            fieldsets.append(("Hours & activity", {"fields": ("hours_summary", "activity_display")}))
        return fieldsets

    def get_queryset(self, request):
        return (super().get_queryset(request)
                .annotate(logged=_hours_sum({"task": OuterRef("pk")}))
                .prefetch_related("assignments__developer"))

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        extra_context = {**(extra_context or {}), "email_ready": work.email_configured()}
        return super().changeform_view(request, object_id, form_url, extra_context)

    def get_urls(self):
        custom = [path("assignment/<int:pk>/email/", self.admin_site.admin_view(self.email_assignment_view),
                       name="home_task_assignment_email")]
        return custom + super().get_urls()

    # ── list columns ──
    @admin.display(description="Developers")
    def developers_display(self, obj):
        rows = []
        for a in obj.assignments.all():
            if not a.is_active:
                colour, mark, note = "#6e7681", "–", "link switched off"
            elif a.email_error:
                colour, mark, note = "#f85149", "!", "email failed"
            elif a.email_sent_at:
                colour, mark, note = "#3fb950", "✓", f"emailed {_local(a.email_sent_at, '%d %b')}"
            else:
                colour, mark, note = "#8b949e", "•", "not emailed"
            rows.append((colour, note, mark, a.developer.name))
        if not rows:
            return obj.assigned_to or "—"
        return format_html_join(", ", '<span style="color:{}" title="{}">{} {}</span>', rows)

    @admin.display(description="Logged / est.", ordering="logged")
    def hours_display(self, obj):
        logged, estimate = float(obj.logged or 0), float(obj.estimated_hours or 0)
        text = f"{work.fmt_hours(logged)} / {work.fmt_hours(estimate)} h" if estimate else f"{work.fmt_hours(logged)} h"
        colour = "#d29922" if estimate and logged > estimate else "inherit"
        return format_html('<span style="color:{};white-space:nowrap">{}</span>', colour, text)

    # ── change form panels ──
    @admin.display(description="From change request")
    def change_request_link(self, obj):
        cr = obj.change_request
        if cr is None:
            return "—"
        return format_html('<a href="{}"><b>{}</b></a> · {}', reverse("admin:home_changerequest_change", args=[cr.pk]),
                           cr.ref, cr.display_title)

    @admin.display(description="Hours")
    def hours_summary(self, obj):
        per_dev = (obj.work_logs.order_by().values("developer__name").annotate(total=Sum("hours"))
                   .order_by("developer__name"))
        total = sum((row["total"] for row in per_dev), 0)
        lines = [("Estimated", f"{work.fmt_hours(obj.estimated_hours)} h"),
                 ("Logged in total", f"{work.fmt_hours(total)} h")]
        lines += [(f"— {row['developer__name']}", f"{work.fmt_hours(row['total'])} h") for row in per_dev]
        if obj.actual_hours:
            lines.append(("Recorded before task timesheets", f"{work.fmt_hours(obj.actual_hours)} h"))
        return format_html('<table class="tv-mini">{}</table>',
                           format_html_join("", "<tr><td>{}</td><td><b>{}</b></td></tr>", lines))

    @admin.display(description="Activity")
    def activity_display(self, obj):
        log = list(reversed(obj.activity_log or []))[:15]
        if not log:
            return "No activity yet."
        rows = []
        for item in log:
            when = item.get("timestamp", "")
            try:
                from datetime import datetime
                when = _local(datetime.fromisoformat(when.replace("Z", "+00:00")), "%d %b %H:%M")
            except (TypeError, ValueError):
                pass
            rows.append((when, item.get("by", ""), item.get("action", "")))
        return format_html('<table class="tv-mini">{}</table>', format_html_join(
            "", '<tr><td style="white-space:nowrap;color:#8b949e">{}</td><td>{}</td><td>{}</td></tr>', rows))

    # ── email ──
    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        task = form.instance
        work.sync_assigned_to(task)
        if form.cleaned_data.get("notify_developers"):
            pending = list(task.assignments.filter(is_active=True, developer__is_active=True,
                                                   email_sent_at__isnull=True)
                           .select_related("developer", "task__project"))
            if pending:
                self._email(request, pending)

    def _email(self, request, assignments):
        if not work.email_configured():
            messages.warning(request, EMAIL_NOT_SET_UP)
            return
        sent = []
        for a in assignments:
            error = work.send_task_email(a, sent_by=request.user, resend=a.email_count > 0)
            if error:
                messages.error(request, f"Couldn't email {a.developer.name} ({a.developer.email}): {error}")
            else:
                sent.append(f"{a.developer.name} ({a.developer.email})")
        if sent:
            messages.success(request, "Task link emailed to " + ", ".join(sent) + ".")

    @admin.action(description="Email the task link to the assigned developers")
    def email_task_links(self, request, queryset):
        assignments = list(TaskAssignment.objects.filter(task__in=queryset, is_active=True, developer__is_active=True)
                           .select_related("developer", "task__project"))
        if not assignments:
            messages.warning(request, "None of the selected tasks has an active developer assigned.")
            return
        self._email(request, assignments)

    def email_assignment_view(self, request, pk):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        assignment = get_object_or_404(TaskAssignment.objects.select_related("task__project", "developer"), pk=pk)
        if not self.has_change_permission(request, assignment.task):
            raise PermissionDenied
        if not assignment.is_active or not assignment.developer.is_active:
            messages.error(request, f"{assignment.developer.name}'s link is switched off: tick Active first.")
        else:
            self._email(request, [assignment])
        return redirect(reverse("admin:home_task_change", args=[assignment.task_id]))


# ── Developers ────────────────────────────────────────────────────────────────
@admin.register(Developer)
class DeveloperAdmin(admin.ModelAdmin):
    list_display = ("name", "email", "role", "is_active", "open_tasks", "month_hours")
    list_filter = ("is_active",)
    search_fields = ("name", "email", "role")
    fields = ("name", "email", "phone", "role", "is_active", "tasks_link")
    readonly_fields = ("tasks_link",)
    actions = ["reset_links"]
    change_form_template = "admin/home/task/change_form.html"

    def get_queryset(self, request):
        month_start = work.local_today().replace(day=1)
        open_filter = Q(assignments__is_active=True) & ~Q(assignments__task__status="Completed")
        return (super().get_queryset(request)
                .annotate(open_count=Count("assignments", filter=open_filter, distinct=True),
                          month=_hours_sum({"developer": OuterRef("pk"), "work_date__gte": month_start})))

    @admin.display(description="Open tasks", ordering="open_count")
    def open_tasks(self, obj):
        return obj.open_count

    @admin.display(description="Hours this month", ordering="month")
    def month_hours(self, obj):
        return f"{work.fmt_hours(obj.month)} h"

    @admin.display(description="All-tasks link")
    def tasks_link(self, obj):
        if not obj.pk:
            return "Made when you save."
        return format_html(
            '<span class="tv-link"><input type="text" readonly value="{}" onclick="this.select()">'
            '<button type="button" class="button" onclick="tvCopy(this)">Copy</button></span>'
            '<div class="help">The developer\'s list of all their tasks. It is also in every task email.</div>',
            work.developer_link(obj),
        )

    @admin.action(description="Make new links (old task links stop working)")
    def reset_links(self, request, queryset):
        names = []
        for developer in queryset:
            developer.reset_links()
            names.append(developer.name)
        messages.success(request, f"New links made for {', '.join(names)}. The old links no longer work: "
                                  "email their tasks again (Tasks → select → \"Email the task link\").")


# ── Task timesheets ───────────────────────────────────────────────────────────
class TaskWorkLogAdminForm(forms.ModelForm):
    class Meta:
        model = TaskWorkLog
        fields = "__all__"

    def clean(self):
        data = super().clean()
        # The times were changed but the hours left as they were: work the hours out from the new times.
        if self.instance.pk and {"start_time", "end_time"} & set(self.changed_data) \
                and "hours" not in self.changed_data:
            data["hours"] = None
        return data


@admin.register(TaskWorkLog)
class TaskWorkLogAdmin(admin.ModelAdmin):
    form = TaskWorkLogAdminForm
    change_list_template = "admin/home/taskworklog/change_list.html"
    list_display = ("work_date", "developer", "task_display", "time_range", "hours", "work_done")
    list_filter = ("developer", "task__project", "source")
    date_hierarchy = "work_date"
    search_fields = ("description", "task__name", "developer__name", "task__project__name")
    list_select_related = ("task__project", "developer")
    autocomplete_fields = ("task", "developer")
    fields = ("task", "developer", "work_date", ("start_time", "end_time"), "hours", "description", "task_status",
              "source", "created_at", "updated_at")
    readonly_fields = ("source", "created_at", "updated_at")

    @admin.display(description="Project / Task", ordering="task__project__name")
    def task_display(self, obj):
        return format_html('{}<div style="color:#8b949e; font-size:11px; margin-top:2px;">{}</div>',
                           obj.task.name, obj.task.project.name)

    @admin.display(description="Time")
    def time_range(self, obj):
        return _time_range(obj)

    @admin.display(description="Work done")
    def work_done(self, obj):
        text = obj.description.replace("\n", " ")
        return text if len(text) <= 90 else text[:88] + "…"

    def get_urls(self):
        custom = [path("report/", self.admin_site.admin_view(self.report_view), name="home_taskworklog_report")]
        return custom + super().get_urls()

    def report_view(self, request):
        if not self.has_view_permission(request):
            raise PermissionDenied
        today = work.local_today()

        def parse(name, default):
            try:
                return date.fromisoformat(request.GET.get(name, ""))
            except ValueError:
                return default

        start, end = parse("from", today.replace(day=1)), parse("to", today)
        if end < start:
            start, end = end, start
        entries = (TaskWorkLog.objects.filter(work_date__range=(start, end))
                   .select_related("task__project", "developer"))
        project = Project.objects.filter(pk=work.to_int(request.GET.get("project"))).first()
        developer = Developer.objects.filter(pk=work.to_int(request.GET.get("developer"))).first()
        if project:
            entries = entries.filter(task__project=project)
        if developer:
            entries = entries.filter(developer=developer)
        entries = list(entries.order_by("developer__name", "work_date", "start_time"))

        groups, by_task = [], {}
        for entry in entries:
            if not groups or groups[-1]["developer"].pk != entry.developer_id:
                groups.append({"developer": entry.developer, "entries": [], "hours": 0, "days": set(), "tasks": set()})
            group = groups[-1]
            group["entries"].append(entry)
            group["hours"] += entry.hours
            group["days"].add(entry.work_date)
            group["tasks"].add(entry.task_id)
            row = by_task.setdefault(entry.task_id, {"task": entry.task, "hours": 0})
            row["hours"] += entry.hours
        all_time = dict(TaskWorkLog.objects.filter(task_id__in=by_task).order_by().values("task_id")
                        .annotate(t=Sum("hours")).values_list("task_id", "t"))
        task_rows = sorted(by_task.values(), key=lambda r: (r["task"].project.name.lower(), r["task"].name.lower()))
        for row in task_rows:
            row["all_time"] = all_time.get(row["task"].pk, 0)
        for group in groups:
            group["days"], group["tasks"] = len(group["days"]), len(group["tasks"])

        period = f"{start:%d/%m/%Y} – {end:%d/%m/%Y}"
        context = {
            **self.admin_site.each_context(request),
            **base_context(f"TASK TIMESHEET | {period} | CONFIDENTIAL"),
            "title": "Task Timesheet",
            "start": start, "end": end, "period": period,
            "project": project, "developer": developer,
            "projects": Project.objects.order_by("name"),
            "developers": Developer.objects.order_by("-is_active", "name"),
            "groups": groups, "task_rows": task_rows, "entries": entries,
            "total": sum((e.hours for e in entries), 0),
            "generated": today,
        }
        return TemplateResponse(request, "admin/home/taskworklog/report.html", context)
