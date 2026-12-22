from django import forms
from django.contrib import admin
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.db.models import Count, Sum
from django.http import HttpResponse
from django.urls import path, reverse
from django.core.exceptions import PermissionDenied
from django.template.loader import render_to_string
from django.template.response import TemplateResponse
from django.templatetags.static import static
from django.utils.html import escape
from django.conf import settings
from datetime import date as dt, timedelta
import paramiko
import threading
from django.core.cache import cache
from .models import Project, Timesheet, TimesheetTask, DeployScript, BankAccount, Task, ChangeRequest, ProjectLink
from .documents import base_context, change_request_register, change_request_report
from .cr_tasks import make_tasks_view, tasks_panel
from . import cr_share
from .models import ClientEmail
from .templatetags.quote_tags import inr


# ── Project Environment Links Inline (Tabular table to Add / Edit links) ──────
class ProjectLinkInline(admin.TabularInline):
    model = ProjectLink
    extra = 1
    fields = ('env', 'title', 'url', 'remarks')
    verbose_name = "Environment Link"
    verbose_name_plural = "Environments & Links (Live, Test Server, Development, Staging, etc.)"


@admin.register(ProjectLink)
class ProjectLinkAdmin(admin.ModelAdmin):
    list_display = ('project', 'env', 'title', 'url', 'remarks')
    list_filter = ('env', 'project')
    search_fields = ('project__name', 'title', 'url', 'remarks')


# ── Deploy Script Inline (the "+ Add another" table, for LIVE scripts) ─────────
class DeployScriptInline(admin.TabularInline):
    model = DeployScript
    extra = 1
    fields = ('label', 'command')


# ── Custom form to render active_deploy_script as radio buttons ───────────────
class ProjectAdminForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = '__all__'
        widgets = {
            'active_deploy_script': forms.RadioSelect,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        instance = kwargs.get('instance')
        if instance and instance.pk:
            self.fields['active_deploy_script'].queryset = instance.deploy_scripts.all()
        else:
            self.fields['active_deploy_script'].queryset = DeployScript.objects.none()
        self.fields['active_deploy_script'].empty_label = None


# ── Project Admin ──────────────────────────────────────────────────────────────
@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    form = ProjectAdminForm
    inlines = [ProjectLinkInline, DeployScriptInline]
    change_list_template = "admin/home/project/change_list.html"
    list_display = ('name', 'is_visible_in_list', 'mode', 'version', 'hourly_rate_display', 'total_timesheets', 'total_hours_logged', 'total_billed', 'active_script_display', 'report_buttons')
    list_editable = ('is_visible_in_list',)
    list_filter = ('is_visible_in_list', 'mode')
    search_fields = ('name', 'remarks')
    fieldsets = (
        ('Project Info', {'fields': ('name', 'is_visible_in_list', 'mode', 'version', 'url', 'remarks')}),
        ('Billing Rate', {
            'fields': ('hourly_rate',),
            'description': 'Set the hourly rate (₹) for this project. Employees will NOT see this rate.'
        }),
        ('GitHub Integration', {
            'fields': ('github_repo',),
            'description': 'GitHub repository path in "owner/repo" format, e.g. "myorg/myrepo".'
        }),
        ('Live Deployment', {
            'fields': ('active_deploy_script',),
            'description': 'Add live deploy scripts below (save first if this is a new project), then pick which one runs. Go to the Deploy Center (button on project list) to actually run deploys.'
        }),
        ('Test Server Deployment', {
            'fields': ('test_deploy_command',),
            'description': 'Single command for deploying to the TEST server. No multiple scripts — just one command.'
        }),
    )

    readonly_fields = ('documents_panel',)
    actions = ['sync_github_commits']

    def get_fieldsets(self, request, obj=None):
        fieldsets = list(super().get_fieldsets(request, obj))
        if obj is not None:  # documents need a saved project
            fieldsets.insert(1, ('Quotations & documents', {
                'fields': ('documents_panel',),
                'description': 'Old quotations, pricing sheets and invoices stored with this project (PDF).',
            }))
        return fieldsets

    @admin.display(description='Documents')
    def documents_panel(self, obj):
        from .document_admin import project_documents_panel
        return project_documents_panel(obj)

    def sync_github_commits(self, request, queryset):
        from django.contrib import messages
        import requests
        from django.utils.dateparse import parse_datetime
        from .models import Timesheet, TimesheetTask
        from home.views import (
            _parse_time_from_message,
            _get_github_profile_name,
            _get_commit_stats,
            _clean_time_from_message
        )
        
        total_created = 0
        
        for project in queryset:
            if not project.github_repo:
                self.message_user(request, f"⚠️ Project '{project.name}' has no GitHub Repo path configured.", level=messages.WARNING)
                continue
                
            url = f"https://api.github.com/repos/{project.github_repo}/commits"
            headers = {"Accept": "application/vnd.github+json"}
            token = getattr(settings, "GITHUB_TOKEN", None)
            if token:
                headers["Authorization"] = f"Bearer {token}"
                
            try:
                # Fetch last 100 commits
                resp = requests.get(url, headers=headers, params={"per_page": 100}, timeout=15)
                if resp.status_code != 200:
                    self.message_user(
                        request,
                        f"❌ Failed to fetch commits for '{project.name}' from GitHub (Status {resp.status_code}). "
                        f"Ensure repo path is correct and public, or GITHUB_TOKEN is set for private repos.",
                        level=messages.ERROR
                    )
                    continue
                    
                commits_data = resp.json()
            except Exception as e:
                self.message_user(request, f"❌ Network error connecting to GitHub for '{project.name}': {str(e)}", level=messages.ERROR)
                continue
                
            project_created = 0
            for item in commits_data:
                sha = item.get("sha", "")
                commit_info = item.get("commit", {})
                commit_message = commit_info.get("message", "")
                
                # Check duplicate task using the github_sha field in TimesheetTask
                if TimesheetTask.objects.filter(timesheet__project=project, github_sha=sha).exists():
                    continue
                    
                # Parse date
                author_info = commit_info.get("author", {})
                timestamp_str = author_info.get("date")
                commit_date = dt.today()
                if timestamp_str:
                    try:
                        parsed_dt = parse_datetime(timestamp_str)
                        if parsed_dt:
                            commit_date = parsed_dt.date()
                    except ValueError:
                        pass
                
                # Parse hours
                hours = _parse_time_from_message(commit_message)
                if hours is None:
                    # Fetch detailed stats for this commit (churn)
                    stats_data = _get_commit_stats(project.github_repo, sha)
                    churn = stats_data.get("churn", 0)
                    if churn > 0:
                        hours = project.churn_to_hours(churn)
                    else:
                        hours = 0.0
                        
                task_description = _clean_time_from_message(commit_message)
                
                # Get GitHub Username
                github_user = item.get("author") or {}
                github_username = github_user.get("login")
                
                author_name = None
                if github_username:
                    author_name = _get_github_profile_name(github_username)
                if not author_name:
                    author_name = github_username or author_info.get("name") or "Unknown"
                    
                # Get or create Timesheet
                timesheet, created = Timesheet.objects.get_or_create(
                    project=project,
                    employee_name=author_name,
                    date=commit_date,
                    source="GITHUB_COMMIT",
                    defaults={
                        'hourly_rate': project.hourly_rate,
                        'total_hours': 0,
                        'total_amount': 0,
                        'github_sha': sha,
                    }
                )
                
                # Calculate the task amount based on hours and hourly rate
                task_amount = round(float(hours) * float(project.hourly_rate), 2)
                
                # Create Task
                TimesheetTask.objects.create(
                    timesheet=timesheet,
                    description=task_description,
                    hours=hours,
                    amount=task_amount,
                    github_sha=sha,
                )
                
                # Recalculate timesheet totals
                from django.db.models import Sum
                totals = timesheet.tasks.aggregate(total_h=Sum('hours'), total_a=Sum('amount'))
                timesheet.total_hours = totals['total_h'] or 0
                timesheet.total_amount = totals['total_a'] or 0
                timesheet.save(update_fields=['total_hours', 'total_amount'])
                
                project_created += 1
                total_created += 1
                
            self.message_user(request, f"✅ Successfully synced {project_created} new commits for '{project.name}'.", level=messages.SUCCESS)
            
    sync_github_commits.short_description = "🔄 Sync last 100 commits from GitHub"


    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path('<int:project_id>/report/monthly/', self.admin_site.admin_view(self.monthly_report), name='project_monthly_report'),
            path('<int:project_id>/report/all/', self.admin_site.admin_view(self.all_report), name='project_all_report'),
            path('<int:project_id>/report/change-requests/', self.admin_site.admin_view(self.project_change_requests_report), name='project_change_requests_report'),
            path('<int:project_id>/report/cr-statement/', self.admin_site.admin_view(self.cr_statement), name='project_cr_statement'),
            path('<int:project_id>/report/cr-statement.pdf', self.admin_site.admin_view(self.cr_statement_pdf), name='project_cr_statement_pdf'),
            path('<int:project_id>/report/cr-statement/email/', self.admin_site.admin_view(self.cr_statement_email), name='project_cr_statement_email'),
            path('<int:project_id>/deploy/', self.admin_site.admin_view(self.deploy_project), name='project_deploy'),
            path('<int:project_id>/deploy/status/', self.admin_site.admin_view(self.deploy_status), name='project_deploy_status'),
            path('<int:project_id>/deploy-test/', self.admin_site.admin_view(self.deploy_test_project), name='project_deploy_test'),
            path('<int:project_id>/deploy-test/status/', self.admin_site.admin_view(self.deploy_test_status), name='project_deploy_test_status'),
            path('deploy-center/', self.admin_site.admin_view(self.deploy_center), name='project_deploy_center'),
        ]
        return custom + urls


    def hourly_rate_display(self, obj):
        return format_html('<strong style="color:#1a6b3a;">₹{}/hr</strong>', obj.hourly_rate)
    hourly_rate_display.short_description = 'Rate'

    def total_timesheets(self, obj):
        return obj.timesheets.count()
    total_timesheets.short_description = 'GitHub Timesheets'

    def total_hours_logged(self, obj):
        r = obj.timesheets.aggregate(total=Sum('total_hours'))
        return f"{r['total'] or 0} hrs"
    total_hours_logged.short_description = 'Total Hours'

    def total_billed(self, obj):
        r = obj.timesheets.aggregate(total=Sum('total_amount'))
        amount = '{:,.2f}'.format(r['total'] or 0)
        return format_html('<strong style="color:#1a6b3a;">₹{}</strong>', amount)
    total_billed.short_description = 'Total Billed'

    def active_script_display(self, obj):
        if obj.active_deploy_script:
            return format_html(
                '<span style="background:#1c2530;color:#29ABE2;padding:4px 10px;border-radius:4px;'
                'font-size:11px;font-weight:700;white-space:nowrap;">📜 {}</span>',
                obj.active_deploy_script.label
            )
        return mark_safe(
            '<span style="background:#2a2a2a;color:#888;padding:4px 10px;border-radius:4px;'
            'font-size:11px;white-space:nowrap;">— none selected —</span>'
        )
    active_script_display.short_description = 'Active Script'

    def report_buttons(self, obj):
        # Query distinct months that have timesheets for this project
        dates = Timesheet.objects.filter(project=obj).dates('date', 'month', order='DESC')
        if not dates:
            # Fallback: last 6 months
            from datetime import date
            from dateutil.relativedelta import relativedelta
            today = date.today()
            dates = [today - relativedelta(months=i) for i in range(6)]

        options = []
        for d in dates:
            month_name = d.strftime('%b')
            year_val = d.year
            month_val = d.month
            val = f"{obj.pk}/report/monthly/?year={year_val}&month={month_val}"
            options.append(f'<option value="{val}" style="background:#fff;color:#333;">{month_name} {year_val}</option>')

        options_str = "\n".join(options)

        return format_html(
            '<div style="display:flex;gap:6px;align-items:center;flex-wrap:nowrap;">'
            '<select onchange="if(this.value) {{ window.open(this.value, \'_blank\'); this.selectedIndex=0; }}" style="background:#1a6b3a;color:#fff;padding:4px 8px;border-radius:4px;border:none;font-size:11px;font-weight:700;cursor:pointer;outline:none;height:24px;line-height:16px;">'
            '<option value="" style="background:#fff;color:#333;">📆 Monthly</option>'
            '{}'
            '</select>'
            '<a href="{}/report/all/" target="_blank" style="background:#111;color:#fff;padding:4px 10px;border-radius:4px;text-decoration:none;font-size:11px;font-weight:700;white-space:nowrap;height:24px;line-height:16px;display:flex;align-items:center;">📋 All</a>'
            '<a href="{}/report/change-requests/" target="_blank" style="background:#29ABE2;color:#fff;padding:4px 10px;border-radius:4px;text-decoration:none;font-size:11px;font-weight:700;white-space:nowrap;height:24px;line-height:16px;display:flex;align-items:center;">📝 CR Report</a>'
            '<a href="{}/report/cr-statement/" target="_blank" title="Monthly change request statement (payment request)" style="background:#238636;color:#fff;padding:4px 10px;border-radius:4px;text-decoration:none;font-size:11px;font-weight:700;white-space:nowrap;height:24px;line-height:16px;display:flex;align-items:center;">💳 CR Statement</a>'
            '</div>',
            mark_safe(options_str), obj.pk, obj.pk, obj.pk
        )
    report_buttons.short_description = 'Reports'

    # ── Deploy Center (standalone dashboard page) ──────────────────────────────
    def deploy_center(self, request):
        projects = Project.objects.filter(
            models.Q(active_deploy_script__isnull=False) | models.Q(test_deploy_command__gt='')
        ).select_related('active_deploy_script').distinct() if False else Project.objects.select_related('active_deploy_script')

        # keep only projects that have at least one of the two configured
        projects = [p for p in projects if p.active_deploy_script or p.test_deploy_command]

        cards = ""
        for p in projects:
            script = p.active_deploy_script

            live_block = ""
            if script:
                live_block = f"""
                <div class="dc-script">
                    <span class="dc-label">Live Script</span>
                    <span class="dc-script-name">📜 {script.label}</span>
                    <code class="dc-cmd">{script.command}</code>
                </div>
                <a href="/admin/home/project/{p.pk}/deploy/" target="_blank"
                   onclick="return confirm('Deploy {p.name} to LIVE? This will run \\'{script.label}\\' on the VPS.');"
                   class="dc-btn dc-btn-live">🚀 Deploy Live Server</a>"""

            test_block = ""
            if p.test_deploy_command:
                test_block = f"""
                <div class="dc-script">
                    <span class="dc-label">Test Command</span>
                    <code class="dc-cmd">{p.test_deploy_command}</code>
                </div>
                <a href="/admin/home/project/{p.pk}/deploy-test/" target="_blank"
                   onclick="return confirm('Deploy {p.name} to TEST server?');"
                   class="dc-btn dc-btn-test">🧪 Deploy Test Server</a>"""

            cards += f"""
            <div class="deploy-card">
                <div class="dc-top">
                    <div class="dc-name">{p.name}</div>
                    <div class="dc-mode">{p.mode}</div>
                </div>
                {live_block}
                {test_block}
            </div>"""

        if not cards:
            cards = '<div class="dc-empty">No projects have a live script or test command yet.<br>Go to a project → Deployment sections → add one.</div>'

        return HttpResponse(f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Deploy Center</title>
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700;800&family=JetBrains+Mono&display=swap" rel="stylesheet">
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{font-family:'DM Sans',sans-serif;background:#0b0e14;color:#e6edf3;min-height:100vh}}
.topbar{{background:#111722;padding:22px 40px;border-bottom:1px solid #1f2733;display:flex;justify-content:space-between;align-items:center}}
.topbar h1{{font-size:19px;font-weight:800;letter-spacing:0.3px}}
.topbar h1 span{{color:#29ABE2}}
.topbar a{{color:#8bc9ea;font-size:12px;text-decoration:none;font-weight:600}}
.topbar a:hover{{text-decoration:underline}}
.sub{{padding:18px 40px 0;font-size:13px;color:#7d8590}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:18px;padding:24px 40px 50px}}
.deploy-card{{background:#141a24;border:1px solid #232b38;border-radius:10px;padding:20px;display:flex;flex-direction:column;gap:12px;transition:border-color .15s}}
.deploy-card:hover{{border-color:#29ABE2}}
.dc-top{{display:flex;justify-content:space-between;align-items:center}}
.dc-name{{font-size:16px;font-weight:700;color:#fff}}
.dc-mode{{font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:1px;color:#7d8590;background:#1c2530;padding:3px 8px;border-radius:4px}}
.dc-script{{background:#0d1117;border-radius:6px;padding:12px 14px;display:flex;flex-direction:column;gap:6px}}
.dc-label{{font-size:9px;text-transform:uppercase;letter-spacing:1.5px;color:#5c6773;font-weight:700}}
.dc-script-name{{font-size:13px;color:#8bc9ea;font-weight:700}}
.dc-cmd{{font-family:'JetBrains Mono',monospace;font-size:11px;color:#7d8590;word-break:break-all}}
.dc-btn{{text-align:center;padding:11px;border-radius:6px;text-decoration:none;font-size:13px;font-weight:700;transition:background .15s}}
.dc-btn-live{{background:#e2542f;color:#fff}}
.dc-btn-live:hover{{background:#c9421f}}
.dc-btn-test{{background:#8a5cf6;color:#fff}}
.dc-btn-test:hover{{background:#7444e0}}
.dc-empty{{grid-column:1/-1;text-align:center;padding:60px 20px;color:#5c6773;font-size:14px;line-height:1.8}}
</style>
</head>
<body>
<div class="topbar">
  <h1>🚀 Deploy <span>Center</span></h1>
  <a href="/admin/home/project/">← Back to Projects</a>
</div>
<div class="sub">Showing {len(cards.strip()) and len(projects) or 0} project(s) with live and/or test deploy configured.</div>
<div class="grid">{cards}</div>
</body></html>""")

    # ── Live Deploy ──────────────────────────────────────────────────────────
    def deploy_project(self, request, project_id):
        try:
            project = Project.objects.get(pk=project_id)
        except Project.DoesNotExist:
            return HttpResponse("Project not found.", status=404)

        script = project.active_deploy_script
        if not script:
            return HttpResponse("No deploy script selected for this project.", status=400)

        cache_key = f"deploy_status_{project_id}"
        cache.set(cache_key, {"status": "running", "started": dt.today().isoformat()}, timeout=900)

        def run_deploy():
            output, error, exit_status, ok = "", "", None, False
            try:
                client = paramiko.SSHClient()
                client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                client.connect(
                    hostname=settings.DEPLOY_SSH_HOST,
                    username=settings.DEPLOY_SSH_USER,
                    key_filename=settings.DEPLOY_SSH_KEY_PATH,
                    timeout=15,
                )
                stdin, stdout, stderr = client.exec_command(script.command, timeout=600)
                output = stdout.read().decode(errors='replace')
                error = stderr.read().decode(errors='replace')
                exit_status = stdout.channel.recv_exit_status()
                ok = (exit_status == 0)
                client.close()
            except Exception as e:
                error = str(e)
                ok = False

            cache.set(cache_key, {
                "status": "done", "ok": ok, "output": output, "error": error,
                "exit_status": exit_status, "command": script.command,
            }, timeout=900)

        threading.Thread(target=run_deploy, daemon=True).start()
        return HttpResponse(self._build_deploy_waiting(project, "Live Server"))

    def deploy_status(self, request, project_id):
        cache_key = f"deploy_status_{project_id}"
        state = cache.get(cache_key)
        project = Project.objects.get(pk=project_id)

        if not state or state.get("status") == "running":
            return HttpResponse(self._build_deploy_waiting(project, "Live Server"))

        return HttpResponse(self._build_deploy_result(
            project, state["command"], state["output"], state["error"],
            state["exit_status"], state["ok"], "Live Server"
        ))

    # ── Test Deploy ──────────────────────────────────────────────────────────
    def deploy_test_project(self, request, project_id):
        try:
            project = Project.objects.get(pk=project_id)
        except Project.DoesNotExist:
            return HttpResponse("Project not found.", status=404)

        command = project.test_deploy_command
        if not command:
            return HttpResponse("No test deploy command set for this project.", status=400)

        cache_key = f"deploy_test_status_{project_id}"
        cache.set(cache_key, {"status": "running", "started": dt.today().isoformat()}, timeout=900)

        def run_deploy():
            output, error, exit_status, ok = "", "", None, False
            try:
                client = paramiko.SSHClient()
                client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                client.connect(
                    hostname=settings.DEPLOY_SSH_HOST,
                    username=settings.DEPLOY_SSH_USER,
                    key_filename=settings.DEPLOY_SSH_KEY_PATH,
                    timeout=15,
                )
                stdin, stdout, stderr = client.exec_command(command, timeout=600)
                output = stdout.read().decode(errors='replace')
                error = stderr.read().decode(errors='replace')
                exit_status = stdout.channel.recv_exit_status()
                ok = (exit_status == 0)
                client.close()
            except Exception as e:
                error = str(e)
                ok = False

            cache.set(cache_key, {
                "status": "done", "ok": ok, "output": output, "error": error,
                "exit_status": exit_status, "command": command,
            }, timeout=900)

        threading.Thread(target=run_deploy, daemon=True).start()
        return HttpResponse(self._build_deploy_waiting(project, "Test Server"))

    def deploy_test_status(self, request, project_id):
        cache_key = f"deploy_test_status_{project_id}"
        state = cache.get(cache_key)
        project = Project.objects.get(pk=project_id)

        if not state or state.get("status") == "running":
            return HttpResponse(self._build_deploy_waiting(project, "Test Server"))

        return HttpResponse(self._build_deploy_result(
            project, state["command"], state["output"], state["error"],
            state["exit_status"], state["ok"], "Test Server"
        ))

    def _build_deploy_waiting(self, project, target_label):
        status_url = "deploy" if target_label == "Live Server" else "deploy-test"
        return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="2;url=/admin/home/project/{project.pk}/{status_url}/status/">
<title>Deploying – {project.name}</title>
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;600;700&family=JetBrains+Mono&display=swap" rel="stylesheet">
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{font-family:'DM Sans',sans-serif;background:#0d1117;color:#c9d1d9;display:flex;align-items:center;justify-content:center;height:100vh}}
.box{{text-align:center}}
.ring{{
  width:90px;height:90px;border-radius:50%;margin:0 auto 24px;position:relative;
  background:conic-gradient(#29ABE2 0deg, #29ABE2 270deg, #1c2530 270deg, #1c2530 360deg);
  animation:spin 1.1s linear infinite;
}}
.ring::before{{
  content:"";position:absolute;top:8px;left:8px;right:8px;bottom:8px;
  background:#0d1117;border-radius:50%;
}}
@keyframes spin{{to{{transform:rotate(360deg)}}}}
h1{{font-size:16px;font-weight:600;margin-bottom:6px}}
p{{font-size:12px;color:#888;margin-top:4px}}
.timer{{font-size:13px;color:#29ABE2;font-weight:700;margin-top:14px;font-family:'JetBrains Mono',monospace}}
</style>
</head>
<body>
<div class="box">
<div class="ring"></div>
<h1>🚀 Deploying {project.name} ({target_label})...</h1>
<p>Please don't close this tab — this page updates automatically.</p>
<div class="timer" id="timer">Elapsed: 0s</div>
</div>
<script>
let seconds = 0;
setInterval(() => {{
  seconds++;
  document.getElementById('timer').textContent = 'Elapsed: ' + seconds + 's';
}}, 1000);
</script>
</body></html>"""

    def _build_deploy_result(self, project, command, output, error, exit_status, ok, target_label):
        generated = dt.today().strftime("%d %B %Y, %I:%M %p")
        status_color = "#1a6b3a" if ok else "#c0392b"
        status_text = "✅ Deploy Succeeded" if ok else "❌ Deploy Failed"

        return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Deploy – {project.name}</title>
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;600;700;800&family=JetBrains+Mono&display=swap" rel="stylesheet">
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{font-family:'DM Sans',sans-serif;background:#f7f9fb;color:#111}}
.bar{{background:#111;padding:16px 40px;display:flex;justify-content:space-between;align-items:center}}
.bar h1{{color:#fff;font-size:15px}}
.status{{margin:24px 40px;padding:16px 22px;border-radius:6px;background:{status_color};color:#fff;font-weight:700;font-size:15px;display:flex;justify-content:space-between}}
.meta{{margin:0 40px 20px;font-size:12px;color:#888}}
.log-box{{margin:0 40px 40px;background:#0d1117;border-radius:6px;overflow:hidden}}
.log-head{{background:#161b22;padding:8px 16px;font-size:11px;color:#8b949e;text-transform:uppercase;letter-spacing:1px;font-weight:700}}
pre{{padding:18px;color:#c9d1d9;font-family:'JetBrains Mono',monospace;font-size:12.5px;white-space:pre-wrap;word-break:break-word;line-height:1.6}}
.err pre{{color:#ff7b72}}
</style>
</head>
<body>
<div class="bar"><h1>🚀 Deploy Report — {project.name} ({target_label})</h1></div>
<div class="status"><span>{status_text}</span><span>Exit code: {exit_status if exit_status is not None else "N/A"}</span></div>
<div class="meta">Command: <code>{command}</code> &nbsp;·&nbsp; Run: {generated}</div>
<div class="log-box">
  <div class="log-head">stdout</div>
  <pre>{output or '(no output)'}</pre>
</div>
<div class="log-box err">
  <div class="log-head">stderr</div>
  <pre>{error or '(no errors)'}</pre>
</div>
</body></html>"""

    def monthly_report(self, request, project_id):
        try:
            project = Project.objects.get(pk=project_id)
        except Project.DoesNotExist:
            return HttpResponse("Project not found.", status=404)

        year_param = request.GET.get('year')
        month_param = request.GET.get('month')

        if year_param and month_param:
            try:
                year = int(year_param)
                month = int(month_param)
                import calendar
                month_name = calendar.month_name[month]
                label = f"Month: {month_name} {year}"
                timesheets = Timesheet.objects.filter(
                    project=project, date__year=year, date__month=month
                ).prefetch_related('tasks').order_by('date')
                return HttpResponse(self._build_report(project, timesheets, label, f"Monthly Timesheet Report - {month_name} {year}"))
            except (ValueError, IndexError):
                pass

        # Otherwise, show month selector selection page
        dates = Timesheet.objects.filter(project=project).dates('date', 'month', order='DESC')
        if not dates:
            from dateutil.relativedelta import relativedelta
            today = dt.today()
            dates = [today - relativedelta(months=i) for i in range(6)]

        options_html = ""
        for d in dates:
            options_html += (
                f'<a class="month" href="?year={d.year}&month={d.month}">'
                f'<span>{d.strftime("%B")}</span><b>{d.year}</b></a>'
            )

        selection_html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="color-scheme" content="dark">
<title>Select Month – {escape(project.name)}</title>
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;600;700&display=swap" rel="stylesheet">
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{font-family:'DM Sans',sans-serif;background:#0b0e14;color:#e6edf3;display:flex;justify-content:center;align-items:center;min-height:100vh;padding:20px}}
.card{{background:#121821;border:1px solid #263041;border-radius:12px;box-shadow:0 12px 40px rgba(0,0,0,.5);width:100%;max-width:420px;padding:28px 28px 22px;border-top:3px solid #1ABCF8}}
.logo{{height:22px;display:block;margin:0 auto 18px}}
h2{{font-size:19px;font-weight:700;margin-bottom:4px;text-align:center}}
p{{font-size:13px;color:#7d8a9c;margin-bottom:20px;text-align:center}}
p strong{{color:#e6edf3}}
.list{{max-height:360px;overflow-y:auto;padding-right:4px;display:grid;gap:8px}}
.month{{display:flex;justify-content:space-between;align-items:center;background:#0f141c;border:1px solid #263041;color:#e6edf3;padding:12px 16px;border-radius:8px;text-decoration:none;font-weight:600;font-size:14px;transition:all .15s ease}}
.month b{{color:#7d8a9c;font-weight:600}}
.month:hover{{background:rgba(26,188,248,.1);border-color:#1ABCF8;color:#fff}}
.month:hover b{{color:#1ABCF8}}
.footer{{margin-top:18px;display:flex;justify-content:center;gap:18px;font-size:13px}}
.footer a{{color:#1ABCF8;text-decoration:none;font-weight:600}}
.footer a.muted{{color:#aab6c4}}
</style>
</head>
<body>
<div class="card">
    <img class="logo" src="{static('home/brand/tresvance-logo-light.png')}" alt="Tresvance">
    <h2>Monthly timesheet report</h2>
    <p>Choose a month for <strong>{escape(project.name)}</strong></p>
    <div class="list">{options_html}</div>
    <div class="footer">
        <a class="muted" href="../all/">View all timesheets</a>
        <a href="../../">&larr; Back to projects</a>
    </div>
</div>
</body>
</html>"""
        return HttpResponse(selection_html)

    def all_report(self, request, project_id):
        try:
            project = Project.objects.get(pk=project_id)
        except Project.DoesNotExist:
            return HttpResponse("Project not found.", status=404)
        timesheets = Timesheet.objects.filter(
            project=project
        ).prefetch_related('tasks').order_by('date')
        label = "All Timesheets"
        return HttpResponse(self._build_report(project, timesheets, label, "Project Timesheet Report"))

    def project_change_requests_report(self, request, project_id):
        try:
            project = Project.objects.get(pk=project_id)
        except Project.DoesNotExist:
            return HttpResponse("Project not found.", status=404)
        ctx = {**self.admin_site.each_context(request), **change_request_register(project)}
        return TemplateResponse(request, "admin/home/reports/cr_register.html", ctx)

    # Monthly change request statement (payment request): page, PDF, email
    def cr_statement(self, request, project_id):
        return cr_share.statement_view(self, request, project_id)

    def cr_statement_pdf(self, request, project_id):
        return cr_share.statement_pdf_view(self, request, project_id)

    def cr_statement_email(self, request, project_id):
        return cr_share.statement_email_view(self, request, project_id)

    def _build_report(self, project, timesheets, period_label, report_title):
        generated = dt.today().strftime("%d %B %Y")
        brand = base_context(f"{project.name.upper()} | {report_title.upper()} | CONFIDENTIAL")
        chrome_css = render_to_string("admin/home/reports/_chrome_css.html", brand)
        letterhead = render_to_string("admin/home/reports/_letterhead.html", brand)
        doc_footer = render_to_string("admin/home/reports/_doc_footer.html", brand)
        project_name = escape(project.name)

        ts_rows = ""
        grand_hours = 0
        grand_amount = 0
        sl = 1

        # Fetch default bank account if configured
        bank = BankAccount.objects.first()
        bank_html = ""
        if bank:
            branch_str = f" ({bank.branch})" if bank.branch else ""
            swift_str = f"<div><strong>SWIFT Code:</strong> {bank.swift_code}</div>" if bank.swift_code else ""
            bank_html = f"""
  <div style="font-size:12px;color:#555;line-height:1.6;border:1px solid #e8f0f5;border-radius:5px;padding:12px 18px;background:#fcfdfe;width:340px;text-align:left;">
    <div style="font-size:10px;text-transform:uppercase;letter-spacing:1.5px;color:#aaa;font-weight:700;margin-bottom:6px">Bank Details for Payment</div>
    <div><strong>Account Holder:</strong> {bank.name}</div>
    <div><strong>Bank Name:</strong> {bank.bank_name}{branch_str}</div>
    <div><strong>Account Number:</strong> {bank.account_number}</div>
    <div><strong>IFSC Code:</strong> {bank.ifsc_code}</div>
    {swift_str}
  </div>"""

        from collections import defaultdict
        employee_groups = defaultdict(list)
        for ts in timesheets:
            employee_groups[ts.employee_name].append(ts)

        for employee_name, ts_list in employee_groups.items():
            employee_name = escape(employee_name)
            emp_tasks = []
            for ts in ts_list:
                for task in ts.tasks.all():
                    desc_lower = task.description.lower().strip()
                    is_merge = desc_lower.startswith("merge ") or desc_lower.startswith("merge pull request") or "merge branch" in desc_lower
                    if not is_merge:
                        emp_tasks.append((task, ts.date))
            
            if not emp_tasks:
                continue

            emp_total_hours = sum(float(task.hours) for task, _ in emp_tasks)
            emp_total_amount = sum(float(task.amount) for task, _ in emp_tasks)
            
            total_mins = round(emp_total_hours * 60)
            hrs = total_mins // 60
            mins = total_mins % 60
            time_str = f"{hrs}h {mins}m" if mins else f"{hrs}h"
            amt_fmt = '{:,.2f}'.format(emp_total_amount)
            
            grand_hours += emp_total_hours
            grand_amount += emp_total_amount
            
            task_count = len(emp_tasks)
            
            ts_rows += f"""
            <tr style="background:#f7fbfd;border-top:2px solid #e0eff7" class="emp-summary-row" data-emp-name="{employee_name}">
                <td style="padding:10px 16px;font-size:12px;color:#aaa;font-weight:700">{str(sl).zfill(2)}</td>
                <td style="padding:10px 16px;font-size:13px;font-weight:700;color:#111">{employee_name}</td>
                <td style="padding:10px 16px;font-size:13px;color:#555">All Dates</td>
                <td style="padding:10px 16px;font-size:13px;color:#555;text-align:center" class="emp-task-count" data-tasks="{task_count}">{task_count} tasks</td>
                <td style="padding:10px 16px;font-size:13px;text-align:right;font-weight:700;color:#29ABE2" class="emp-time" data-hours="{emp_total_hours}">{time_str}</td>
                <td style="padding:10px 16px;font-size:13px;text-align:right;font-weight:700;color:#111" class="emp-amount" data-amount="{emp_total_amount}">&#8377;{amt_fmt}</td>
            </tr>"""
            
            for task, commit_date in emp_tasks:
                t_mins = round(float(task.hours) * 60)
                t_hrs = t_mins // 60
                t_m = t_mins % 60
                t_time = f"{t_hrs}h {t_m}m" if t_m else f"{t_hrs}h"
                task_amt = '{:,.2f}'.format(float(task.amount))
                ts_rows += f"""
            <tr style="background:#fff" class="commit-row" data-emp-name="{employee_name}">
                <td style="padding:8px 16px;color:#ddd;font-size:11px"></td>
                <td style="padding:8px 16px;padding-left:28px;font-size:13px;color:#555;position:relative;">
                    <span style="color:#29ABE2;margin-right:6px">›</span>{escape(task.description)}
                    <button onclick="removeCommitRow(this)" class="remove-btn" title="Remove from PDF">[Remove]</button>
                </td>
                <td style="padding:8px 16px;font-size:13px;color:#555">{commit_date.strftime('%d %b %Y')}</td>
                <td></td>
                <td style="padding:8px 16px;text-align:right;font-size:12px;color:#888" class="task-time" data-hours="{task.hours}">
                    <input type="text" value="{t_time}" onchange="updateTaskTime(this)" class="time-input" />
                </td>
                <td style="padding:8px 16px;text-align:right;font-size:12px;color:#888" class="task-amount" data-amount="{task.amount}">&#8377;{task_amt}</td>
            </tr>"""
            sl += 1

        if not ts_rows:
            ts_rows = '<tr><td colspan="6" style="padding:32px;text-align:center;color:#ccc;font-size:14px">No timesheets found for this period.</td></tr>'

        total_mins_all = round(grand_hours * 60)
        hrs_all = total_mins_all // 60
        mins_all = total_mins_all % 60
        total_time = f"{hrs_all}h {mins_all}m" if mins_all else f"{hrs_all}h"
        grand_amt_fmt = '{:,.2f}'.format(grand_amount)

        return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>{report_title} – {project_name}</title>
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@300;400;600;700;800&display=swap" rel="stylesheet">
{chrome_css}
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{font-family:'DM Sans',sans-serif;color:#111;font-size:14px;line-height:1.6}}
.ts-sheet{{display:block}}
@media screen{{ .ts-sheet{{padding:12mm 0 8mm}} }}
.ts-pad{{padding:0 40px}}
.ts-title{{display:flex;justify-content:space-between;align-items:flex-end;gap:20px;padding:22px 40px 16px}}
.ts-title h1{{font-family:Arial,"Liberation Sans",sans-serif;font-size:20pt;font-weight:700;text-transform:uppercase;line-height:1.2;color:#111}}
.ts-title .info{{text-align:right;font-size:12px;color:#555;line-height:1.6;white-space:nowrap}}
.ts-sheet .doc-foot{{margin:28px 40px 0}}
.period-bar{{background:#29ABE2;padding:10px 40px;display:flex;justify-content:space-between;align-items:center}}
.period-bar span{{font-size:12px;font-weight:700;color:#fff;text-transform:uppercase;letter-spacing:1px}}
.meta{{display:grid;grid-template-columns:repeat(4,1fr);border-bottom:2px solid #f0f5f8}}
.mc{{padding:16px 24px;border-right:1px solid #f0f5f8}}
.mc:last-child{{border-right:none}}
.ml{{font-size:10px;text-transform:uppercase;letter-spacing:2px;color:#aaa;margin-bottom:4px;font-weight:600}}
.mv{{font-size:14px;font-weight:700;color:#111}}
.sec{{background:#111;margin:28px 40px 0;padding:10px 18px;display:flex;justify-content:space-between;border-radius:5px 5px 0 0}}
.sec span{{font-size:11px;font-weight:700;color:#fff;text-transform:uppercase;letter-spacing:2px}}
.sec small{{font-size:11px;color:#555}}
table{{width:calc(100% - 80px);margin:0 40px;border-collapse:collapse;border:1px solid #e8f0f5;border-top:none}}
thead tr{{background:#f0f7fa}}
thead th{{padding:10px 16px;text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:1.5px;font-weight:700;color:#777;border-bottom:2px solid #29ABE2}}
th.r{{text-align:right}}
th.c{{text-align:center}}
tr{{border-bottom:1px solid #f0f5f8}}
.total-bar{{margin:0 40px 40px;background:#f8fafc;color:#111;padding:18px 24px;display:flex;justify-content:space-between;align-items:center;border:1px solid #e8f0f5;border-top:none;border-radius:0 0 5px 5px}}
.tl{{font-size:10px;text-transform:uppercase;letter-spacing:2px;color:#666;margin-bottom:3px}}
.tv{{font-size:22px;font-weight:800;color:#29ABE2}}
.tv-amt{{font-size:30px;font-weight:800;color:#111}}
.sigs{{margin:0 40px;display:flex;justify-content:space-between;align-items:flex-end}}
.sig-space{{height:44px}}
.sig-line{{border-top:1px solid #ccc;padding-top:7px;font-size:10px;color:#aaa;text-transform:uppercase;letter-spacing:1px}}
.sig-name{{font-size:13px;font-weight:700;color:#111;margin-top:3px}}
.circuit{{position:absolute;top:0;right:200px;width:160px;height:110px;z-index:1;opacity:0.8}}
.remove-btn{{float:right;background:none;border:none;color:#e11d48;cursor:pointer;font-size:11px;font-weight:600;padding:2px 6px;margin-left:10px;border-radius:4px;display:inline-block;transition:all 0.1s ease;}}
.remove-btn:hover{{background:#fee2e2;color:#b91c1c;}}
.time-input{{background:transparent;border:none;color:#888;font-size:12px;text-align:right;width:75px;font-family:inherit;padding:2px 4px;border-bottom:1px dashed transparent;outline:none;}}
.time-input:hover{{border-bottom-color:#ddd;}}
.time-input:focus{{border-bottom-color:#29ABE2;color:#111;background:#f8fafc;}}
@media print{{
  .remove-btn{{display:none!important}}
  .ts-sheet .doc-foot{{position:static;margin:8mm 40px 0}}
}}

</style>
</head>
<body>

<div class="toolbar">
  <div class="tb-left">
    <img class="tb-logo" src="{brand['logo_light_url']}" alt="Tresvance">
    <span class="tb-sep"></span>
    <span class="tb-title">{report_title}<small>{project_name} · {period_label}</small></span>
  </div>
  <div class="tb-actions">
    <a class="tb-btn" href="/admin/home/project/">&larr; Projects</a>
    <button class="tb-btn primary" type="button" onclick="window.print()">Print / Save PDF</button>
  </div>
</div>

<div class="sheet ts-sheet">
<div class="ts-pad">{letterhead}</div>
<div class="ts-title">
  <h1>{report_title}</h1>
  <div class="info">Generated: {generated}<br>{period_label}<br>Currency: INR</div>
</div>

<div class="period-bar">
  <span> &nbsp;{project_name}</span>
  <span>{period_label} &nbsp;·&nbsp; Rate: &#8377;{project.hourly_rate}/hr</span>
</div>

<div class="meta">
  <div class="mc"><div class="ml">Project</div><div class="mv">{project_name}</div></div>
  <div class="mc"><div class="ml">Hourly Rate</div><div class="mv">&#8377;{project.hourly_rate}/hr</div></div>
  <div class="mc"><div class="ml">Total Entries</div><div class="mv">{timesheets.count()} timesheet(s)</div></div>
  <div class="mc"><div class="ml">Total Amount</div><div class="mv" id="meta-total-amount" style="color:#1a6b3a;">&#8377;{grand_amt_fmt}</div></div>
</div>

<div class="sec">
  <span>Timesheet Details</span>
  <small>{timesheets.count()} entries</small>
</div>

<table id="timesheet-table" data-rate="{project.hourly_rate}">
  <thead>
    <tr>
      <th style="width:44px">Sl</th>
      <th>Employee</th>
      <th>Date</th>
      <th class="c">Tasks</th>
      <th class="r">Time Spent</th>
      <th class="r">Amount (&#8377;)</th>
    </tr>
  </thead>
  <tbody>{ts_rows}</tbody>
</table>

<div class="total-bar">
  <div>
    <div class="tl">Total Time Spent</div>
    <div class="tv" id="grand-total-time" data-hours="{grand_hours}">{total_time}</div>
  </div>
  <div style="text-align:right">
    <div class="tl">Total Amount Billable</div>
    <div class="tv-amt" id="grand-total-amount" data-amount="{grand_amount}">&#8377;{grand_amt_fmt}</div>
  </div>
</div>

<div class="sigs">
  {bank_html}
  <div style="width:180px;text-align:right">
    <div style="height:85px;display:flex;justify-content:flex-end;align-items:center;margin-bottom:6px">
      <img src="/static/home/seal.png" alt="Seal" style="height:80px;width:80px;" />
    </div>
    <div class="sig-line" style="text-align:right">Prepared by</div>
    <div class="sig-name" style="text-align:right">Tresvance Softwares</div>
  </div>
</div>

{doc_footer}
</div>

<script>
function parseTimeToHours(str) {{
    str = str.toLowerCase().trim();
    if (!str) return 0;
    
    let hours = 0;
    let mins = 0;
    
    if (str.includes('h') || str.includes('m')) {{
        const hMatch = str.match(/(\\d+\\.?\\d*)\\s*h/);
        const mMatch = str.match(/(\\d+\\.?\\d*)\\s*m/);
        
        if (hMatch) hours = parseFloat(hMatch[1]) || 0;
        if (mMatch) mins = parseFloat(mMatch[1]) || 0;
        
        if (!hMatch && !mMatch) {{
            const val = parseFloat(str) || 0;
            if (str.endsWith('m')) return val / 60;
            return val;
        }}
        return hours + (mins / 60);
    }}
    
    return parseFloat(str) || 0;
}}

function updateTaskTime(input) {{
    const row = input.closest('tr');
    const cell = input.parentElement;
    const empName = row.getAttribute('data-emp-name');
    
    const rawVal = input.value;
    const newHours = parseTimeToHours(rawVal);
    
    const oldHours = parseFloat(cell.getAttribute('data-hours')) || 0;
    const diffHours = newHours - oldHours;
    
    const table = document.getElementById('timesheet-table');
    const hourlyRate = parseFloat(table.getAttribute('data-rate')) || 0;
    const newAmount = newHours * hourlyRate;
    
    const amtCell = row.querySelector('.task-amount');
    const oldAmount = parseFloat(amtCell.getAttribute('data-amount')) || 0;
    const diffAmount = newAmount - oldAmount;
    
    cell.setAttribute('data-hours', newHours.toFixed(2));
    amtCell.setAttribute('data-amount', newAmount.toFixed(2));
    amtCell.innerHTML = `&#8377;${{newAmount.toLocaleString('en-IN', {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }})}}`;
    
    const hrsInt = Math.floor(newHours);
    const minsInt = Math.round((newHours - hrsInt) * 60);
    input.value = minsInt ? `${{hrsInt}}h ${{minsInt}}m` : `${{hrsInt}}h`;
    
    // 1. Update Employee Summary Row
    const summaryRow = document.querySelector(`.emp-summary-row[data-emp-name="${{empName}}"]`);
    if (summaryRow) {{
        const empTimeCell = summaryRow.querySelector('.emp-time');
        const empAmtCell = summaryRow.querySelector('.emp-amount');
        
        let empHours = parseFloat(empTimeCell.getAttribute('data-hours')) || 0;
        let empAmount = parseFloat(empAmtCell.getAttribute('data-amount')) || 0;
        
        empHours = Math.max(0, empHours + diffHours);
        empAmount = Math.max(0, empAmount + diffAmount);
        
        empTimeCell.setAttribute('data-hours', empHours.toFixed(2));
        empAmtCell.setAttribute('data-amount', empAmount.toFixed(2));
        
        const empHrsInt = Math.floor(empHours);
        const empMinsInt = Math.round((empHours - empHrsInt) * 60);
        empTimeCell.innerText = empMinsInt ? `${{empHrsInt}}h ${{empMinsInt}}m` : `${{empHrsInt}}h`;
        empAmtCell.innerHTML = `&#8377;${{empAmount.toLocaleString('en-IN', {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }})}}`;
    }}
    
    // 2. Update Grand Totals
    const grandTimeCell = document.getElementById('grand-total-time');
    const grandAmtCell = document.getElementById('grand-total-amount');
    
    let grandHours = parseFloat(grandTimeCell.getAttribute('data-hours')) || 0;
    let grandAmount = parseFloat(grandAmtCell.getAttribute('data-amount')) || 0;
    
    grandHours = Math.max(0, grandHours + diffHours);
    grandAmount = Math.max(0, grandAmount + diffAmount);
    
    grandTimeCell.setAttribute('data-hours', grandHours.toFixed(2));
    grandAmtCell.setAttribute('data-amount', grandAmount.toFixed(2));
    
    const totalHrsInt = Math.floor(grandHours);
    const totalMinsInt = Math.round((grandHours - totalHrsInt) * 60);
    grandTimeCell.innerText = totalMinsInt ? `${{totalHrsInt}}h ${{totalMinsInt}}m` : `${{totalHrsInt}}h`;
    grandAmtCell.innerHTML = `&#8377;${{grandAmount.toLocaleString('en-IN', {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }})}}`;
    
    // 3. Update Meta Grid
    const metaAmtCell = document.getElementById('meta-total-amount');
    if (metaAmtCell) {{
        metaAmtCell.innerHTML = `&#8377;${{grandAmount.toLocaleString('en-IN', {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }})}}`;
    }}
}}

function removeCommitRow(btn) {{
    const row = btn.closest('tr');
    const empName = row.getAttribute('data-emp-name');
    
    const taskHours = parseFloat(row.querySelector('.task-time').getAttribute('data-hours')) || 0;
    const taskAmount = parseFloat(row.querySelector('.task-amount').getAttribute('data-amount')) || 0;
    
    // 1. Update Employee Summary Row
    const summaryRow = document.querySelector(`.emp-summary-row[data-emp-name="${{empName}}"]`);
    if (summaryRow) {{
        const empTimeCell = summaryRow.querySelector('.emp-time');
        const empAmtCell = summaryRow.querySelector('.emp-amount');
        const empTaskCountCell = summaryRow.querySelector('.emp-task-count');
        
        let empHours = parseFloat(empTimeCell.getAttribute('data-hours')) || 0;
        let empAmount = parseFloat(empAmtCell.getAttribute('data-amount')) || 0;
        let empTasksCount = parseInt(empTaskCountCell.getAttribute('data-tasks')) || 0;
        
        empHours = Math.max(0, empHours - taskHours);
        empAmount = Math.max(0, empAmount - taskAmount);
        empTasksCount = Math.max(0, empTasksCount - 1);
        
        empTimeCell.setAttribute('data-hours', empHours.toFixed(2));
        empAmtCell.setAttribute('data-amount', empAmount.toFixed(2));
        empTaskCountCell.setAttribute('data-tasks', empTasksCount);
        
        const hrsInt = Math.floor(empHours);
        const minsInt = Math.round((empHours - hrsInt) * 60);
        const timeStr = minsInt ? `${{hrsInt}}h ${{minsInt}}m` : `${{hrsInt}}h`;
        
        empTimeCell.innerText = timeStr;
        empAmtCell.innerHTML = `&#8377;${{empAmount.toLocaleString('en-IN', {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }})}}`;
        empTaskCountCell.innerText = `${{empTasksCount}} task${{empTasksCount !== 1 ? 's' : ''}}`;
        
        if (empTasksCount === 0) {{
            summaryRow.remove();
        }}
    }}
    
    // 2. Update Grand Totals
    const grandTimeCell = document.getElementById('grand-total-time');
    const grandAmtCell = document.getElementById('grand-total-amount');
    
    let grandHours = parseFloat(grandTimeCell.getAttribute('data-hours')) || 0;
    let grandAmount = parseFloat(grandAmtCell.getAttribute('data-amount')) || 0;
    
    grandHours = Math.max(0, grandHours - taskHours);
    grandAmount = Math.max(0, grandAmount - taskAmount);
    
    grandTimeCell.setAttribute('data-hours', grandHours.toFixed(2));
    grandAmtCell.setAttribute('data-amount', grandAmount.toFixed(2));
    
    const grandHrsInt = Math.floor(grandHours);
    const grandMinsInt = Math.round((grandHours - grandHrsInt) * 60);
    const grandTimeStr = grandMinsInt ? `${{grandHrsInt}}h ${{grandMinsInt}}m` : `${{grandHrsInt}}h`;
    
    grandTimeCell.innerText = grandTimeStr;
    grandAmtCell.innerHTML = `&#8377;${{grandAmount.toLocaleString('en-IN', {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }})}}`;
    
    // 3. Update Meta Grid
    const metaAmtCell = document.getElementById('meta-total-amount');
    if (metaAmtCell) {{
        metaAmtCell.innerHTML = `&#8377;${{grandAmount.toLocaleString('en-IN', {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }})}}`;
    }}
    
    // 4. Remove row
    row.remove();
}}
</script>

</body></html>"""


# ── Timesheet Admin ────────────────────────────────────────────────────────────
class TimesheetTaskInline(admin.TabularInline):
    model = TimesheetTask
    extra = 0
    readonly_fields = ('amount',)
    fields = ('description', 'hours', 'amount')
    can_delete = False


@admin.register(Timesheet)
class TimesheetAdmin(admin.ModelAdmin):
    list_display = ('employee_name', 'project', 'date', 'total_hours', 'hourly_rate_display', 'total_amount_display', 'submitted_at')
    list_filter = ('project', 'date', 'employee_name')
    search_fields = ('employee_name', 'project__name')
    readonly_fields = ('total_hours', 'total_amount', 'hourly_rate', 'submitted_at')
    inlines = [TimesheetTaskInline]
    date_hierarchy = 'date'
    fieldsets = (
        ('Employee', {'fields': ('employee_name', 'date')}),
        ('Project & Billing', {'fields': ('project', 'hourly_rate')}),
        ('Totals', {'fields': ('total_hours', 'total_amount', 'submitted_at')}),
    )

    def hourly_rate_display(self, obj):
        return format_html('₹{}/hr', obj.hourly_rate)
    hourly_rate_display.short_description = 'Rate'

    def total_amount_display(self, obj):
        amount = '{:,.2f}'.format(obj.total_amount)
        return format_html('<strong style="color:#1a6b3a;">₹{}</strong>', amount)
    total_amount_display.short_description = 'Amount'
    total_amount_display.admin_order_field = 'total_amount'


@admin.register(BankAccount)
class BankAccountAdmin(admin.ModelAdmin):
    list_display = ('name', 'bank_name', 'branch', 'account_number', 'ifsc_code', 'swift_code')
    search_fields = ('name', 'bank_name', 'branch', 'account_number')


# Task, Developer and task timesheet admin: see work_admin.py (imported below).


@admin.register(ChangeRequest)
class ChangeRequestAdmin(admin.ModelAdmin):
    list_display = (
        'ref_id_display',
        'project',
        'client_name',
        'request_date',
        'status',
        'billing_display',
        'assigned_developer',
        'client_report_button',
    )
    list_filter = ('project', 'billing_type', 'status', 'request_date')
    search_fields = ('title', 'client_name', 'client_email', 'description', 'technical_scope', 'assigned_developer', 'project__name')
    date_hierarchy = 'request_date'
    readonly_fields = ('costing_links', 'tasks_panel', 'tasks_list')

    fieldsets = (
        ('Project & Client Details', {
            'fields': ('project', 'client_name', 'client_email', 'requested_by_contact', 'request_date')
        }),
        ('Scope of Work (Client Changes & Updates)', {
            'fields': ('description', 'technical_scope'),
            'description': 'Enter requested updates point by point (each new line will appear as a numbered point in the report).'
        }),
        ('Developer Assignment & Timeline', {
            'fields': ('assigned_developer', 'estimated_hours', 'target_completion_date'),
            'description': 'Developer assigned to execute changes, estimated effort and target delivery date.'
        }),
        ('Costing & Billing', {
            'fields': ('billing_type', 'billing_note', 'costing_links'),
            'description': 'Chargeable change requests are costed, quoted and invoiced in Quotation &amp; Estimation. '
                           'Free change requests are still costed (cost absorbed) but never invoiced.'
        }),
        ('Status & Client Approval', {
            'fields': ('status', 'priority', 'client_approved_by', 'client_approval_date'),
        }),
    )

    def get_fieldsets(self, request, obj=None):
        fieldsets = list(super().get_fieldsets(request, obj))
        if obj is not None:
            # Only users who can add tasks get the "Make tasks" button.
            field = 'tasks_panel' if request.user.has_perm('home.add_task') else 'tasks_list'
            fieldsets.insert(2, ('Tasks', {
                'fields': (field,),
                'description': 'Make each requested change a separate task, then add developers on each task.',
            }))
        return fieldsets

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(task_count=Count('tasks', distinct=True))

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path('<int:cr_id>/report/', self.admin_site.admin_view(self.change_request_client_report), name='changerequest_client_report'),
            path('<int:cr_id>/report.pdf', self.admin_site.admin_view(self.change_request_report_pdf), name='changerequest_report_pdf'),
            path('<int:cr_id>/email/', self.admin_site.admin_view(self.change_request_email), name='changerequest_email'),
            path('<int:cr_id>/make-tasks/', self.admin_site.admin_view(self.make_tasks), name='changerequest_make_tasks'),
        ]
        return custom + urls

    def make_tasks(self, request, cr_id):
        return make_tasks_view(self, request, cr_id)

    def tasks_panel(self, obj):
        return tasks_panel(obj, can_add=True) if obj and obj.pk else ""
    tasks_panel.short_description = 'Tasks'

    def tasks_list(self, obj):
        return tasks_panel(obj, can_add=False) if obj and obj.pk else ""
    tasks_list.short_description = 'Tasks'

    def ref_id_display(self, obj):
        return format_html('<strong style="color:#1ABCF8;white-space:nowrap;">{}</strong>', obj.ref)
    ref_id_display.short_description = 'Ref ID'
    ref_id_display.admin_order_field = 'id'

    def billing_display(self, obj):
        if obj.is_free:
            return format_html('<span style="color:#bc8cff;font-weight:700;">{}</span>', 'Free')
        return format_html('<span style="color:#58a6ff;font-weight:700;">{}</span>', 'Chargeable')
    billing_display.short_description = 'Billing'
    billing_display.admin_order_field = 'billing_type'

    def costing_links(self, obj):
        if not obj or not obj.pk:
            return "Save the change request first, then cost it."
        rows = []
        for q in obj.quotations.order_by('-quote_date', '-id'):
            amount = 'Free' if obj.is_free else f"₹{inr(q.grand_total)}"
            rows.append(format_html(
                '<div style="margin:2px 0"><a href="{}"><b>{}</b></a> · {} · {}</div>',
                reverse('admin:quotation_builder_edit', args=[q.pk]), q.ref, q.get_status_display(), amount,
            ))
        if rows:
            action = format_html('<a class="button" href="{}?change_request={}&amp;new=1">{}</a>',
                                 reverse('admin:quotation_builder_new'), obj.pk, 'New quotation version')
        else:
            rows.append(format_html('<div>{}</div>', 'Not costed yet.'))
            action = format_html('<a class="button" href="{}?change_request={}">{}</a>',
                                 reverse('admin:quotation_builder_new'), obj.pk, 'Cost & quote this change')
        report = format_html('<a class="button" href="{}" target="_blank">{}</a>',
                             reverse('admin:changerequest_client_report', args=[obj.pk]), 'Client report')
        email = format_html('<a class="button" href="{}">{}</a>',
                            reverse('admin:changerequest_email', args=[obj.pk]), 'Email to client')
        sent = obj.client_emails.all()
        last = sent.first()
        emailed = (format_html('<div style="margin-top:6px;color:#3fb950;">Emailed to the client {} time{} · last on {} to {}</div>',
                               sent.count(), '' if sent.count() == 1 else 's', last.sent_local, last.to)
                   if last else format_html('<div style="margin-top:6px;color:#8b949e;">{}</div>', 'Not emailed to the client yet.'))
        return format_html('{}<div style="margin-top:8px;display:flex;gap:8px">{} {} {}</div>{}',
                           mark_safe(''.join(rows)), action, report, email, emailed)
    costing_links.short_description = 'Quotations'

    def client_report_button(self, obj):
        has_quote = obj.quotations.exists()
        count = getattr(obj, 'task_count', 0)
        return format_html(
            '<span style="display:flex;flex-wrap:wrap;gap:6px;max-width:210px;white-space:nowrap">'
            '<a href="{}?change_request={}" style="background:#1f6fb2;color:#fff;padding:5px 10px;border-radius:4px;'
            'text-decoration:none;font-size:11px;font-weight:700;">{}</a>'
            '<a href="{}" target="_blank" style="border:1px solid #3a475b;color:#e6edf3;padding:4px 10px;border-radius:4px;'
            'text-decoration:none;font-size:11px;font-weight:700;">Client Report</a>'
            '<a href="{}" style="border:1px solid #238636;color:#3fb950;padding:4px 10px;border-radius:4px;'
            'text-decoration:none;font-size:11px;font-weight:700;">{}</a></span>',
            reverse('admin:quotation_builder_new'), obj.pk, 'Costing' if has_quote else 'Cost & quote',
            reverse('admin:changerequest_client_report', args=[obj.pk]),
            reverse('admin:changerequest_make_tasks', args=[obj.pk]),
            f'Tasks ({count})' if count else 'Make tasks',
        )
    client_report_button.short_description = 'Actions'

    def change_request_client_report(self, request, cr_id):
        cr = ChangeRequest.objects.select_related('project').filter(pk=cr_id).first()
        if not cr:
            return HttpResponse("Change Request not found.", status=404)
        if not self.has_view_permission(request, cr):
            raise PermissionDenied
        report = change_request_report(cr)
        ctx = {
            **self.admin_site.each_context(request),
            **report,
            'can_quote': request.user.has_perm('home.add_quotation'),
            'share': cr_share.cr_share(cr, request.user, report['wa_message']),
        }
        return TemplateResponse(request, "admin/home/reports/change_request.html", ctx)

    def change_request_email(self, request, cr_id):
        return cr_share.cr_email_view(self, request, cr_id)

    def change_request_report_pdf(self, request, cr_id):
        """The client report as a PDF file (attached when sharing on WhatsApp). ?download=1 saves it."""
        import io
        from django.http import FileResponse
        from .cr_pdf import change_request_pdf, filename  # ReportLab is only loaded when a PDF is made

        cr = ChangeRequest.objects.select_related('project').filter(pk=cr_id).first()
        if not cr:
            return HttpResponse("Change Request not found.", status=404)
        if not self.has_view_permission(request, cr):
            raise PermissionDenied
        response = FileResponse(io.BytesIO(change_request_pdf(cr)), content_type='application/pdf',
                                as_attachment=request.GET.get('download') == '1', filename=filename(cr))
        response['Cache-Control'] = 'private, no-store'
        response['X-Content-Type-Options'] = 'nosniff'
        return response


@admin.register(ClientEmail)
class ClientEmailAdmin(admin.ModelAdmin):
    """Log of documents emailed to clients (sent from the change request and statement pages)."""
    list_display = ('sent', 'kind', 'project', 'change_request', 'to', 'subject', 'sent_by')
    list_filter = ('kind', 'project')
    search_fields = ('to', 'cc', 'subject', 'project__name')
    date_hierarchy = 'sent_at'
    list_select_related = ('project', 'change_request')
    readonly_fields = ('kind', 'project', 'change_request', 'period', 'to', 'cc', 'subject', 'attachment', 'sent_by', 'sent')
    fields = readonly_fields

    @admin.display(description='Sent', ordering='sent_at')
    def sent(self, obj):
        return obj.sent_local

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


# Project Estimator & Quotation screens (registers QuotationAdmin)
from . import quotation_admin  # noqa: E402,F401
# Tasks emailed to developers and their task timesheets (registers Task, Developer, TaskWorkLog)
from . import work_admin  # noqa: E402,F401
# PDFs stored with a project: old quotations, pricing, invoices (registers ProjectDocument)
from . import document_admin  # noqa: E402,F401

admin.site.site_header = "Tresvance Softwares Admin"
# "View site" in the admin header opens the public Projects page (the React frontend at "/").
admin.site.site_url = "/"

admin.site.site_title = "Tresvance Admin Portal"
admin.site.index_title = "Project Tracker Admin"