"""Email a document to the client with its PDF attached: a change request or a monthly statement.

Each email sent is kept as a ClientEmail, so the change request and statement pages show when
(and to whom) they were last emailed.
"""
import re

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.core.validators import validate_email
from django.shortcuts import redirect
from django.template.response import TemplateResponse

from .branding import COMPANY
from .models import ClientEmail
from .work import email_configured, sender_headers

MAX_RECIPIENTS = 10


def split_addresses(value):
    """'a@x.com, b@y.com; c@z.com' -> a list of valid, distinct addresses. Raises ValidationError."""
    found, seen = [], set()
    for part in re.split(r"[,;\s]+", value or ""):
        if not part:
            continue
        try:
            validate_email(part)
        except ValidationError:
            raise ValidationError(f"“{part}” isn't a valid email address.")
        if part.lower() not in seen:
            seen.add(part.lower())
            found.append(part)
    if len(found) > MAX_RECIPIENTS:
        raise ValidationError(f"Send to at most {MAX_RECIPIENTS} addresses at a time.")
    return found


class ClientEmailForm(forms.Form):
    to = forms.CharField(label="To", help_text="Separate several addresses with commas.",
                         widget=forms.TextInput(attrs={"size": 70, "autocomplete": "off"}))
    cc = forms.CharField(label="CC", required=False, widget=forms.TextInput(attrs={"size": 70, "autocomplete": "off"}))
    subject = forms.CharField(max_length=200, widget=forms.TextInput(attrs={"size": 70}))
    message = forms.CharField(widget=forms.Textarea(attrs={"rows": 16, "cols": 80}))

    def clean_to(self):
        addresses = split_addresses(self.cleaned_data["to"])
        if not addresses:
            raise ValidationError("Enter the client's email address.")
        return addresses

    def clean_cc(self):
        return split_addresses(self.cleaned_data.get("cc", ""))


def build_client_email(*, to, cc, subject, message, attachment_name, pdf, reply_to=None):
    """A plain-text email with the PDF attached (plain text: no images for spam filters to dislike)."""
    contact = f"{COMPANY['name']} | {COMPANY['website']} | {COMPANY['phone']} | {COMPANY['email']}"
    body = f"{message.strip()}\n\n--\n{contact}\n"
    email = EmailMessage(subject=subject, body=body, to=to, cc=cc, reply_to=reply_to, headers=sender_headers())
    email.attach(attachment_name, pdf, "application/pdf")
    return email


def compose_view(model_admin, request, *, title, kind, project, initial, attachment_name, make_pdf,
                 back_url, back_label, pdf_url, history, change_request=None, period=None):
    """GET: the email form, filled in. POST: send it with the PDF attached, log it, go back."""
    ready = email_configured()
    form = ClientEmailForm(request.POST or None, initial=initial)
    error = ""
    if request.method == "POST" and form.is_valid():
        if not ready:
            error = "Email isn't set up on the server yet (EMAIL_HOST in .env), so nothing was sent."
        else:
            data = form.cleaned_data
            reply_to = [request.user.email] if getattr(request.user, "email", "") else None
            email = build_client_email(to=data["to"], cc=data["cc"], subject=data["subject"], message=data["message"],
                                       attachment_name=attachment_name, pdf=make_pdf(), reply_to=reply_to)
            try:
                email.send()
            except Exception as exc:  # SMTP / network errors: show them, keep what was typed
                error = f"The email wasn't sent: {type(exc).__name__}: {exc}"[:500]
            else:
                ClientEmail.objects.create(
                    kind=kind, project=project, change_request=change_request, period=period,
                    to=", ".join(data["to"]), cc=", ".join(data["cc"]), subject=data["subject"],
                    attachment=attachment_name,
                    sent_by=(request.user.get_full_name() or request.user.get_username())[:150],
                )
                model_admin.message_user(request, f"Emailed {attachment_name} to {', '.join(data['to'])}.",
                                         messages.SUCCESS)
                return redirect(back_url)
    context = {
        **model_admin.admin_site.each_context(request),
        "title": title,
        "opts": model_admin.model._meta,
        "form": form,
        "error": error,
        "email_ready": ready,
        "attachment_name": attachment_name,
        "pdf_url": pdf_url,
        "back_url": back_url,
        "back_label": back_label,
        "history": history,
    }
    return TemplateResponse(request, "admin/home/reports/email_compose.html", context,
                            status=400 if (request.method == "POST" and (error or form.errors)) else 200)
