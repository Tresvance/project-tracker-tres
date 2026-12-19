"""Check the SMTP settings: python manage.py send_test_email you@example.com"""
from email.utils import parseaddr

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.management.base import BaseCommand, CommandError

from home import work


class Command(BaseCommand):
    help = "Send a test email using the SMTP settings from backend/project_tracker/.env."

    def add_arguments(self, parser):
        parser.add_argument("to", help="Address to send the test email to")

    def handle(self, *args, **options):
        if not work.email_configured():
            raise CommandError("EMAIL_HOST is empty. Add the SMTP settings to backend/project_tracker/.env "
                               "(see .env.example), then try again.")
        self.stdout.write(f"Sending via {settings.EMAIL_HOST}:{settings.EMAIL_PORT} "
                          f"(TLS={settings.EMAIL_USE_TLS}, SSL={settings.EMAIL_USE_SSL}) "
                          f"as {settings.EMAIL_HOST_USER or '(no login)'} ...")
        sender, login = parseaddr(settings.DEFAULT_FROM_EMAIL)[1], settings.EMAIL_HOST_USER
        if sender and login and sender.lower() != login.lower():
            self.stdout.write(self.style.WARNING(
                f"Note: emails say they are from {sender} but you log in as {login}. Unless {sender} is a "
                f"verified alias of that mailbox, they are likely to land in spam. Set DEFAULT_FROM_EMAIL "
                f"to the login address in .env, or add {sender} as an alias at your email provider."))
        try:
            EmailMessage(
                "Tresvance Project Tracker: test email",
                "This is a test from the Project Tracker. Task links to developers will be sent like this.\n\n"
                f"Links in task emails start with {settings.SITE_URL}",
                None, [options["to"]], headers=work.sender_headers(),
            ).send()
        except Exception as exc:
            raise CommandError(f"Sending failed: {type(exc).__name__}: {exc}")
        self.stdout.write(self.style.SUCCESS(f"Sent to {options['to']} from {settings.DEFAULT_FROM_EMAIL}."))
        self.stdout.write("If it lands in spam: open it in Gmail, choose the three-dot menu > Show original, and check that "
                          "SPF, DKIM and DMARC all say PASS.")
