"""
Project Estimator & Quotation — calculation engine.

The same formulas are mirrored in JavaScript inside
templates/admin/home/quotation/builder_edit.html (function `calc`), so the live
numbers on screen always match what is saved and printed. Change both together.

Flow:
    developer cost  = sum(hours x rate) for every team line
    other costs     = sum(amount) for hosting, domain, licences, etc.
    base cost       = developer cost + other costs
    contingency     = base cost x contingency %
    total cost      = base cost + contingency            (what the project costs us)
    profit          = total cost x profit %              (markup added on top of cost)
    quote price     = total cost + profit                (optionally rounded UP)
    discount        = flat amount, never more than the quote price
    taxable         = quote price - discount
    GST             = taxable x GST %
    grand total     = taxable + GST                      (what the client pays)
    net profit      = taxable - total cost               (GST is pass-through)

A free change request (free=True) is still costed, but its price is zero: the
whole cost shows as a loss (cost absorbed) and no payment stages are produced.
"""
import math
from decimal import ROUND_HALF_UP, Decimal


def _num(value, default=0.0, lo=0.0, hi=1e12):
    try:
        x = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(x) or math.isinf(x):
        return default
    return max(lo, min(hi, x))


def _r2(x):
    # Half-up, same as the JS mirror (Python's round() is banker's rounding).
    return float(Decimal(repr(float(x))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _whole(x):
    return float(math.floor(x + 0.5))


def amount_in_words(n):
    """Indian numbering: 125000 -> 'One Lakh Twenty-Five Thousand'."""
    n = int(_whole(_num(n)))
    if n <= 0:
        return "Zero"
    ones = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten",
            "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen",
            "Eighteen", "Nineteen"]
    tens = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]

    def words(k):
        if k < 20:
            return ones[k]
        if k < 100:
            return tens[k // 10] + ("-" + ones[k % 10] if k % 10 else "")
        if k < 1000:
            return ones[k // 100] + " Hundred" + (" " + words(k % 100) if k % 100 else "")
        if k < 100000:
            return words(k // 1000) + " Thousand" + (" " + words(k % 1000) if k % 1000 else "")
        if k < 10000000:
            return words(k // 100000) + " Lakh" + (" " + words(k % 100000) if k % 100000 else "")
        return words(k // 10000000) + " Crore" + (" " + words(k % 10000000) if k % 10000000 else "")

    return words(n)


def rupees_in_words(amount):
    """35000 -> 'Thirty-Five Thousand Rupees Only'; paise are added when present."""
    rupees, paise = divmod(int(_whole(_num(amount) * 100)), 100)
    text = amount_in_words(rupees) + " Rupees"
    if paise:
        text += " and " + amount_in_words(paise) + " Paise"
    return text + " Only"


def payment_schedule(stages, grand_total, taxable=None):
    """Amount of each payment stage.

    Stages are [{name, description, share}] with share in %. When the shares add
    up to 100, every stage but the last is a whole-rupee amount and the last
    stage takes the remainder, so the stages always sum to the exact total.
    """
    grand_total = _num(grand_total)
    taxable = grand_total if taxable is None else _num(taxable)
    rows = []
    for raw in stages or []:
        if not isinstance(raw, dict):
            continue
        share = _num(raw.get("share"), hi=100)
        name = str(raw.get("name") or "").strip()
        description = str(raw.get("description") or "").strip()
        if not (name or description or share):
            continue
        rows.append({"name": name or "Stage %d" % (len(rows) + 1), "description": description, "share": share})
    total_share = _r2(sum(r["share"] for r in rows))
    exact = total_share == 100
    for r in rows:
        amount = grand_total * r["share"] / 100
        r["amount"] = _whole(amount) if exact else _r2(amount)
        r["taxable"] = _r2(taxable * r["share"] / 100)
    if rows and exact:
        rows[-1]["amount"] = _r2(grand_total - sum(r["amount"] for r in rows[:-1]))
        rows[-1]["taxable"] = _r2(taxable - sum(r["taxable"] for r in rows[:-1]))
    for r in rows:
        r["gst"] = _r2(r["amount"] - r["taxable"])
    return rows, total_share


def compute_quotation(team_lines, other_costs, contingency_pct=0, profit_pct=0,
                      discount_amount=0, gst_pct=0, round_to=0, free=False, payment_stages=None):
    contingency_pct = _num(contingency_pct, hi=1000)
    profit_pct = _num(profit_pct, hi=1000)
    gst_pct = _num(gst_pct, hi=100)
    round_to = int(_num(round_to, hi=100000))

    # ── Developer / team lines ──────────────────────────────────────────────
    lines = []
    modules = {}   # module name -> {hours, cost}, insertion-ordered
    members = {}   # developer name -> {hours, cost, modules}
    dev_cost = 0.0
    total_hours = 0.0
    for raw in team_lines or []:
        if not isinstance(raw, dict):
            continue
        hours = _num(raw.get("hours"), hi=100000)
        rate = _num(raw.get("rate"), hi=1000000)
        cost = _r2(hours * rate)
        module = str(raw.get("module") or "").strip() or "Development"
        member = str(raw.get("member") or "").strip() or "Unassigned"
        lines.append({"module": module, "member": member, "hours": hours, "rate": rate, "cost": cost})
        dev_cost += cost
        total_hours += hours

        m = modules.setdefault(module, {"hours": 0.0, "cost": 0.0})
        m["hours"] += hours
        m["cost"] += cost

        p = members.setdefault(member, {"hours": 0.0, "cost": 0.0, "modules": []})
        p["hours"] += hours
        p["cost"] += cost
        if module not in p["modules"]:
            p["modules"].append(module)

    # ── Other direct costs (hosting, domain, licences, ...) ─────────────────
    others = []
    other_cost = 0.0
    for raw in other_costs or []:
        if not isinstance(raw, dict):
            continue
        amount = _r2(_num(raw.get("amount")))
        item = str(raw.get("item") or "").strip() or "Other cost"
        show = raw.get("show", True) not in (False, "false", "0", 0)
        others.append({"item": item, "amount": amount, "show": show})
        other_cost += amount

    dev_cost = _r2(dev_cost)
    other_cost = _r2(other_cost)
    base_cost = _r2(dev_cost + other_cost)
    contingency_amount = _r2(base_cost * contingency_pct / 100)
    total_cost = _r2(base_cost + contingency_amount)

    raw_price = 0.0 if free else total_cost * (1 + profit_pct / 100)
    if round_to > 0 and raw_price > 0:
        quote_price = float(math.ceil(_r2(raw_price) / round_to - 1e-9) * round_to)
    else:
        quote_price = _whole(raw_price)
    profit_amount = _r2(quote_price - total_cost)

    discount = 0.0 if free else _r2(min(_num(discount_amount), quote_price))
    taxable = _r2(quote_price - discount)
    gst_amount = _r2(taxable * gst_pct / 100)
    grand_total = _r2(taxable + gst_amount)
    net_profit = _r2(taxable - total_cost)
    margin_on_price = _r2(net_profit / taxable * 100) if taxable > 0 else 0.0
    markup_on_cost = _r2(net_profit / total_cost * 100) if total_cost > 0 else 0.0

    # ── Client-facing price breakdown ───────────────────────────────────────
    # Each module's share of the quote price is proportional to its cost, so
    # internal rates/hours never appear on the client's quotation. Other costs
    # with show=False are not listed; their cost is spread over the visible rows.
    rows = [{"name": name, "cost": v["cost"]} for name, v in modules.items()]
    rows += [{"name": o["item"], "cost": o["amount"]} for o in others if o["show"]]
    rows = [r for r in rows if r["cost"] > 0]
    visible_cost = sum(r["cost"] for r in rows)
    price_rows = []
    if quote_price > 0:
        if visible_cost <= 0:
            price_rows = [{"name": "Project Design, Development & Delivery", "price": quote_price}]
        else:
            for r in rows:
                price_rows.append({"name": r["name"], "price": _whole(r["cost"] / visible_cost * quote_price)})
            residual = _r2(quote_price - sum(r["price"] for r in price_rows))
            if residual:
                biggest = max(price_rows, key=lambda r: r["price"])
                biggest["price"] = _r2(biggest["price"] + residual)

    schedule, schedule_share = payment_schedule([] if free else payment_stages, grand_total, taxable)

    team_size = len([m for m in members if m != "Unassigned"]) or (1 if total_hours else 0)
    working_days = math.ceil(total_hours / 8) if total_hours else 0
    parallel_days = math.ceil(total_hours / (8 * team_size)) if team_size else 0

    return {
        "lines": lines,
        "modules": [{"name": k, "hours": _r2(v["hours"]), "cost": _r2(v["cost"])} for k, v in modules.items()],
        "members": [{"name": k, "hours": _r2(v["hours"]), "cost": _r2(v["cost"]), "modules": v["modules"]}
                    for k, v in members.items()],
        "others": others,
        "total_hours": _r2(total_hours),
        "dev_cost": dev_cost,
        "other_cost": other_cost,
        "base_cost": base_cost,
        "contingency_pct": contingency_pct,
        "contingency_amount": contingency_amount,
        "total_cost": total_cost,
        "profit_pct": profit_pct,
        "profit_amount": profit_amount,
        "quote_price": quote_price,
        "discount": discount,
        "taxable": taxable,
        "gst_pct": gst_pct,
        "gst_amount": gst_amount,
        "grand_total": grand_total,
        "net_profit": net_profit,
        "margin_on_price": margin_on_price,
        "markup_on_cost": markup_on_cost,
        "price_rows": price_rows,
        "team_size": team_size,
        "working_days": working_days,
        "parallel_days": parallel_days,
        "amount_in_words": rupees_in_words(grand_total),
        "free": bool(free),
        "schedule": schedule,
        "schedule_share": schedule_share,
    }
