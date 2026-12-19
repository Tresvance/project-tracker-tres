"""Developer pages reached from the task email (no admin login: the link is the key).

/api/work/<token>/      one task: details, checklist, log hours, own entries
/api/work/me/<token>/   all of a developer's tasks and recent entries
"""
from datetime import date, time, timedelta

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from . import work
from .branding import COMPANY
from .models import Developer, TaskAssignment, TaskWorkLog

DESCRIPTION_MIN, DESCRIPTION_MAX = 5, 4000


def _private(response):
    """Task pages hold a secret link: keep them out of caches, search engines and other sites' Referer headers.

    "same-origin", not "no-referrer": under no-referrer browsers send "Origin: null" on form posts,
    which fails Django's CSRF origin check.
    """
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Referrer-Policy"] = "same-origin"
    return response


def _invalid(request):
    response = render(request, "work/invalid.html", {"co": COMPANY}, status=404)
    return _private(response)


def _parse_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _parse_time(value):
    try:
        parsed = time.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed.replace(second=0, microsecond=0)


def _time_field(post, prefix, values, errors):
    """Read an optional From / To time picked as hour, minutes and AM/PM ({prefix}_hour, _minute, _ampm).
    A plain 24-hour {prefix}_time ("21:05") is accepted too. None when left empty. Fills values for redisplay."""
    parts = {p: post.get(f"{prefix}_{p}", "").strip() for p in ("hour", "minute", "ampm")}
    parts["ampm"] = parts["ampm"].upper()
    raw = post.get(f"{prefix}_time", "").strip()
    if raw and not any(parts.values()):
        parsed = _parse_time(raw)
        if parsed is not None:
            parts = work.parts_12h(parsed)
    else:
        parsed = work.time_from_12h(parts["hour"], parts["minute"], parts["ampm"])
    values.update({f"{prefix}_{p}": v for p, v in parts.items()})
    if parsed is None and (raw or any(parts.values())):
        errors[f"{prefix}_time"] = "Choose the hour, the minutes and AM or PM (or leave all three empty)."
    return parsed


def _log_entry(request, assignment):
    """Validate and save a time entry from the task page. Returns (errors, values)."""
    task, developer = assignment.task, assignment.developer
    values = {key: request.POST.get(key, "").strip()
              for key in ("work_date", "hours", "description", "task_status")}
    errors = {}
    today = work.local_today()
    oldest = today - timedelta(days=getattr(settings, "WORK_LOG_DAYS_BACK", 31))

    work_date = _parse_date(values["work_date"])
    if work_date is None:
        errors["work_date"] = "Enter the date you worked."
    elif work_date > today:
        errors["work_date"] = "You can't log time for a future date."
    elif work_date < oldest:
        errors["work_date"] = (f"Dates before {oldest:%d/%m/%Y} can't be logged here. "
                               "Ask your project manager to add them.")
    start = _time_field(request.POST, "start", values, errors)
    end = _time_field(request.POST, "end", values, errors)
    times_ok = "start_time" not in errors and "end_time" not in errors
    if times_ok and (start is None) != (end is None):
        errors["end_time" if start else "start_time"] = "Choose both 'From' and 'To', or leave both empty."
    hours = None
    if values["hours"]:
        hours = work.parse_hours(values["hours"])
        if hours is None:
            errors["hours"] = "Enter the hours like 2.5 or 2:30 (two and a half hours)."
    elif times_ok and start is None and end is None:
        errors["hours"] = "Enter the hours you worked."
    description = values["description"]
    if len(description) < DESCRIPTION_MIN:
        errors["description"] = "Describe what you did (a few words at least)."
    elif len(description) > DESCRIPTION_MAX:
        errors["description"] = f"Keep it under {DESCRIPTION_MAX} characters."
    status = values["task_status"]
    if status and status not in work.DEVELOPER_STATUSES:
        errors["task_status"] = "Choose a status from the list."
    if errors:
        return errors, values

    entry = TaskWorkLog(task=task, developer=developer, work_date=work_date, start_time=start, end_time=end,
                        hours=hours, description=description, task_status=status, source="LINK")
    with transaction.atomic():
        try:
            entry.full_clean()
        except ValidationError as exc:
            return {k: " ".join(v) for k, v in exc.message_dict.items()}, values
        entry.save()
        new_status = status or ("In Progress" if task.status == "To Do" else "")
        when = f" ({entry.time_range})" if entry.time_range else ""
        work.add_activity(task, f"Logged {work.fmt_hours(entry.hours)} h on {work_date:%d/%m/%Y}{when}",
                          developer.name)
        fields = ["activity_log"]
        if new_status and new_status != task.status:
            work.add_activity(task, f"Status changed to {new_status}", developer.name)
            task.status = new_status
            fields.append("status")
        task.save(update_fields=fields)
    messages.success(request, f"Saved {work.fmt_hours(entry.hours)} h on {work_date:%d/%m/%Y}. Thank you!")
    return {}, values


def _toggle_checklist(request, assignment):
    task = assignment.task
    items = work.checklist_items(task)
    index = work.to_int(request.POST.get("index", "")) if request.POST.get("index", "").strip().isdigit() else -1
    if not 0 <= index < len(items):
        return
    items[index]["checked"] = request.POST.get("checked") == "1"
    task.checklist = items
    state = "completed" if items[index]["checked"] else "not done"
    work.add_activity(task, f'Checklist item "{items[index]["text"]}" marked as {state}', assignment.developer.name)
    task.save(update_fields=["checklist", "activity_log"])


def _delete_entry(request, assignment):
    entry = TaskWorkLog.objects.filter(pk=work.to_int(request.POST.get("entry")), task=assignment.task,
                                       developer=assignment.developer).first()
    if entry is None:
        return
    if not work.can_delete(entry):
        messages.error(request, "That entry can't be deleted any more. Ask your project manager to change it.")
        return
    task = assignment.task
    work.add_activity(task, f"Deleted entry: {work.fmt_hours(entry.hours)} h on {entry.work_date:%d/%m/%Y}",
                      assignment.developer.name)
    entry.delete()
    task.save(update_fields=["activity_log"])
    messages.success(request, "Entry deleted.")


@never_cache
@require_http_methods(["GET", "POST"])
def task_page(request, token):
    assignment = (TaskAssignment.objects.select_related("task__project", "developer")
                  .filter(token=token).first())
    if assignment is None or not assignment.is_active or not assignment.developer.is_active:
        return _invalid(request)
    task, developer = assignment.task, assignment.developer

    errors, values = {}, {}
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "log":
            errors, values = _log_entry(request, assignment)
            if not errors:
                return redirect(request.path + "#entries")
        elif action == "checklist":
            _toggle_checklist(request, assignment)
            return redirect(request.path + "#checklist")
        elif action == "delete":
            _delete_entry(request, assignment)
            return redirect(request.path + "#entries")
        else:
            return redirect(request.path)
    else:
        now = timezone.now()
        assignment.last_opened_at = now
        fields = ["last_opened_at"]
        if assignment.first_opened_at is None:
            assignment.first_opened_at = now
            fields.append("first_opened_at")
        assignment.save(update_fields=fields)

    if not values:
        values = {"work_date": work.local_today().isoformat(), "description": "", "task_status": ""}
    now = timezone.now()
    entries = list(task.work_logs.filter(developer=developer).order_by("-work_date", "-start_time", "-created_at"))
    for entry in entries:
        entry.deletable = work.can_delete(entry, now)
    mine = sum((e.hours for e in entries), 0)
    total = work.logged_hours(task)
    estimate = float(task.estimated_hours or 0)
    today = work.local_today()
    checklist = work.checklist_items(task)
    context = {
        "co": COMPANY,
        "assignment": assignment,
        "task": task,
        "developer": developer,
        "checklist": checklist,
        "checklist_done": sum(1 for item in checklist if item["checked"]),
        "entries": entries,
        "mine": work.fmt_hours(mine),
        "total": work.fmt_hours(total),
        "estimate": work.fmt_hours(estimate),
        "progress": min(100, round(float(total) / estimate * 100)) if estimate else None,
        "over": estimate and float(total) > estimate,
        "overdue": bool(task.due_date and task.due_date < today and task.status != "Completed"),
        "statuses": work.DEVELOPER_STATUSES,
        "hours12": work.HOURS_12,
        "minutes": work.MINUTES,
        "values": values,
        "errors": errors,
        "today": today,
        "oldest": today - timedelta(days=getattr(settings, "WORK_LOG_DAYS_BACK", 31)),
        "edit_hours": getattr(settings, "WORK_LOG_EDIT_HOURS", 48),
        "home_url": work.developer_link(developer),
    }
    return _private(render(request, "work/task.html", context, status=400 if errors else 200))


@never_cache
@require_http_methods(["GET"])
def developer_home(request, token):
    developer = Developer.objects.filter(access_token=token, is_active=True).first()
    if developer is None:
        return _invalid(request)
    today = work.local_today()
    week_start = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)
    logs = TaskWorkLog.objects.filter(developer=developer)

    def total(qs):
        return work.fmt_hours(qs.aggregate(t=Sum("hours"))["t"] or 0)

    mine = dict(logs.order_by().values("task_id").annotate(t=Sum("hours")).values_list("task_id", "t"))
    assignments = list(developer.assignments.filter(is_active=True)
                       .select_related("task__project").order_by("task__due_date", "-task__created_at"))
    open_rows, done_rows = [], []
    for a in assignments:
        a.mine = work.fmt_hours(mine.get(a.task_id, 0))
        a.overdue = bool(a.task.due_date and a.task.due_date < today and a.task.status != "Completed")
        (done_rows if a.task.status == "Completed" else open_rows).append(a)
    tokens = {a.task_id: a.token for a in assignments}
    recent = list(logs.select_related("task__project").order_by("-work_date", "-start_time", "-created_at")[:12])
    for entry in recent:
        entry.token = tokens.get(entry.task_id)  # None if the developer's link to that task was switched off
    context = {
        "co": COMPANY,
        "developer": developer,
        "open_rows": open_rows,
        "done_rows": done_rows,
        "today_hours": total(logs.filter(work_date=today)),
        "week_hours": total(logs.filter(work_date__gte=week_start, work_date__lte=today)),
        "month_hours": total(logs.filter(work_date__gte=month_start, work_date__lte=today)),
        "recent": recent,
        "today": today,
    }
    return _private(render(request, "work/my_tasks.html", context))
