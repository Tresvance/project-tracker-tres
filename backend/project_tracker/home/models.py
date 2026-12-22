import re
from django.db import models
from datetime import date as dt

_POINT_MARKER = re.compile(r"^\s*(?:\d+[.)]|[•\-*>])\s+")


def _strip_point_marker(text):
    """'1. Add WhatsApp button' -> 'Add WhatsApp button'."""
    return _POINT_MARKER.sub("", text, count=1).strip()



class DeployScript(models.Model):
    project = models.ForeignKey(
        "Project", on_delete=models.CASCADE, related_name="deploy_scripts"
    )
    label = models.CharField(
        max_length=100,
        help_text='Short name, e.g. "Full deploy (web+admin)" or "Frontend only"',
    )
    command = models.CharField(
        max_length=500,
        help_text='Shell command to run, e.g. "bash /opt/Qpet/deploy_simple.sh"',
    )
    interactive = models.BooleanField(
        default=False,
        help_text='Check if this script is interactive and requires parameters (branch, services, migrations) to be asked before executing.'
    )

    def __str__(self):
        return self.label

    class Meta:
        ordering = ["id"]


class Project(models.Model):
    MODE_CHOICES = [("DEV", "Development"), ("PROD", "Production"), ("MAINT", "Maintenance")]

    name        = models.CharField(max_length=200)
    mode        = models.CharField(max_length=10, choices=MODE_CHOICES, default="DEV")
    version     = models.CharField(max_length=50, blank=True)
    is_visible_in_list = models.BooleanField(
        default=True,
        verbose_name="Visible in Project List",
        help_text="Show this project on the frontend project list page."
    )
    url         = models.URLField(blank=True)
    links       = models.JSONField(
        default=list,
        blank=True,
        help_text="Multiple links such as Test Server, Development Link, Production, etc. Format: [{'title': '...', 'url': '...', 'env': 'test'}]"
    )
    remarks     = models.TextField(blank=True)
    hourly_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    test_deploy_command = models.CharField(
        max_length=500,
        blank=True,
        help_text='Shell command to run on the VPS to deploy to the TEST server. '
                   'e.g. "cd /opt/Qpet-test && ./deploy_qpet_test.sh". Leave blank to hide the Test Deploy button.',
    )
    test_deploy_interactive = models.BooleanField(
        default=False,
        help_text='Check if the test deploy command is interactive and requires parameters (branch, services, migrations) to be asked.'
    )

    deploy_command = models.CharField(
        max_length=500,
        blank=True,
        help_text='Shell command to run on the VPS to deploy this project. '
                   'e.g. "cd /opt/Qpet && ./deploy_qpet.sh". Leave blank to hide the Deploy button.',
    )


    active_deploy_script = models.ForeignKey(
        DeployScript,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="Pick which deploy script runs when the Deploy button is clicked.",
    )

    def __str__(self):
        return self.name

    class Meta:
        ordering = ["name"]

    # ── GitHub integration ──────────────────────────────────────────────────
    github_repo = models.CharField(
        max_length=200,
        blank=True,
        help_text='GitHub repo in "owner/repo" format, e.g. myorg/myrepo',
    )
    # Tiered churn thresholds (lines changed → hours)
    churn_tiny   = models.PositiveIntegerField(default=30,  help_text="Lines ≤ this → 0.17 hrs (10 mins) (tiny commit)")
    churn_small  = models.PositiveIntegerField(default=100, help_text="Lines ≤ this → 0.25 hrs (15 mins) (small commit)")
    churn_medium = models.PositiveIntegerField(default=300, help_text="Lines ≤ this → 1.5 hrs  (medium commit)")
    churn_large  = models.PositiveIntegerField(default=600, help_text="Lines ≤ this → 3.0 hrs  (large commit)")
    # Anything above churn_large → 6.0 hrs (huge commit)

    def churn_to_hours(self, churn: int) -> float:
        """Convert lines-changed count to estimated hours: 20 seconds per line (capped at 8.0 hours)."""
        hours = (churn * 20) / 3600
        return round(min(hours, 8.0), 2)

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        old_rate = None
        if not is_new:
            try:
                old_rate = Project.objects.get(pk=self.pk).hourly_rate
            except Project.DoesNotExist:
                pass
                
        if not self.url and self.links and isinstance(self.links, list) and len(self.links) > 0:
            first_url = self.links[0].get('url') if isinstance(self.links[0], dict) else None
            if first_url:
                self.url = first_url
        elif self.url and (not self.links or len(self.links) == 0):
            self.links = [{'title': 'Production', 'url': self.url, 'env': 'prod'}]

        super().save(*args, **kwargs)
        
        if old_rate is not None and old_rate != self.hourly_rate:
            # Hourly rate changed! Update all associated timesheets and tasks in bulk
            self.timesheets.all().update(hourly_rate=self.hourly_rate)
            
            from django.db.models import F
            TimesheetTask.objects.filter(timesheet__project=self).update(
                amount=F('hours') * self.hourly_rate
            )
            
            # Recalculate timesheet totals in bulk
            self.timesheets.all().update(
                total_amount=F('total_hours') * self.hourly_rate
            )

    class Meta:
        ordering = ["name"]


class ProjectLink(models.Model):
    ENV_CHOICES = [
        ("prod", "Production (Live)"),
        ("test", "Test Server"),
        ("dev", "Development"),
        ("staging", "Staging"),
        ("other", "Other / Custom"),
    ]

    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, related_name="project_links"
    )
    env = models.CharField(
        max_length=20,
        choices=ENV_CHOICES,
        default="test",
        verbose_name="Environment",
        help_text="Environment type for badge styling (e.g. Test, Dev, Production)",
    )
    title = models.CharField(
        max_length=150,
        help_text='Display name, e.g. "Live / Production", "Test Server", "Development"',
    )
    url = models.URLField(
        max_length=500,
        help_text="Target URL, e.g. https://test.bmce.ac.in/",
    )
    remarks = models.CharField(
        max_length=300,
        blank=True,
        verbose_name="Remarks / Notes",
        help_text='Remarks / notes for this link, e.g. "QA testing build v2.4", "Local port 3000"',
    )

    class Meta:
        ordering = ["id"]
        verbose_name = "Project Environment Link"
        verbose_name_plural = "Project Environments & Links"

    def __str__(self):
        return f"{self.project.name} - {self.title} ({self.get_env_display()})"


class Timesheet(models.Model):
    SOURCE_CHOICES = [("MANUAL", "Manual"), ("GITHUB_COMMIT", "GitHub Commit"), ("GITHUB_PR", "GitHub PR Merge")]

    project       = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="timesheets")
    employee_name = models.CharField(max_length=100)
    date          = models.DateField()
    hourly_rate   = models.DecimalField(max_digits=10, decimal_places=2)
    total_hours   = models.DecimalField(max_digits=8,  decimal_places=2, default=0)
    total_amount  = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    submitted_at  = models.DateTimeField(auto_now_add=True)

    # ── GitHub metadata ─────────────────────────────────────────────────────
    source        = models.CharField(max_length=20, choices=SOURCE_CHOICES, default="MANUAL")
    github_sha    = models.CharField(max_length=40, blank=True, help_text="Commit SHA (for commit entries)")
    github_pr_number = models.PositiveIntegerField(null=True, blank=True, help_text="PR number (for PR entries)")
    hours_overridden = models.BooleanField(default=False, help_text="Admin manually adjusted auto hours")

    def __str__(self):
        return f"{self.employee_name} — {self.project} — {self.date}"

    def save(self, *args, **kwargs):
        if not self.hourly_rate and self.project:
            self.hourly_rate = self.project.hourly_rate
        super().save(*args, **kwargs)

    class Meta:
        ordering = ["-date", "-submitted_at"]
        verbose_name = "GitHub Timesheet"
        verbose_name_plural = "GitHub Timesheets"


class TimesheetTask(models.Model):
    timesheet   = models.ForeignKey(Timesheet, on_delete=models.CASCADE, related_name="tasks")
    description = models.TextField()
    hours       = models.DecimalField(max_digits=6, decimal_places=2)
    amount      = models.DecimalField(max_digits=10, decimal_places=2)
    github_sha  = models.CharField(max_length=40, blank=True, help_text="Commit SHA")

    def __str__(self):
        return self.description[:60]

    def save(self, *args, **kwargs):
        # Calculate amount based on hours and timesheet's hourly rate
        rate = self.timesheet.hourly_rate if self.timesheet else 0
        self.amount = round(float(self.hours) * float(rate), 2)
        super().save(*args, **kwargs)
        
        # Recalculate totals on parent timesheet
        if self.timesheet:
            from django.db.models import Sum
            totals = self.timesheet.tasks.aggregate(total_h=Sum('hours'), total_a=Sum('amount'))
            self.timesheet.total_hours = totals['total_h'] or 0
            self.timesheet.total_amount = totals['total_a'] or 0
            self.timesheet.save(update_fields=['total_hours', 'total_amount'])

    def delete(self, *args, **kwargs):
        timesheet = self.timesheet
        super().delete(*args, **kwargs)
        if timesheet:
            from django.db.models import Sum
            totals = timesheet.tasks.aggregate(total_h=Sum('hours'), total_a=Sum('amount'))
            timesheet.total_hours = totals['total_h'] or 0
            timesheet.total_amount = totals['total_a'] or 0
            timesheet.save(update_fields=['total_hours', 'total_amount'])


class BankAccount(models.Model):
    name           = models.CharField(max_length=150, verbose_name="Account Holder Name")
    bank_name      = models.CharField(max_length=150, verbose_name="Bank Name")
    branch         = models.CharField(max_length=150, blank=True, verbose_name="Branch Name")
    account_number = models.CharField(max_length=50, verbose_name="Account Number")
    ifsc_code      = models.CharField(max_length=20, verbose_name="IFSC Code")
    swift_code     = models.CharField(max_length=20, blank=True, verbose_name="SWIFT Code")

    def __str__(self):
        return f"{self.name} — {self.bank_name}"

    class Meta:
        ordering = ["name"]
        verbose_name = "Bank Account"
        verbose_name_plural = "Bank Accounts"


class Task(models.Model):
    PRIORITY_CHOICES = [
        ("Low", "Low"),
        ("Medium", "Medium"),
        ("High", "High"),
        ("Critical", "Critical"),
    ]
    STATUS_CHOICES = [
        ("To Do", "To Do"),
        ("In Progress", "In Progress"),
        ("Testing", "Testing"),
        ("Completed", "Completed"),
    ]

    name = models.CharField(max_length=250)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="tasks_list")
    change_request = models.ForeignKey(
        "ChangeRequest", on_delete=models.SET_NULL, null=True, blank=True, related_name="tasks",
        help_text="The change request this task was made from.",
    )
    milestone = models.CharField(max_length=150, blank=True)
    description = models.TextField(blank=True)
    checklist = models.JSONField(default=list, blank=True)
    assigned_to = models.CharField(
        max_length=150, blank=True,
        help_text="Filled in from the developers assigned below.",
    )
    assigned_by = models.CharField(max_length=150, default="Jibin Jose")
    priority = models.CharField(max_length=20, choices=PRIORITY_CHOICES, default="Low")
    due_date = models.DateField(null=True, blank=True)
    estimated_hours = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    status = models.CharField(max_length=50, choices=STATUS_CHOICES, default="To Do")
    tags = models.JSONField(default=list, blank=True)
    actual_hours = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    comments = models.JSONField(default=list, blank=True)
    activity_log = models.JSONField(default=list, blank=True)
    attachments = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Task"
        verbose_name_plural = "Tasks"


class ChangeRequest(models.Model):
    STATUS_CHOICES = [
        ("Draft", "Draft"),
        ("Shared with Client", "Shared with Client"),
        ("Client Approved", "Client Approved"),
        ("In Development", "In Development"),
        ("Completed", "Completed"),
        ("Rejected", "Rejected"),
    ]
    PRIORITY_CHOICES = [
        ("Low", "Low"),
        ("Medium", "Medium"),
        ("High", "High"),
        ("Critical", "Critical"),
    ]
    BILLING_CHOICES = [
        ("CHARGEABLE", "Chargeable"),
        ("FREE", "Free of charge"),
    ]

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="change_requests")
    title = models.CharField(max_length=250, blank=True, help_text="Optional summary title")
    client_name = models.CharField(max_length=150, help_text="Client Organization / Company Name")
    client_email = models.EmailField(blank=True, help_text="Client contact email")
    requested_by_contact = models.CharField(max_length=150, blank=True, help_text="Client contact person name")
    request_date = models.DateField(default=dt.today, help_text="Date request was submitted by client")
    
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default="Draft")
    priority = models.CharField(max_length=20, choices=PRIORITY_CHOICES, default="Medium")
    assigned_developer = models.CharField(max_length=150, blank=True, help_text="Developer or team member assigned")
    
    description = models.TextField(help_text="Detailed description of changes requested by the client")
    technical_scope = models.TextField(blank=True, help_text="Developer technical implementation scope and notes")
    estimated_hours = models.DecimalField(max_digits=6, decimal_places=2, default=0, help_text="Estimated development effort in hours")
    target_completion_date = models.DateField(null=True, blank=True, help_text="Target completion date for development")
    
    client_approved_by = models.CharField(max_length=150, blank=True, help_text="Name of person approving from client side")
    client_approval_date = models.DateField(null=True, blank=True, help_text="Date approved by client")

    billing_type = models.CharField(
        max_length=12, choices=BILLING_CHOICES, default="CHARGEABLE",
        help_text="Chargeable changes are costed and invoiced. Free changes are never invoiced.",
    )
    billing_note = models.CharField(
        max_length=255, blank=True,
        help_text='Optional, printed on the client report, e.g. "Covered under the free support period".',
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        if not self.title and self.description:
            first_line = self.description.strip().split('\n')[0]
            self.title = _strip_point_marker(first_line)[:100]
        elif not self.title:
            self.title = "Client Change Request"
        old_billing = None
        if self.pk:
            old_billing = ChangeRequest.objects.filter(pk=self.pk).values_list("billing_type", flat=True).first()
        super().save(*args, **kwargs)
        if old_billing is not None and old_billing != self.billing_type:
            # A free change request is priced at zero: refresh the saved totals of its quotations.
            for q in self.quotations.all():
                q.save()

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.pk and self.billing_type == "FREE" and Invoice.objects.filter(
                quotation__change_request=self).exclude(status="CANCELLED").exists():
            raise ValidationError({"billing_type": "This change request already has invoices. "
                                                   "Cancel them before making it free of charge."})

    @property
    def ref(self):
        return f"TRES-CR-{self.pk:04d}" if self.pk else "TRES-CR-NEW"

    @property
    def is_free(self):
        return self.billing_type == "FREE"

    @property
    def display_title(self):
        """The title without a leading list marker ("1. ", "- "), as printed on reports."""
        return _strip_point_marker(self.title or "") or "Client Change Request"

    def __str__(self):
        return f"{self.ref} — {self.client_name}"

    class Meta:
        ordering = ["-request_date", "-created_at"]
        verbose_name = "Change Request"
        verbose_name_plural = "Change Requests"


from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver

@receiver([post_save, post_delete], sender=ProjectLink)
def sync_project_links_field(sender, instance, **kwargs):
    project = instance.project
    all_links = project.project_links.all().order_by('id')
    serialized = [
        {
            'title': l.title,
            'url': l.url,
            'env': l.env,
            'note': l.remarks,
            'remarks': l.remarks,
        }
        for l in all_links
    ]
    Project.objects.filter(pk=project.pk).update(links=serialized)


# ── Project Estimator & Quotation ──────────────────────────────────────────────
def _default_quote_terms():
    return [
        {"heading": "Project Timeline", "content": "6 – 8 working weeks from date of advance payment."},
        {"heading": "Domain", "content": "Not included in this quote. Client to provide their own domain."},
        {"heading": "Content", "content": "Client to provide required brand assets and must verify it."},
        {"heading": "Post Launch Support", "content": "100 days free support after launch for bug fixes."},
        {"heading": "Quote Validity", "content": "This quotation is valid for 30 days from the date of issue."},
    ]


def _default_additional_features():
    return [
        "SSL secured website (HTTPS)",
        "SEO optimized page & URL structure",
        "Fully mobile-responsive design (all breakpoints)",
    ]


def _default_client_responsibilities():
    return [
        "Provide company content, logo and brand details for the project.",
        "Provide the domain name and hosting / server access details needed for deployment.",
        "Review each milestone and share consolidated feedback within 3 working days.",
        "Ensure timely renewal of the domain and hosting plan to maintain uninterrupted service.",
    ]


def _default_payment_stages():
    return [
        {"name": "Advance", "description": "payable on acceptance of this quotation, before work begins", "share": 50},
        {"name": "Balance", "description": "payable on completion of the project, before final deployment / go-live",
         "share": 50},
    ]


class Quotation(models.Model):
    PROJECT_TYPE_CHOICES = [
        ("WEBSITE", "Website Development"),
        ("WEB_APP", "Web Application"),
        ("ECOMMERCE", "E-Commerce Platform"),
        ("ERP", "ERP / Business Software"),
        ("MOBILE", "Mobile App Development"),
        ("CUSTOM", "Custom Software Development"),
        ("OTHER", "Other"),
    ]
    STATUS_CHOICES = [
        ("DRAFT", "Draft"),
        ("SENT", "Sent to Client"),
        ("ACCEPTED", "Accepted"),
        ("REJECTED", "Rejected"),
    ]
    ROUND_CHOICES = [(0, "No rounding"), (100, "Nearest ₹100"), (500, "Nearest ₹500"), (1000, "Nearest ₹1,000"), (5000, "Nearest ₹5,000")]
    KIND_CHOICES = [
        ("PROJECT", "Project quotation"),
        ("CHANGE_REQUEST", "Change request quotation"),
    ]

    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default="PROJECT")
    change_request = models.ForeignKey(
        "ChangeRequest", on_delete=models.SET_NULL, null=True, blank=True, related_name="quotations",
        help_text="The change request this quotation costs",
    )

    # Client & project
    quote_ref = models.CharField(max_length=60, blank=True, help_text="Leave blank to auto-generate (TRES0057, TRES0058, ...)")
    client_name = models.CharField(max_length=200)
    client_contact = models.CharField(max_length=150, blank=True, help_text="Contact person")
    client_email = models.CharField(max_length=150, blank=True)
    client_phone = models.CharField(max_length=40, blank=True)
    client_address = models.TextField(blank=True)
    project_title = models.CharField(max_length=200, blank=True, help_text='e.g. "Corporate Website" or "Inventory ERP"')
    project_type = models.CharField(max_length=20, choices=PROJECT_TYPE_CHOICES, default="WEBSITE")
    custom_project_type = models.CharField(max_length=120, blank=True)
    project = models.ForeignKey(
        Project, on_delete=models.SET_NULL, null=True, blank=True, related_name="quotations",
        help_text="Optional: link to an existing project",
    )
    quote_date = models.DateField(default=dt.today)
    validity_days = models.PositiveIntegerField(default=30)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="DRAFT")
    prepared_by = models.CharField(max_length=150, default="Tresvance Softwares")

    # Internal costing (never shown to the client)
    team_lines = models.JSONField(default=list, blank=True, help_text="[{module, member, hours, rate}]")
    other_costs = models.JSONField(default=list, blank=True, help_text="[{item, amount, show}]")
    contingency_pct = models.DecimalField(max_digits=6, decimal_places=2, default=10)
    profit_pct = models.DecimalField(max_digits=6, decimal_places=2, default=30)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    gst_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    round_to = models.PositiveIntegerField(choices=ROUND_CHOICES, default=0)
    internal_notes = models.TextField(blank=True)

    # Client-facing quotation content
    overview = models.TextField(blank=True, help_text="Project overview paragraph. Leave blank for the standard text.")
    scope_sections = models.JSONField(default=list, blank=True, help_text="[{title, description, items: [..]}]")
    additional_features = models.JSONField(default=_default_additional_features, blank=True)
    terms = models.JSONField(default=_default_quote_terms, blank=True)
    amc_line = models.CharField(max_length=255, blank=True)
    document_title = models.CharField(
        max_length=200, blank=True,
        help_text='Main heading, e.g. "WEBSITE DESIGN & DEVELOPMENT". Leave blank to use the project type.',
    )
    service_type = models.CharField(max_length=150, blank=True, help_text="Leave blank to use the project type")
    technical_features = models.TextField(blank=True, help_text="Paragraph printed under Technical Features")
    client_responsibilities = models.JSONField(default=_default_client_responsibilities, blank=True)
    summary_single = models.BooleanField(
        default=False, help_text="Show the commercial summary as one line instead of one line per module",
    )
    summary_title = models.CharField(max_length=200, blank=True)
    summary_description = models.TextField(blank=True)
    price_notes = models.JSONField(
        default=dict, blank=True, help_text="{line name: description} printed under each commercial summary line",
    )
    commercial_note = models.CharField(max_length=500, blank=True, help_text="Note printed under the total")
    payment_stages = models.JSONField(default=_default_payment_stages, blank=True, help_text="[{name, description, share}]")
    payment_note = models.CharField(max_length=500, blank=True, help_text="Leave blank for the standard advance note")
    closing_note = models.CharField(max_length=500, blank=True, help_text="Leave blank for the standard closing lines")

    # Cached totals (recomputed on every save, used by the list screen)
    total_hours = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    dev_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    total_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    profit_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    grand_total = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    margin_on_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-quote_date", "-id"]
        verbose_name = "Quotation & Estimate"
        verbose_name_plural = "Quotations & Estimates"

    def __str__(self):
        return f"{self.ref} — {self.client_name}"

    @property
    def ref(self):
        if self.quote_ref:
            return self.quote_ref
        return f"TRES-QT-{self.pk:04d}" if self.pk else "New"

    @classmethod
    def next_quote_ref(cls):
        import re
        from .branding import QUOTE_FIRST_NUMBER, QUOTE_PREFIX
        pattern = re.compile(r"^%s(\d+)$" % re.escape(QUOTE_PREFIX))
        last = QUOTE_FIRST_NUMBER - 1
        refs = list(cls.objects.filter(quote_ref__startswith=QUOTE_PREFIX).values_list("quote_ref", flat=True))
        # Old quotations uploaded as PDF used numbers from the same series.
        refs += ProjectDocument.objects.filter(reference__startswith=QUOTE_PREFIX).values_list("reference", flat=True)
        for ref in refs:
            m = pattern.match(ref)
            if m:
                last = max(last, int(m.group(1)))
        return f"{QUOTE_PREFIX}{last + 1:04d}"

    @property
    def is_change_request(self):
        return self.kind == "CHANGE_REQUEST"

    @property
    def is_free(self):
        """A free change request is costed internally but priced at zero and never invoiced."""
        return self.is_change_request and self.change_request_id is not None and self.change_request.is_free

    @property
    def project_type_label(self):
        if self.project_type == "OTHER" and self.custom_project_type:
            return self.custom_project_type
        return self.get_project_type_display()

    def calculate(self):
        from .quotation_calc import compute_quotation
        return compute_quotation(
            self.team_lines, self.other_costs, self.contingency_pct, self.profit_pct,
            self.discount_amount, self.gst_pct, self.round_to,
            free=self.is_free, payment_stages=self.payment_stages,
        )

    def save(self, *args, **kwargs):
        from decimal import Decimal
        if not self.quote_ref:
            self.quote_ref = Quotation.next_quote_ref()
        c = self.calculate()
        self.total_hours = Decimal(str(c["total_hours"]))
        self.dev_cost = Decimal(str(c["dev_cost"]))
        self.total_cost = Decimal(str(c["total_cost"]))
        self.profit_amount = Decimal(str(c["net_profit"]))
        self.grand_total = Decimal(str(c["grand_total"]))
        # A discount close to the full price can make the % huge; keep it in the column.
        self.margin_on_price = Decimal(str(max(-999999.0, min(999999.0, c["margin_on_price"]))))
        super().save(*args, **kwargs)


class Invoice(models.Model):
    """An invoice raised against a quotation: one per payment stage, or for the balance."""
    STATUS_CHOICES = [
        ("UNPAID", "Unpaid"),
        ("PAID", "Paid"),
        ("CANCELLED", "Cancelled"),
    ]

    number = models.CharField(max_length=30, unique=True)
    quotation = models.ForeignKey(Quotation, on_delete=models.PROTECT, related_name="invoices")
    stage_index = models.IntegerField(null=True, blank=True, help_text="Payment stage billed (blank = balance)")
    title = models.CharField(max_length=200)
    invoice_date = models.DateField(default=dt.today)
    due_date = models.DateField(null=True, blank=True)

    # Client details are copied so the invoice never changes when the quotation is edited.
    client_name = models.CharField(max_length=200)
    client_contact = models.CharField(max_length=150, blank=True)
    client_email = models.CharField(max_length=150, blank=True)
    client_phone = models.CharField(max_length=40, blank=True)
    client_address = models.TextField(blank=True)

    lines = models.JSONField(default=list, blank=True, help_text="[{description, detail, amount}]")
    subtotal = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    gst_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    gst_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=18, decimal_places=2, default=0)

    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="UNPAID")
    paid_on = models.DateField(null=True, blank=True)
    payment_ref = models.CharField(max_length=120, blank=True, help_text="UTR / transaction reference")
    notes = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-invoice_date", "-id"]
        verbose_name = "Invoice"
        verbose_name_plural = "Invoices"

    def __str__(self):
        return f"{self.number} — {self.client_name}"

    @classmethod
    def next_number(cls):
        import re
        from .branding import INVOICE_PREFIX
        pattern = re.compile(r"^%s(\d+)$" % re.escape(INVOICE_PREFIX))
        last = 0
        for number in cls.objects.filter(number__startswith=INVOICE_PREFIX).values_list("number", flat=True):
            m = pattern.match(number)
            if m:
                last = max(last, int(m.group(1)))
        return f"{INVOICE_PREFIX}{last + 1:04d}"


# ── Task links & task timesheets ──────────────────────────────────────────────
# Each developer assigned to a task gets a personal link to it by email. On that
# page they log the date, time from / to and the work done. Separate from the
# older Timesheet / TimesheetTask models (GitHub and manual project timesheets).
def _new_access_token():
    import secrets
    return secrets.token_urlsafe(24)


class Developer(models.Model):
    name = models.CharField(max_length=150)
    email = models.EmailField(unique=True, help_text="Task links are emailed here.")
    phone = models.CharField(max_length=30, blank=True)
    role = models.CharField(max_length=100, blank=True, help_text='e.g. "Frontend developer"')
    is_active = models.BooleanField(
        "Active", default=True, help_text="Inactive developers can't open their links or log time.",
    )
    access_token = models.CharField(max_length=64, unique=True, default=_new_access_token, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Developer"
        verbose_name_plural = "Developers"

    def __str__(self):
        return self.name

    def reset_links(self):
        """New secret links for this developer: the old ones stop working."""
        self.access_token = _new_access_token()
        self.save(update_fields=["access_token"])
        for assignment in self.assignments.all():
            assignment.token = _new_access_token()
            assignment.save(update_fields=["token"])


class TaskAssignment(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="assignments")
    developer = models.ForeignKey(Developer, on_delete=models.PROTECT, related_name="assignments")
    token = models.CharField(max_length=64, unique=True, default=_new_access_token, editable=False)
    is_active = models.BooleanField(
        "Link active", default=True, help_text="Untick to switch this developer's task link off.",
    )
    email_sent_at = models.DateTimeField(null=True, blank=True)
    email_count = models.PositiveIntegerField(default=0)
    email_error = models.TextField(blank=True)
    first_opened_at = models.DateTimeField(null=True, blank=True)
    last_opened_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["developer__name"]
        constraints = [models.UniqueConstraint(fields=["task", "developer"], name="unique_task_developer")]
        verbose_name = "Assigned developer"
        verbose_name_plural = "Assigned developers"

    def __str__(self):
        return f"{self.developer} — {self.task}"


class TaskWorkLog(models.Model):
    SOURCE_CHOICES = [("LINK", "Developer link"), ("ADMIN", "Admin")]
    MAX_HOURS = 16

    task = models.ForeignKey(Task, on_delete=models.PROTECT, related_name="work_logs")
    developer = models.ForeignKey(Developer, on_delete=models.PROTECT, related_name="work_logs")
    work_date = models.DateField("Date")
    start_time = models.TimeField("From", null=True, blank=True)
    end_time = models.TimeField("To", null=True, blank=True)
    hours = models.DecimalField(
        "Hours", max_digits=5, decimal_places=2, blank=True,
        help_text="Hours worked. Leave it empty to work it out from From and To.",
    )
    description = models.TextField("Work done")
    task_status = models.CharField(
        max_length=50, blank=True, help_text="Task status the developer chose with this entry.",
    )
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default="ADMIN", editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-work_date", "-start_time"]
        indexes = [models.Index(fields=["developer", "work_date"])]
        verbose_name = "Task timesheet entry"
        verbose_name_plural = "Task timesheets"

    def __str__(self):
        return f"{self.developer} — {self.task} — {self.work_date} ({self.hours} h)"

    @staticmethod
    def hours_between(start, end):
        """Hours from start to end (same day), rounded half-up to 2 decimals."""
        from decimal import Decimal, ROUND_HALF_UP
        if not start or not end:
            return Decimal("0")
        minutes = (end.hour * 60 + end.minute) - (start.hour * 60 + start.minute)
        return (Decimal(minutes) / Decimal(60)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def clean(self):
        """The hours are typed in, or worked out from From and To (both optional, but both or neither)."""
        from decimal import Decimal, InvalidOperation
        from django.core.exceptions import ValidationError
        from django.db.models import Sum
        from .work import fmt_hours
        errors = {}
        start, end = self.start_time, self.end_time
        span = None
        if (start is None) != (end is None):
            errors["end_time" if start is not None else "start_time"] = \
                "Enter both 'From' and 'To', or leave both empty."
        elif start is not None:
            if end <= start:
                errors["end_time"] = ("'To' must be after 'From'. For work past midnight, "
                                      "add one entry up to 11:59 PM and another from 12:00 AM the next day.")
            elif self.hours_between(start, end) > self.MAX_HOURS:
                errors["end_time"] = f"One entry can't be longer than {self.MAX_HOURS} hours."
            else:
                span = self.hours_between(start, end)

        if self.hours in (None, ""):
            if span is not None:
                self.hours = span
            elif start is None and end is None:
                errors["hours"] = "Enter the hours you worked (or the From and To times)."
        else:
            try:
                self.hours = Decimal(str(self.hours)).quantize(Decimal("0.01"))
            except InvalidOperation:
                errors["hours"] = "Enter the hours as a number, e.g. 2.5."
            else:
                if self.hours <= 0:
                    errors["hours"] = "The hours must be more than 0."
                elif self.hours > self.MAX_HOURS:
                    errors["hours"] = f"One entry can't be more than {self.MAX_HOURS} hours."
                elif span is not None and self.hours > span:
                    errors["hours"] = (f"That's more than the time between From and To ({fmt_hours(span)} h). "
                                       "Fix the hours or the times.")

        if not errors and self.developer_id and self.work_date and self.hours:
            same_day = TaskWorkLog.objects.filter(developer_id=self.developer_id, work_date=self.work_date) \
                                          .exclude(pk=self.pk)
            day_total = (same_day.aggregate(t=Sum("hours"))["t"] or 0) + self.hours
            if day_total > 24:
                errors["hours"] = (f"That makes {fmt_hours(day_total)} h on {self.work_date:%d/%m/%Y} "
                                   "in total, more than 24 hours.")
        if not errors and self.developer_id and self.work_date and start is not None and end is not None:
            clash = (TaskWorkLog.objects
                     .filter(developer_id=self.developer_id, work_date=self.work_date,
                             start_time__lt=self.end_time, end_time__gt=self.start_time)
                     .exclude(pk=self.pk).select_related("task").first())
            if clash:
                from .work import fmt_time12
                errors["start_time"] = (
                    f"Overlaps another entry on this day: {fmt_time12(clash.start_time)} – "
                    f"{fmt_time12(clash.end_time)} on \"{clash.task.name}\"."
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.hours in (None, ""):
            self.hours = self.hours_between(self.start_time, self.end_time)
        super().save(*args, **kwargs)

    @property
    def time_range(self):
        """"9:00 AM – 11:30 AM", or "" when only the hours were entered."""
        from .work import fmt_time12
        if self.start_time is None or self.end_time is None:
            return ""
        return f"{fmt_time12(self.start_time)} – {fmt_time12(self.end_time)}"


# ── Uploaded project documents (old quotations, pricing, invoices) ───────────
def _project_document_path(instance, filename):
    """project_documents/<project id>/<year>/<random>-<safe name>.pdf (never served directly)."""
    import secrets
    from django.utils.text import get_valid_filename
    stem = get_valid_filename(filename.rsplit(".", 1)[0])[:80] or "document"
    return f"project_documents/{instance.project_id or 0}/{dt.today():%Y}/{secrets.token_hex(6)}-{stem}.pdf"


class ProjectDocument(models.Model):
    """A PDF stored with a project. The details are read from the PDF on upload and
    can be corrected by hand (pdf_import.py)."""
    TYPE_CHOICES = [
        ("QUOTATION", "Quotation"),
        ("PRICING", "Pricing / estimate"),
        ("INVOICE", "Invoice"),
        ("OTHER", "Other document"),
    ]
    READ_CHOICES = [
        ("FULL", "Details read"),
        ("PARTIAL", "Partly read"),
        ("NO_TEXT", "No text (scanned)"),
    ]

    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="documents")
    doc_type = models.CharField("Type", max_length=20, choices=TYPE_CHOICES, default="QUOTATION")
    file = models.FileField("PDF file", upload_to=_project_document_path, max_length=255)
    original_name = models.CharField(max_length=255, editable=False)
    file_size = models.PositiveIntegerField(default=0, editable=False)
    page_count = models.PositiveIntegerField(default=0, editable=False)

    # Read from the PDF on upload; editable
    title = models.CharField(max_length=200, blank=True)
    reference = models.CharField("Ref / number", max_length=60, blank=True)
    client_name = models.CharField(max_length=200, blank=True)
    document_date = models.DateField("Date", null=True, blank=True)
    currency = models.CharField(max_length=10, blank=True, default="INR")
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    line_items = models.JSONField(default=list, blank=True, help_text="[{name, description, amount}]")
    payment_stages = models.JSONField(default=list, blank=True, help_text="[{name, description, share, amount}]")
    notes = models.TextField(blank=True)

    extracted_text = models.TextField(blank=True, editable=False)
    read_status = models.CharField(max_length=10, choices=READ_CHOICES, blank=True, editable=False)
    uploaded_by = models.CharField(max_length=150, blank=True, editable=False)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-document_date", "-uploaded_at"]
        verbose_name = "Project document"
        verbose_name_plural = "Project documents"
        indexes = [models.Index(fields=["project", "doc_type"])]

    def __str__(self):
        return self.title or self.reference or self.original_name or f"Document {self.pk}"

    @property
    def display_name(self):
        return self.title or self.original_name or f"Document {self.pk}"


def _delete_document_file(sender, instance, **kwargs):
    """Remove the PDF from disk when its record is deleted (also for bulk deletes)."""
    if instance.file:
        instance.file.delete(save=False)


models.signals.post_delete.connect(_delete_document_file, sender=ProjectDocument,
                                   dispatch_uid="project_document_delete_file")


# ── Documents emailed to clients ─────────────────────────────────────────────
class ClientEmail(models.Model):
    """One email sent to a client with a document attached (change request, monthly statement)."""
    KIND_CHOICES = [
        ("CR", "Change request"),
        ("CR_STATEMENT", "Change request statement"),
    ]

    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="client_emails")
    change_request = models.ForeignKey(ChangeRequest, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name="client_emails")
    period = models.DateField(null=True, blank=True, help_text="First day of the month, for statements.")
    to = models.TextField("To")
    cc = models.TextField("CC", blank=True)
    subject = models.CharField(max_length=255)
    attachment = models.CharField(max_length=200, blank=True)
    sent_by = models.CharField(max_length=150, blank=True)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sent_at", "-id"]
        verbose_name = "Client email"
        verbose_name_plural = "Client emails"

    def __str__(self):
        return f"{self.get_kind_display()} to {self.to} ({self.sent_local})"

    @property
    def sent_local(self):
        """When it was sent, in the office time zone (WORK_TIME_ZONE): "22 Dec 2026, 11:42 AM"."""
        from .work import work_tz
        from django.utils import timezone
        return timezone.localtime(self.sent_at, work_tz()).strftime("%d %b %Y, %I:%M %p") if self.sent_at else ""
