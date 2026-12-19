"""Task links for developers: personal links, time entries, task email.

Each developer assigned to a task (TaskAssignment) gets a secret link to it by
email. On that page (work_views.task_page) they log the date, the hours worked
(typed in, or worked out from an optional time from / to) and the work done
(TaskWorkLog). Nobody needs an admin account for this: the link
itself is the key, so it is long, random, and can be switched off or reset.
"""
import base64
import re
from datetime import time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from email.utils import make_msgid, parseaddr
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import django
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db.models import Sum
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from .branding import COMPANY

# Statuses a developer can choose on the task page ("To Do" is the admin's starting point).
DEVELOPER_STATUSES = ["In Progress", "Testing", "Completed"]
LOGO_CID = "tresvance-logo"
_LOGO_FILE = Path(__file__).resolve().parent / "static" / "home" / "brand" / "tresvance-logo-light.png"


# ── Time ──────────────────────────────────────────────────────────────────────
def work_tz():
    return ZoneInfo(getattr(settings, "WORK_TIME_ZONE", "Asia/Kolkata"))


def local_now():
    return timezone.localtime(timezone.now(), work_tz())


def local_today():
    return local_now().date()


# Times on the task pages are picked and shown in 12-hour form (9:05 PM); they are stored as time(21, 5).
HOURS_12 = [str(h) for h in range(1, 13)]
MINUTES = [f"{m:02d}" for m in range(60)]


def time_from_12h(hour, minute, ampm):
    """("9", "05", "PM") -> time(21, 5); None when a part is missing or out of range."""
    if not (str(hour).isdigit() and str(minute).isdigit()) or ampm not in ("AM", "PM"):
        return None
    h, m = int(hour), int(minute)
    if not (1 <= h <= 12 and 0 <= m <= 59):
        return None
    return time(h % 12 + (12 if ampm == "PM" else 0), m)


def parts_12h(value):
    """time(21, 5) -> {"hour": "9", "minute": "05", "ampm": "PM"}."""
    return {"hour": str(value.hour % 12 or 12), "minute": f"{value.minute:02d}",
            "ampm": "AM" if value.hour < 12 else "PM"}


def fmt_time12(value):
    """time(21, 5) -> "9:05 PM"."""
    if not value:
        return ""
    p = parts_12h(value)
    return f"{p['hour']}:{p['minute']} {p['ampm']}"


def to_int(value):
    """int(value), or 0 for anything that isn't a whole number (ids from GET/POST)."""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


_HOUR_WORDS = r"(?:h|hr|hrs|hour|hours)"
_MINUTE_WORDS = r"(?:m|min|mins|minute|minutes)"


def parse_hours(text):
    """Hours typed on the task page -> Decimal (2 decimals); None when it isn't understood.

    "2.5", "2,5", ".5", "2" and "2.5h" are hours; "2:30" is hours:minutes; "2h 30m", "2h30", "2h", "45m" also work.
    """
    s = re.sub(r"\s+", "", str(text or "").lower()).replace(",", ".")
    if not s:
        return None
    m = re.fullmatch(r"(\d{1,2}):([0-5]\d)", s)
    if m:
        value = Decimal(m[1]) + Decimal(m[2]) / 60
    elif m := re.fullmatch(r"(\d{1,2}(?:\.\d{1,2})?|\.\d{1,2})" + _HOUR_WORDS + "?", s):
        value = Decimal(m[1])
    elif m := re.fullmatch(r"(\d{1,2})" + _HOUR_WORDS + r"([0-5]?\d)", s):
        value = Decimal(m[1]) + Decimal(m[2]) / 60
    elif (m := re.fullmatch(rf"(?:(\d{{1,2}}){_HOUR_WORDS})?(?:(\d{{1,3}}){_MINUTE_WORDS})?", s)) and (m[1] or m[2]):
        value = Decimal(m[1] or 0) + Decimal(m[2] or 0) / 60
    else:
        return None
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def fmt_hours(value):
    """2.50 -> '2.5', 3.00 -> '3'."""
    text = f"{float(value or 0):.2f}".rstrip("0").rstrip(".")
    return text or "0"


# ── Links ─────────────────────────────────────────────────────────────────────
def absolute(path):
    return f"{settings.SITE_URL.rstrip('/')}{path}"


def task_link(assignment):
    return absolute(reverse("work-task", args=[assignment.token]))


def developer_link(developer):
    return absolute(reverse("work-home", args=[developer.access_token]))


# ── Task helpers ──────────────────────────────────────────────────────────────
def checklist_items(task):
    """Task.checklist as [{"text", "checked"}], tolerating older shapes."""
    items = []
    for raw in task.checklist or []:
        if isinstance(raw, dict):
            text = str(raw.get("text") or raw.get("title") or "").strip()
            checked = bool(raw.get("checked") or raw.get("done") or raw.get("completed"))
        else:
            text, checked = str(raw).strip(), False
        if text:
            items.append({"text": text, "checked": checked})
    return items


def add_activity(task, action, by):
    """Append to Task.activity_log (same shape the old task board used). Caller saves."""
    log = list(task.activity_log or [])
    log.append({"action": action, "timestamp": timezone.now().isoformat(), "by": by})
    task.activity_log = log[-200:]


def logged_hours(task, developer=None):
    qs = task.work_logs.all()
    if developer is not None:
        qs = qs.filter(developer=developer)
    return qs.aggregate(total=Sum("hours"))["total"] or 0


def sync_assigned_to(task):
    """Keep the plain-text Task.assigned_to column in step with the assigned developers."""
    names = list(task.assignments.filter(is_active=True)
                 .order_by("developer__name").values_list("developer__name", flat=True))
    if names:
        value = ", ".join(names)[:150]
        if value != task.assigned_to:
            type(task).objects.filter(pk=task.pk).update(assigned_to=value)
            task.assigned_to = value


def can_delete(entry, now=None):
    """Developers can delete their own link entries for WORK_LOG_EDIT_HOURS after saving them."""
    if entry.source != "LINK":
        return False
    window = timedelta(hours=getattr(settings, "WORK_LOG_EDIT_HOURS", 48))
    return (now or timezone.now()) - entry.created_at <= window


# ── Email ─────────────────────────────────────────────────────────────────────
def email_configured():
    """False when the SMTP backend has no host (settings come from .env on the server)."""
    if settings.EMAIL_BACKEND == "django.core.mail.backends.smtp.EmailBackend":
        return bool(settings.EMAIL_HOST)
    return True


@lru_cache(maxsize=1)
def logo_data_uri():
    """The logo as a data: URI, so the task pages need nothing from /static/ and
    only /api/work/ has to be open to the internet."""
    return "data:image/png;base64," + base64.b64encode(_LOGO_FILE.read_bytes()).decode("ascii")


def _logo_part():
    """The logo as an inline image (cid:tresvance-logo). Embedded, not linked: the
    rest of the site is private, so mail clients could not load an image from it."""
    data = _LOGO_FILE.read_bytes()
    if django.VERSION >= (6, 0):
        from email.message import MIMEPart
        part = MIMEPart()
        part.set_content(data, maintype="image", subtype="png", disposition="inline",
                         filename="tresvance-logo.png", cid=f"<{LOGO_CID}>")
        return part
    from email.mime.image import MIMEImage
    part = MIMEImage(data, "png")
    part.add_header("Content-ID", f"<{LOGO_CID}>")
    part.add_header("Content-Disposition", "inline", filename="tresvance-logo.png")
    return part


def build_task_email(assignment, *, sent_by=None, resend=False):
    task, developer = assignment.task, assignment.developer
    context = {
        "co": COMPANY,
        "task": task,
        "project": task.project,
        "developer": developer,
        "link": task_link(assignment),
        "home_link": developer_link(developer),
        "checklist": checklist_items(task),
        "estimated": fmt_hours(task.estimated_hours),
        "resend": resend,
        "assigned_by": task.assigned_by or COMPANY["name"],
        "logo_cid": LOGO_CID,
    }
    subject = f"{'Task updated' if resend else 'New task'}: {task.name} — {task.project.name}"
    text = render_to_string("work/email_task.txt", context)
    html = render_to_string("work/email_task.html", context)
    reply_to = [sent_by.email] if sent_by is not None and getattr(sent_by, "email", "") else None
    msg = EmailMultiAlternatives(subject=subject[:200], body=text, to=[developer.email], reply_to=reply_to,
                                 headers=sender_headers())
    msg.attach_alternative(html, "text/html")
    if django.VERSION < (6, 0):
        msg.mixed_subtype = "related"  # Django 5.2: keep the logo inline (6.0 handles this itself)
    msg.attach(_logo_part())
    return msg


def sender_headers():
    """Message-ID on the From address's domain (tresvance.com) instead of the server's host
    name: a Message-ID that doesn't match the sender's domain counts against the email in
    spam filters."""
    domain = parseaddr(settings.DEFAULT_FROM_EMAIL)[1].rpartition("@")[2]
    return {"Message-ID": make_msgid(domain=domain)} if domain else {}


def send_task_email(assignment, *, sent_by=None, resend=False):
    """Email the task link to the assigned developer. Returns None, or the error text."""
    if not email_configured():
        return "Email is not set up on the server (EMAIL_HOST is empty in .env)."
    try:
        build_task_email(assignment, sent_by=sent_by, resend=resend).send()
    except Exception as exc:  # SMTP / network errors: report them, don't crash the admin page
        error = f"{type(exc).__name__}: {exc}"[:500]
        type(assignment).objects.filter(pk=assignment.pk).update(email_error=error)
        assignment.email_error = error
        return error
    now = timezone.now()
    assignment.email_sent_at = now
    assignment.email_count = (assignment.email_count or 0) + 1
    assignment.email_error = ""
    assignment.save(update_fields=["email_sent_at", "email_count", "email_error"])
    return None
