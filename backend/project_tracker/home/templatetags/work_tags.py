from django import template

from home.work import fmt_hours, logo_data_uri

register = template.Library()


@register.filter
def hours(value):
    """2.50 -> '2.5', 3.00 -> '3' (same format as the totals on the task pages)."""
    return fmt_hours(value)


@register.simple_tag
def work_logo():
    """The light logo as a data: URI (see work.logo_data_uri)."""
    return logo_data_uri()
