"""Turn a change request into tasks: one task per requested change.

Admin → Change request → "Make tasks from the requested changes". Each task is linked to its change
request (Task.change_request) and starts as "To Do". Developers are then added on each task as usual,
which emails them the task link.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.html import format_html, format_html_join

from . import work
from .documents import change_request_items
from .models import ChangeRequest, Task

NAME_MAX = Task._meta.get_field("name").max_length
MILESTONE_MAX = Task._meta.get_field("milestone").max_length
HOURS_MAX = Decimal("9999.99")


def _squash(text):
    return " ".join((text or "").split())


def task_points(cr):
    """The requested changes that can become tasks: [{"text", "detail"}] (notes without a point are left out)."""
    return [item for item in change_request_items(cr) if item["text"]]


def default_name(text):
    text = _squash(text)
    return text if len(text) <= NAME_MAX else text[:NAME_MAX - 1].rstrip() + "…"


def task_description(cr, item):
    parts = [item["text"]]
    if item["detail"]:
        parts.append(f"Implementation: {item['detail']}")
    parts.append(f"From change request {cr.ref} ({cr.display_title}), requested by {cr.client_name} "
                 f"on {cr.request_date:%d/%m/%Y}.")
    return "\n\n".join(parts)


def find_existing(item, tasks):
    """The task already made from this change point, if any (the point's text is in its name or description)."""
    text = _squash(item["text"])
    for task in tasks:
        if task.name == default_name(text) or text in _squash(task.description):
            return task
    return None


def _parse_estimate(value):
    try:
        hours = Decimal(value.replace(",", ".")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    return hours if Decimal(0) <= hours <= HOURS_MAX else None


def make_tasks_view(model_admin, request, cr_id):
    """GET: the change points with a tick box and task name each. POST: make the ticked ones into tasks."""
    cr = ChangeRequest.objects.select_related("project").filter(pk=cr_id).first()
    if cr is None:
        raise Http404("Change request not found.")
    if not (model_admin.has_view_permission(request, cr) and request.user.has_perm("home.add_task")):
        raise PermissionDenied

    tasks = list(cr.tasks.order_by("created_at", "id"))
    rows = []
    for index, item in enumerate(task_points(cr)):
        existing = find_existing(item, tasks)
        rows.append({"index": index, "item": item, "existing": existing, "checked": existing is None,
                     "name": default_name(item["text"]), "hours": "", "error": ""})
    priorities = [value for value, _ in Task.PRIORITY_CHOICES]
    form = {
        "milestone": f"{cr.ref} · {cr.display_title}"[:MILESTONE_MAX],
        "priority": cr.priority if cr.priority in priorities else "Medium",
        "due_date": cr.target_completion_date.isoformat() if cr.target_completion_date else "",
    }
    errors = {}

    if request.method == "POST":
        picked = set(request.POST.getlist("point"))
        form = {key: request.POST.get(key, "").strip() for key in form}
        for row in rows:
            i = row["index"]
            row["checked"] = str(i) in picked
            row["name"] = request.POST.get(f"name_{i}", "").strip()[:NAME_MAX] or default_name(row["item"]["text"])
            row["hours"] = request.POST.get(f"hours_{i}", "").strip()
            row["estimate"] = Decimal(0)
            if row["checked"] and row["hours"]:
                estimate = _parse_estimate(row["hours"])
                if estimate is None:
                    row["error"] = errors[f"hours_{i}"] = "Enter the hours as a number, e.g. 4 or 2.5."
                else:
                    row["estimate"] = estimate
        due = None
        if form["due_date"]:
            try:
                due = date.fromisoformat(form["due_date"])
            except ValueError:
                errors["due_date"] = "Enter a valid date."
        if form["priority"] not in priorities:
            errors["priority"] = "Choose a priority."
        chosen = [row for row in rows if row["checked"]]
        if not chosen:
            errors["points"] = "Tick at least one change to make a task from."

        if not errors:
            by = request.user.get_full_name() or request.user.get_username()
            made = []
            with transaction.atomic():
                for row in chosen:
                    task = Task(project=cr.project, change_request=cr, name=row["name"],
                                milestone=form["milestone"][:MILESTONE_MAX],
                                description=task_description(cr, row["item"]), priority=form["priority"],
                                status="To Do", due_date=due, estimated_hours=row["estimate"])
                    work.add_activity(task, f"Created from change request {cr.ref}", by)
                    task.save()
                    made.append(task)
            model_admin.message_user(request, format_html(
                'Made {} task{} from {}. Open each task to add its developers: they get the task link by email '
                'when you save. <a href="{}">See them in Tasks</a>.',
                len(made), "" if len(made) == 1 else "s", cr.ref,
                reverse("admin:home_task_changelist") + f"?change_request__id__exact={cr.pk}",
            ), messages.SUCCESS)
            return redirect(reverse("admin:home_changerequest_change", args=[cr.pk]))

    context = {
        **model_admin.admin_site.each_context(request),
        "title": f"Make tasks from {cr.ref}",
        "opts": model_admin.model._meta,
        "cr": cr,
        "rows": rows,
        "form": form,
        "errors": errors,
        "priorities": priorities,
        "made_count": sum(1 for row in rows if row["existing"]),
        "tasks": tasks,
    }
    return TemplateResponse(request, "admin/home/changerequest/make_tasks.html", context,
                            status=400 if errors else 200)


def tasks_panel(cr, can_add):
    """The "Tasks" section on a change request's admin page (with the "Make tasks" button when can_add)."""
    tasks = list(cr.tasks.prefetch_related("assignments__developer").order_by("created_at", "id"))
    points = task_points(cr)
    left = sum(1 for item in points if not find_existing(item, tasks))
    make_url = reverse("admin:changerequest_make_tasks", args=[cr.pk])

    if not points:
        button = format_html("<p style=\"margin:0;\">{}</p>",
                             "Write the requested changes in the description first, one per line.")
    elif not can_add:
        button = ""
    elif left:
        label = (f"Make tasks from the requested changes ({left})" if not tasks
                 else f"Make tasks from the {left} change{'' if left == 1 else 's'} not made yet")
        button = format_html('<a class="button" href="{}" style="background:#238636;color:#fff;font-weight:700;'
                             'text-decoration:none;display:inline-block;padding:8px 14px;border-radius:4px;">{}</a>',
                             make_url, label)
    else:
        button = format_html('<span style="color:#3fb950;">Every requested change is a task.</span> '
                             '<a href="{}">Make more tasks</a>', make_url)

    if not tasks:
        return format_html('<p style="margin:0 0 10px;">{}</p>{}',
                           "No tasks yet. Each requested change can become its own task for a developer.", button)

    def developers(task):
        names = [a.developer.name for a in task.assignments.all() if a.is_active]
        if names:
            return ", ".join(names)
        return format_html('<span style="color:#d29922;">{}</span>', "No developer yet")

    rows = format_html_join("", (
        '<tr><td><a href="{}">{}</a></td><td style="white-space:nowrap;">{}</td><td>{}</td>'
        '<td style="white-space:nowrap;">{}</td></tr>'), (
        (reverse("admin:home_task_change", args=[t.pk]), t.name, t.status, developers(t),
         f"{t.due_date:%d %b %Y}" if t.due_date else "—")
        for t in tasks))
    return format_html(
        '<div style="margin-bottom:10px;display:flex;gap:14px;align-items:center;flex-wrap:wrap;">{}'
        '<a href="{}">Open in Tasks</a></div>'
        '<table style="width:100%;max-width:980px;"><thead><tr><th>Task</th><th>Status</th><th>Developers</th>'
        '<th>Due</th></tr></thead><tbody>{}</tbody></table>',
        button, reverse("admin:home_task_changelist") + f"?change_request__id__exact={cr.pk}", rows)
