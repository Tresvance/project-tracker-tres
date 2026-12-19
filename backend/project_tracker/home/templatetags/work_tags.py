from django import template

from home.work import fmt_hours, fmt_time12, logo_data_uri

register = template.Library()


@register.filter
def hours(value):
    """2.50 -> '2.5', 3.00 -> '3' (same format as the totals on the task pages)."""
    return fmt_hours(value)


@register.filter
def time12(value):
    """time(21, 5) -> '9:05 PM'."""
    return fmt_time12(value)


@register.simple_tag
def work_logo():
    """The light logo as a data: URI (see work.logo_data_uri)."""
    return logo_data_uri()
