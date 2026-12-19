"""Read old quotations, pricing sheets and invoices uploaded as PDF to a project.

extract_text() pulls the text out of the PDF (pypdf); parse_document() picks out
what a quotation usually states: reference, date, client, currency, total, the
commercial summary lines and the payment stages. Everything it finds is only a
first draft: the admin checks and corrects it on the document page.

A scanned PDF has no text layer, so nothing can be read from it (no OCR here).
"""
import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation

from dateutil import parser as date_parser

MAX_PAGES = 60          # read at most this many pages
MAX_TEXT = 200_000      # characters kept for search


class PdfReadError(Exception):
    """The file is not a PDF we can open (damaged, password-protected, not a PDF)."""


# ── Text extraction ───────────────────────────────────────────────────────────
def extract_text(fileobj):
    """Return (text, page_count). Raises PdfReadError if the PDF can't be opened."""
    from pypdf import PdfReader

    try:
        reader = PdfReader(fileobj)
        if reader.is_encrypted:
            try:
                opened = reader.decrypt("")
            except Exception:
                opened = 0
            if not opened:
                raise PdfReadError("The PDF is password-protected. Remove the password and upload it again.")
        page_count = len(reader.pages)
        texts = []
        for page in list(reader.pages)[:MAX_PAGES]:
            try:
                texts.append(page.extract_text() or "")
            except Exception:  # one bad page shouldn't lose the rest
                texts.append("")
    except PdfReadError:
        raise
    except Exception as exc:
        raise PdfReadError(f"This file could not be read as a PDF ({type(exc).__name__}).") from exc
    return clean_text("\n".join(texts))[:MAX_TEXT], page_count


def clean_text(text):
    text = unicodedata.normalize("NFKC", text or "")
    text = (text.replace("−", "-").replace("–", "-").replace("—", "-")
            .replace(" ", " ").replace("​", "").replace("�", "-"))
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


# ── Small helpers ─────────────────────────────────────────────────────────────
_AMOUNT = r"\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?"
_AMOUNT_RE = re.compile(
    r"(?<![\w.,/-])(?:(?:Rs\.?|INR|AED|USD|EUR|GBP|SAR|QAR|OMR|[₹$€£])\s*)?(" + _AMOUNT + r")(?![\w,]|\.\d|\s*%|/)",
    re.I)
_CURRENCY_SIGNS = [("INR", r"₹|\bRs\.?(?=\s|\d)|\bINR\b|\bRupees?\b"), ("AED", r"\bAED\b|\bDirhams?\b"),
                   ("USD", r"\bUSD\b|US\$|\$"), ("EUR", r"\bEUR\b|€"), ("GBP", r"\bGBP\b|£"),
                   ("SAR", r"\bSAR\b"), ("QAR", r"\bQAR\b"), ("OMR", r"\bOMR\b")]
_DATE_RE = re.compile(
    r"\b(\d{4}-\d{1,2}-\d{1,2}"
    r"|\d{1,2}[./-]\d{1,2}[./-]\d{2,4}"
    r"|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?,?\s+\d{4}"
    r"|[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})\b")


def to_decimal(value):
    try:
        return Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def amounts_in(line):
    """Money amounts in a line, ignoring percentages, years in dates and reference numbers."""
    found = []
    for m in _AMOUNT_RE.finditer(line):
        raw = m.group(1)
        before = line[:m.start()]
        if re.search(r"(?:@|\bno\.?|#)\s*$", before, re.I):  # "GST @ 18", "No. 12"
            continue
        value = to_decimal(raw)
        if value is not None:
            found.append(value)
    return found


def parse_date(text):
    m = _DATE_RE.search(text or "")
    if not m:
        return None
    raw = m.group(1)
    try:
        value = date_parser.parse(raw, dayfirst=not re.match(r"\d{4}-", raw), yearfirst=bool(re.match(r"\d{4}-", raw)))
    except (ValueError, OverflowError):
        return None
    value = value.date()
    if not (2000 <= value.year <= date.today().year + 1):
        return None
    return value


def _label_re(labels, colon_required=False):
    sep = r"\s*[:\-]\s*" if colon_required else r"\s*[:\-]?\s*"
    return re.compile(r"^(?:" + "|".join(labels) + r")" + sep + r"(.*)$", re.I)


def find_labelled(lines, labels, colon_required=False):
    """Value after "Label:" (or "Label value", or a label alone with the value on the next line)."""
    pattern = _label_re(labels, colon_required)
    for i, line in enumerate(lines):
        m = pattern.match(line)
        if not m:
            continue
        value = m.group(1).strip()
        if not value and i + 1 < len(lines):
            value = lines[i + 1].strip()
        if value:
            return value
    return ""


def _is_heading(line):
    return bool(re.match(r"^\d{1,2}\.\s+[A-Z][A-Za-z&/ ]{2,}$", line))


def _title_case(text):
    small = {"and", "or", "of", "for", "the", "to", "in", "on", "with", "a", "an"}
    words = text.lower().split()
    return " ".join(w if (i and w in small) else (w[:1].upper() + w[1:]) for i, w in enumerate(words))


# ── Fields ────────────────────────────────────────────────────────────────────
_REF_LABELS = [r"quote\s*(?:reference|ref\.?|no\.?|number|#)", r"quotation\s*(?:reference|ref\.?|no\.?|number|#)",
               r"invoice\s*(?:no\.?|number|#)", r"estimate\s*(?:no\.?|number|#|ref\.?)",
               r"proposal\s*(?:no\.?|number|#|ref\.?)", r"reference\s*(?:no\.?|number)?", r"ref\.?\s*(?:no\.?)?"]
_DATE_LABELS = [r"(?:quote|quotation|invoice|estimate|proposal|issue)\s*date", r"date(?:d)?(?:\s*of\s*issue)?"]
_CLIENT_LABELS = [r"client(?:\s*name)?", r"customer(?:\s*name)?", r"bill(?:ed)?\s*to", r"prepared\s*for",
                  r"company(?:\s*name)?"]
_TOTAL_LABELS = [
    r"total\s*amount(?:\s*(?:payable|due|received|incl[^\s]*\s*gst))?",
    r"grand\s*total",
    r"(?:net\s*)?total\s*(?:project|change\s*request|quotation|contract)?\s*(?:cost|value|price)",
    r"(?:net\s*)?amount\s*(?:payable|due)|total\s*(?:payable|due)|net\s*(?:amount|total|payable)",
    r"total",
]


def find_reference(lines, text):
    value = find_labelled(lines, _REF_LABELS)
    m = re.match(r"([A-Za-z0-9][\w\-/.]*)", value)
    if m and re.search(r"\d", m.group(1)) and 3 <= len(m.group(1)) <= 40:
        return m.group(1).rstrip(".")
    m = re.search(r"\b(TRES(?:-[A-Z]+)?-?\d{3,})\b", text)
    return m.group(1) if m else ""


def find_date(lines, text):
    labelled = find_labelled(lines, _DATE_LABELS)
    return parse_date(labelled) or parse_date(text)


def find_client(lines):
    value = find_labelled(lines, _CLIENT_LABELS)
    if not value:
        value = find_labelled(lines, [r"to"], colon_required=True)
    return value[:200]


def find_currency(lines, text):
    value = find_labelled(lines, [r"currency"])
    m = re.match(r"([A-Za-z]{3})\b", value)
    if m:
        return m.group(1).upper()
    counts = {code: len(re.findall(pattern, text)) for code, pattern in _CURRENCY_SIGNS}
    best = max(counts, key=counts.get)
    return best if counts[best] else ""


def find_total(lines):
    """The document total: the first label level that has an amount, largest amount at that level."""
    for label in _TOTAL_LABELS:
        pattern = re.compile(r"^(?:" + label + r")\b(.*)$", re.I)
        values = []
        for i, line in enumerate(lines):
            m = pattern.match(line)
            if not m:
                continue
            found = amounts_in(m.group(1))
            if not found and i + 1 < len(lines) and re.fullmatch(r"(?:Rs\.?|INR|[₹$€£])?\s*(" + _AMOUNT + r")", lines[i + 1], re.I):
                found = amounts_in(lines[i + 1])
            values.extend(v for v in found if v > 0)
        if values:
            return max(values)
    return None


def find_title(lines, company_name=""):
    """The main heading: the first ALL-CAPS line that isn't the letterhead or a footer."""
    company = (company_name or "").upper()
    for line in lines[:60]:
        letters = [c for c in line if c.isalpha()]
        if len(letters) < 6 or "|" in line or "@" in line or (company and company in line.upper()):
            continue
        if sum(c.isupper() for c in letters) / len(letters) < 0.9 or len(line.split()) < 2:
            continue
        if re.search(r"\b(?:CONFIDENTIAL|PAGE \d|BILL TO|ACCOUNT|IFSC|SWIFT)\b", line.upper()):
            continue
        return _title_case(line)[:200]
    return ""


def guess_type(text):
    head = text[:3000].lower()
    if re.search(r"\btax invoice\b|\binvoice\s*(?:no|number|#)", head):
        return "INVOICE"
    if re.search(r"\bquotation\b|\bquote\b|\bproposal\b", head):
        return "QUOTATION"
    if re.search(r"\bestimate\b|\bpricing\b|\bprice list\b|\brate card\b|\bcost sheet\b", head):
        return "PRICING"
    return "OTHER"


# ── Tables: commercial summary lines and payment stages ───────────────────────
_SUMMARY_START = re.compile(r"^(?:\d{1,2}\.\s*)?(?:commercial\s*summary|price\s*(?:summary|breakdown|details)|"
                            r"cost\s*(?:summary|breakdown)|pricing(?:\s*details)?|particulars|fee\s*structure)\b", re.I)
_STAGES_START = re.compile(r"^(?:\d{1,2}\.\s*)?payment\s*(?:terms|schedule|milestones|plan|stages)\b", re.I)
_ROW_START = re.compile(r"^(\d{1,2})[.)]?\s+(\S.*)$")
_TOTALISH = re.compile(r"^(?:sub\s*-?total|total|grand\s*total|taxable|gst|igst|cgst|sgst|vat|discount|net\s|amount\s*in\s*words)\b", re.I)
_HEADER_ROW = re.compile(r"\b(?:price|amount|module|description|particulars|item|milestone|share|stage)\b", re.I)


def _section(lines, start_re):
    for i, line in enumerate(lines):
        if start_re.match(line):
            body = []
            for nxt in lines[i + 1:]:
                if _is_heading(nxt) and not start_re.match(nxt):
                    break
                body.append(nxt)
            return body
    return []


def _trailing_amount(line):
    """(text, amount) when the line ends with an amount, e.g. "Hosting 5,000" or "35,000"."""
    m = re.search(r"(?:^|\s)(?:Rs\.?|INR|[₹$€£])?\s*(" + _AMOUNT + r")$", line, re.I)
    if not m or re.search(r"%\s*$", line):
        return line, None
    value = to_decimal(m.group(1))
    return line[:m.start()].strip(), value


def summary_lines(lines):
    rows, current = [], None
    for line in _section(lines, _SUMMARY_START):
        if _TOTALISH.match(line):
            break
        start = _ROW_START.match(line)
        if start and int(start.group(1)) == len(rows) + 1:  # rows are numbered 1, 2, 3 ...
            current = {"name": "", "description": "", "amount": None}
            rows.append(current)
            line = start.group(2)
            text, amount = _trailing_amount(line)
            current["name"] = re.sub(r"^\d{1,2}\.\s+", "", text)
            # A long first line ran out of column width, so the next short line finishes the name.
            current["wrapped"] = len(current["name"]) >= 40
            if amount is not None:
                current["amount"] = amount
            continue
        if current is None or current["amount"] is not None:
            continue  # header row, or text after a finished row
        text, amount = _trailing_amount(line)
        if text:
            if current["wrapped"] and not current["description"] and len(text) <= 40:
                current["name"] = f"{current['name']} {text}".strip()
                current["wrapped"] = False
            else:
                current["description"] = f"{current['description']} {text}".strip()
        if amount is not None:
            current["amount"] = amount
    return [{"name": r["name"][:200], "description": r["description"][:1000], "amount": _num(r["amount"])}
            for r in rows if r["name"] and not _HEADER_ROW.fullmatch(r["name"])]


def payment_stages(lines):
    stages, current = [], None
    share_re = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%\s*(?:Rs\.?|INR|[₹$€£])?\s*(" + _AMOUNT + r")?\s*$", re.I)
    for line in _section(lines, _STAGES_START):
        if re.match(r"^total\b", line, re.I):
            break
        start = _ROW_START.match(line)
        if start and int(start.group(1)) == len(stages) + 1:
            current = {"text": start.group(2), "share": None, "amount": None}
            stages.append(current)
            line = ""
        elif current is None or current["share"] is not None:
            continue
        m = share_re.search(current["text"] if not line else line)
        if m:
            if not line:
                current["text"] = current["text"][:m.start()].strip()
            else:
                rest = line[:m.start()].strip()
                if rest:
                    current["text"] = f"{current['text']} {rest}"
            current["share"], current["amount"] = to_decimal(m.group(1)), to_decimal(m.group(2) or "")
        elif line:
            current["text"] = f"{current['text']} {line}"
    result = []
    for s in stages:
        if s["share"] is None:
            continue
        name, _, description = s["text"].partition(" - ")  # "Advance - payable on acceptance ..."
        result.append({"name": name.strip()[:120], "description": description.strip()[:500],
                       "share": _num(s["share"]), "amount": _num(s["amount"])})
    return result


def _num(value):
    if value is None:
        return None
    return int(value) if value == value.to_integral_value() else float(value)


# ── Everything ────────────────────────────────────────────────────────────────
def parse_document(text, company_name=""):
    """Fields read from the document text. Missing ones are "" / None / []."""
    lines = (text or "").splitlines()
    data = {
        "doc_type": guess_type(text or ""),
        "title": find_title(lines, company_name),
        "reference": find_reference(lines, text or ""),
        "client_name": find_client(lines),
        "document_date": find_date(lines, text or ""),
        "currency": find_currency(lines, text or ""),
        "total_amount": find_total(lines),
        "line_items": summary_lines(lines),
        "payment_stages": payment_stages(lines),
    }
    if not data["title"]:
        data["title"] = find_labelled(lines, [r"service\s*type", r"project(?:\s*(?:title|name))?", r"subject"])[:200]
    return data
