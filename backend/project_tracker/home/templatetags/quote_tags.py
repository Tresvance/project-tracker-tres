from django import template

register = template.Library()


@register.filter
def inr(value):
    """Indian digit grouping; paise only when present: 1234567.5 -> '12,34,567.50', 1500 -> '1,500'."""
    try:
        x = float(value or 0)
    except (TypeError, ValueError):
        return value
    neg = x < 0
    s = f"{abs(x):.2f}"
    if s.endswith(".00"):
        s = s[:-3]
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return ("-" if neg else "") + whole + ("." + frac if frac else "")


@register.filter
def num(value):
    """Plain number, trailing zeros dropped: 12.50 -> '12.5', 8.0 -> '8'."""
    try:
        return f"{float(value or 0):.2f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return value
