from django import template

from home.work import fmt_hours

register = template.Library()


@register.filter
def hours(value):
    """2.50 -> '2.5', 3.00 -> '3' (same format as the totals on the task pages)."""
    return fmt_hours(value)
