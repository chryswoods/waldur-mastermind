"""Allocation blocks: an organisation's budget for its awards on one
OpenPortal-Remote site (models.AllocationBlock).

An award is an OpenPortal-Remote resource; its allocation is the resource's
"allocation" option, in the site's unit. It belongs to the block of its
organisation and site whose window holds its project's start date. Blocks on
a site do not overlap, so that block is the only one.

check() is run whenever an award's allocation is set or changed (a pre_save
on the resource, so every path is covered: API orders, awards made from a
call, option updates and admin edits). Where the organisation has blocks on
the site:

- a new award must start and end within one block;
- an award may not take its block over budget;
- an award may not be reduced below what it has used.

Any other save is let through, so an award brought in over budget can still
be synced and reduced. Organisations without blocks on a site are not
limited there.
"""

import datetime

from django.utils import timezone
from rest_framework.exceptions import ValidationError

from waldur_mastermind.marketplace import models as marketplace_models
from waldur_mastermind.marketplace_openportal_remote import PLUGIN_NAME

from . import models, utils

TERMINATED = marketplace_models.Resource.States.TERMINATED


def _number(value: float) -> str:
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}"


def is_site(offering) -> bool:
    return offering is not None and offering.type == PLUGIN_NAME


def allocation_of(options, offering) -> float | None:
    """An award's allocation from its resource options: the "allocation"
    option, else the site's default allocation, else None."""
    value = (options or {}).get("allocation")
    if value in (None, ""):
        scope = getattr(offering, "scope", None)
        value = (getattr(scope, "options", None) or {}).get("default_allocation")
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def block_for(customer, offering, day):
    """The organisation's block on the site whose window holds ``day``."""
    if day is None:
        return None
    return models.AllocationBlock.objects.filter(
        customer=customer, offering=offering, start_date__lte=day, end_date__gt=day
    ).first()


def members(block):
    """The block's awards: the organisation's live awards on the site whose
    project starts within the block."""
    return (
        marketplace_models.Resource.objects.filter(
            offering=block.offering,
            project__customer=block.customer,
            project__start_date__gte=block.start_date,
            project__start_date__lt=block.end_date,
        )
        .exclude(state=TERMINATED)
        .select_related("project", "offering")
    )


def allocated(block, exclude=None) -> float:
    """What the block's awards are allocated, all together."""
    awards = members(block)
    if exclude is not None:
        awards = awards.exclude(pk=exclude)
    return sum(allocation_of(a.options, a.offering) or 0.0 for a in awards)


def award_usage(resource) -> float:
    """What an award has used so far, in its site's unit: its usage reports
    from its project's start to today."""
    allocation = getattr(resource, "scope", None)
    remote_project = getattr(allocation, "remote_project", None)
    start = resource.project.start_date if resource.project else None
    if remote_project is None or start is None:
        return 0.0
    today = timezone.now().date()
    report = utils.get_remote_project_usage_report(remote_project, start, today)
    total = report.total() if report is not None else None
    return float(total.value) if total is not None else 0.0


def _previous_allocation(resource) -> float | None:
    if resource.pk is None:
        return None
    previous = resource.tracker.previous("options")
    return allocation_of(previous, resource.offering)


def check(resource) -> None:
    """Refuse an award's allocation that breaks its organisation's allocation
    blocks on the site (see the module docstring). Raises ValidationError."""
    if not is_site(resource.offering) or resource.state == TERMINATED:
        return
    new = allocation_of(resource.options, resource.offering)
    is_new = resource.pk is None
    old = _previous_allocation(resource)
    if not is_new and new == old:
        return

    project = resource.project
    customer = project.customer
    if not models.AllocationBlock.objects.filter(
        customer=customer, offering=resource.offering
    ).exists():
        return

    unit = models.site_unit(resource.offering)
    block = block_for(customer, resource.offering, project.start_date)

    if is_new and (
        block is None or project.end_date is None or project.end_date > block.end_date
    ):
        raise ValidationError(
            {
                "allocation": (
                    f"{customer.name} allocates {resource.offering.name} from "
                    "allocation blocks, and an award must start and end within "
                    f"one of them; this award's project runs from "
                    f"{project.start_date or 'no start date'} to "
                    f"{project.end_date or 'no end date'}."
                )
            }
        )
    if new is None:
        return

    if old is not None and new < old:
        used = award_usage(resource)
        if new < used:
            raise ValidationError(
                {
                    "allocation": (
                        f"This award has already used {_number(used)} {unit}, "
                        "so its allocation cannot be less than that."
                    )
                }
            )
        return

    if block is None:
        raise ValidationError(
            {
                "allocation": (
                    "This award is not within any of its organisation's allocation "
                    f"blocks on {resource.offering.name}, so its allocation cannot "
                    "be raised."
                )
            }
        )
    others = allocated(block, exclude=resource.pk)
    if others + new > float(block.amount):
        left = max(0.0, float(block.amount) - others)
        raise ValidationError(
            {
                "allocation": (
                    f"Allocation block '{block.name}' has {_number(float(block.amount))} "
                    f"{unit}, of which {_number(others)} {unit} is allocated to other "
                    f"awards: only {_number(left)} {unit} is left to allocate, not "
                    f"{_number(new)} {unit}."
                )
            }
        )


def check_resource_allocation(sender, instance, **kwargs):
    """pre_save on marketplace Resource."""
    check(instance)


def window_days(block) -> tuple[int, int]:
    """The block's length in days, and the days left from today (UTC)."""
    today = timezone.now().astimezone(datetime.UTC).date()
    total = (block.end_date - block.start_date).days
    left = max(0, (block.end_date - max(today, block.start_date)).days)
    return total, min(total, left)


def summary(block, today: datetime.date | None = None) -> dict:
    """How the organisation has used the block, in the site's unit.

    - "allocated": what its awards are allocated; "unallocated": the rest;
    - "spent": what its awards have used; "unspent": allocated less spent;
    - "days_total", "days_left": the window, and what is left of it;
    - "expected_spent": the budget spread evenly over the window, to today;
    - "projected_spent": at the rate spent so far, what will be spent by the
      end (None before the block starts); "projected_unspent": the budget
      less that;
    - "awards": each award's allocation and use.
    """
    today = today or timezone.now().astimezone(datetime.UTC).date()
    amount = float(block.amount)
    days_total = (block.end_date - block.start_date).days
    elapsed = min(days_total, max(0, (today - block.start_date).days))
    days_left = days_total - elapsed
    status = (
        "upcoming"
        if today < block.start_date
        else "ended"
        if today >= block.end_date
        else "active"
    )

    awards = []
    for resource in members(block):
        allocation = allocation_of(resource.options, resource.offering) or 0.0
        used = award_usage(resource)
        awards.append(
            {
                "resource_uuid": resource.uuid.hex,
                "resource_name": resource.name,
                "project_uuid": resource.project.uuid.hex,
                "project_name": resource.project.name,
                "start_date": resource.project.start_date,
                "end_date": resource.project.end_date,
                "state": resource.get_state_display(),
                "allocation": allocation,
                "spent": used,
            }
        )
    allocated_ = sum(a["allocation"] for a in awards)
    spent = sum(a["spent"] for a in awards)
    projected = spent / elapsed * days_total if elapsed else None
    return {
        "status": status,
        "units": models.site_unit(block.offering),
        "amount": amount,
        "allocated": allocated_,
        "unallocated": amount - allocated_,
        "spent": spent,
        "unspent": allocated_ - spent,
        "days_total": days_total,
        "days_left": days_left,
        "expected_spent": amount * elapsed / days_total if days_total else 0.0,
        "projected_spent": projected,
        "projected_unspent": (
            max(0.0, amount - projected) if projected is not None else None
        ),
        "award_count": len(awards),
        "awards": sorted(awards, key=lambda a: (a["start_date"], a["project_name"])),
    }


def validate_block_change(block, changes: dict) -> None:
    """Refuse a change to a block that its awards would no longer fit: an
    amount below what is allocated, or dates that leave an award outside.
    Raises ValidationError."""
    awards = list(members(block))
    if not awards:
        return
    unit = models.site_unit(block.offering)
    if "amount" in changes:
        allocated_ = sum(allocation_of(a.options, a.offering) or 0.0 for a in awards)
        if float(changes["amount"]) < allocated_:
            raise ValidationError(
                {
                    "amount": (
                        f"Its awards are allocated {_number(allocated_)} {unit}, so the "
                        "block cannot be less than that."
                    )
                }
            )
    if "start_date" not in changes and "end_date" not in changes:
        return
    start = changes.get("start_date", block.start_date)
    end = changes.get("end_date", block.end_date)
    outside = [
        a
        for a in awards
        if a.project.start_date < start
        or a.project.start_date >= end
        or a.project.end_date is None
        or a.project.end_date > end
    ]
    if outside:
        raise ValidationError(
            {
                "end_date": (
                    f"{len(outside)} of its awards would no longer lie within the "
                    f"block ({start} to {end})."
                )
            }
        )
