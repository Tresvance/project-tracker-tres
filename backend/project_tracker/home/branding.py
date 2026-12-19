"""
Company details printed on every report (quotations, change requests,
invoices, cost sheets, timesheet reports). Change them here once.
"""
from django.templatetags.static import static

COMPANY = {
    "name": "TRESVANCE SOFTWARES",
    "short_name": "Tresvance Softwares",
    "address_lines": [
        "Souparnika Building",
        "Priyadarsini Nagar 128",
        "Kilikolloor P.O, Kollam 691500",
    ],
    "email": "info@tresvance.com",
    "website": "www.tresvance.com",
    "phone": "+91 8129108139",
}

# Used when no Bank Account is saved in the admin.
DEFAULT_BANK = {
    "name": "TRESVANCE SOFTWARES",
    "account_number": "22810200003388",
    "ifsc_code": "FDRL0002281",
    "swift_code": "FDRLINBBIBD",
    "branch": "Kadappakada, Kollam",
    "bank_name": "Federal Bank LTD",
}
BANK_COUNTRY = "India"
BANK_CONTACT = "+91 8921187643"

# Quotation numbers continue the series already sent to clients (last: TRES0056).
QUOTE_PREFIX = "TRES"
QUOTE_FIRST_NUMBER = 57
INVOICE_PREFIX = "TRES-INV-"


def bank_details():
    """Rows for the "Payment Details" table, in the order printed on documents."""
    from .models import BankAccount

    acc = BankAccount.objects.first()
    b = {
        "name": acc.name, "account_number": acc.account_number, "ifsc_code": acc.ifsc_code,
        "swift_code": acc.swift_code, "branch": acc.branch, "bank_name": acc.bank_name,
    } if acc else dict(DEFAULT_BANK)
    rows = [
        ("ACCOUNT NAME", b["name"]),
        ("ACCOUNT NO", b["account_number"]),
        ("IFSC CODE", b["ifsc_code"]),
        ("SWIFT CODE", b["swift_code"]),
        ("BRANCH", b["branch"]),
        ("BANK NAME", b["bank_name"]),
        ("COUNTRY", BANK_COUNTRY),
        ("CONTACT NO", BANK_CONTACT),
    ]
    return [(label, value) for label, value in rows if value]


def brand_context():
    """Template context shared by all printable documents."""
    return {
        "co": COMPANY,
        "logo_url": static("home/brand/tresvance-logo.png"),
        "logo_light_url": static("home/brand/tresvance-logo-light.png"),
    }
