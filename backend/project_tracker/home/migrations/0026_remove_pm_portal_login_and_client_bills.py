"""
Remove the PM portal login (AdminLogin), client / platform bills (ClientBill)
and the frontend-only "Visible in Project List" flag.

Before AdminLogin is dropped, the Django staff accounts that the old PM login
backend created automatically (username = the PM user's email) are deactivated
so they can no longer sign in to /admin/. Superusers are never touched, and the
accounts are kept so they can be re-activated from Users in the admin.
"""
from django.conf import settings
from django.db import migrations


def deactivate_pm_accounts(apps, schema_editor):
    AdminLogin = apps.get_model("home", "AdminLogin")
    app_label, model_name = settings.AUTH_USER_MODEL.split(".")
    User = apps.get_model(app_label, model_name)

    emails = {e.strip().lower() for e in AdminLogin.objects.values_list("email", flat=True) if e}
    if not emails:
        return
    ids = [
        u.pk for u in User.objects.filter(is_superuser=False, is_active=True)
        if (u.username or "").lower() in emails or (u.email or "").lower() in emails
    ]
    if ids:
        User.objects.filter(pk__in=ids).update(is_active=False)
        print(f"\n  Deactivated {len(ids)} PM portal staff account(s).", end="")


class Migration(migrations.Migration):

    dependencies = [
        ("home", "0025_quotation"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(deactivate_pm_accounts, migrations.RunPython.noop),
        migrations.DeleteModel(name="AdminLogin"),
        migrations.DeleteModel(name="ClientBill"),
        migrations.RemoveField(model_name="project", name="is_visible_in_list"),
    ]
