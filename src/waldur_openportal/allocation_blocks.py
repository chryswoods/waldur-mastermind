"""Allocation blocks: an organisation's budget for its awards on one
OpenPortal-Remote site (models.AllocationBlock).

An award is an OpenPortal-Remote resource; its allocation is the resource's
"allocation" option, in the site's unit. It belongs to the block of its
organisation and site whose window holds the date it joined the site: the
later of its project's start date and the first time the project held the
site (models.awards_with_joined). That date is sticky: removing the site and
adding it again keeps the award in the same block. Blocks on a site do not
overlap, so that block is the only one.

A removed (terminated) award stays in its block and counts as what it used:
its unused allocation is free again, its use is not.

check() is run whenever an award's allocation is set or changed (a pre_save
on the resource, so every path is covered: API orders, awards made from a
call, option updates and admin edits). Where the organisation has blocks on
the site:

- a new award must join within a block and end by the block's end;
- an award may not take its block over budget;
- an award may not be reduced below what it has used.

check_project_dates() is run whenever a project's dates change: while the
project holds a site, its end may not move past its block's end, and no
award (removed ones included) may move to another block or out of one.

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
    """The block's awards: the organisation's awards on the site that joined
    it within the block, removed (terminated) ones included."""
    return (
        models.awards_with_joined(
            marketplace_models.Resource.objects.filter(
                offering=block.offering, project__customer=block.customer
            )
        )
        .filter(joined__gte=block.start_date, joined__lt=block.end_date)
        .select_related("project", "offering")
    )


def counted(resource) -> float:
    """What an award takes from its block: its allocation, or, once removed,
    what it used."""
    if resource.state == TERMINATED:
        return award_usage(resource)
    return allocation_of(resource.options, resource.offering) or 0.0


def allocated(block, exclude=None) -> float:
    """What the block's awards take from it, all together."""
    awards = members(block)
    if exclude is not None:
        awards = awards.exclude(pk=exclude)
    return sum(counted(a) for a in awards)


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
    joined = models.joined_date(resource)
    block = block_for(customer, resource.offering, joined)

    if is_new and (
        block is None or project.end_date is None or project.end_date > block.end_date
    ):
        raise ValidationError(
            {
                "allocation": (
                    f"{customer.name} allocates {resource.offering.name} from "
                    "allocation blocks, and an award must join the site and end "
                    f"within one of them; this award would join it on {joined} "
                    f"and its project ends {project.end_date or 'never'}."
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


def check_project_dates(project) -> None:
    """Refuse new dates for a project that break its awards' allocation
    blocks: while it holds a site, its end may not move past its block's end
    (nor be removed), and no award of it, removed ones included, may move to
    another block or out of one. An award brought into a block by the change
    (one that lay in none) must fit its end and budget. Raises
    ValidationError."""
    if project.pk is None:
        return
    old = (
        type(project)
        .objects.filter(pk=project.pk)
        .values("start_date", "end_date")
        .first()
    )
    if old is None or (
        old["start_date"] == project.start_date and old["end_date"] == project.end_date
    ):
        return
    end_changed = old["end_date"] != project.end_date
    awards = models.awards_with_joined(
        marketplace_models.Resource.objects.filter(
            project_id=project.pk, offering__type=PLUGIN_NAME
        )
    ).select_related("offering")
    for award in awards:
        offering = award.offering
        if not models.AllocationBlock.objects.filter(
            customer_id=project.customer_id, offering=offering
        ).exists():
            continue
        held = award.first_held.astimezone(datetime.UTC).date()
        joined = max(d for d in (project.start_date, held) if d is not None)
        was = block_for(project.customer, offering, award.joined)
        now = block_for(project.customer, offering, joined)
        if was is not None and now != was:
            raise ValidationError(
                {
                    "start_date": (
                        f"Its award on {offering.name} is in allocation block "
                        f"'{was.name}' ({was.start_date} to {was.end_date}); with "
                        f"this start date it would join the site on {joined}, "
                        "outside that block."
                    )
                }
            )
        if award.state == TERMINATED or now is None:
            continue
        if (end_changed or was is None) and (
            project.end_date is None or project.end_date > now.end_date
        ):
            raise ValidationError(
                {
                    "end_date": (
                        f"Its award on {offering.name} is in allocation block "
                        f"'{now.name}', which ends {now.end_date}; the project may "
                        f"not end after that while it holds {offering.name}."
                    )
                }
            )
        if was is None:
            others = allocated(now, exclude=award.pk)
            mine = counted(award)
            if others + mine > float(now.amount):
                unit = models.site_unit(offering)
                raise ValidationError(
                    {
                        "start_date": (
                            f"With these dates its award on {offering.name} would "
                            f"join allocation block '{now.name}', which has only "
                            f"{_number(max(0.0, float(now.amount) - others))} {unit} "
                            f"left, not {_number(mine)} {unit}."
                        )
                    }
                )


def check_project(sender, instance, **kwargs):
    """pre_save on structure Project."""
    check_project_dates(instance)


def project_dates(project) -> dict:
    """What dates the project may take, given its awards' allocation blocks:
    - "earliest_start_date", "latest_start_date": bounds on its start date
      (None where there is none) that keep each award in its block;
    - "latest_end_date": the latest end date (exclusive, as project end
      dates) while it holds a site in a block, and "end_date_required";
    - "blocks": each award's block.
    """
    earliest_start = latest_start = latest_end = None
    blocks = []
    awards = (
        models.awards_with_joined(
            marketplace_models.Resource.objects.filter(
                project=project, offering__type=PLUGIN_NAME
            )
        )
        .select_related("offering")
        .order_by("joined", "id")
    )
    for award in awards:
        block = block_for(project.customer, award.offering, award.joined)
        if block is None:
            continue
        live = award.state != TERMINATED
        held = award.first_held.astimezone(datetime.UTC).date()
        if held < block.start_date:
            earliest_start = max(filter(None, (earliest_start, block.start_date)))
        last_start = block.end_date - datetime.timedelta(days=1)
        latest_start = min(filter(None, (latest_start, last_start)))
        if live:
            latest_end = min(filter(None, (latest_end, block.end_date)))
        blocks.append(
            {
                "uuid": block.uuid.hex,
                "name": block.name,
                "offering_uuid": award.offering.uuid.hex,
                "offering_name": award.offering.name,
                "start_date": block.start_date,
                "end_date": block.end_date,
                "resource_uuid": award.uuid.hex,
                "joined": award.joined,
                "live": live,
            }
        )
    return {
        "project_uuid": project.uuid.hex,
        "in_allocation_block": bool(blocks),
        "earliest_start_date": earliest_start,
        "latest_start_date": latest_start,
        "latest_end_date": latest_end,
        "end_date_required": latest_end is not None,
        "blocks": blocks,
    }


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
    - "awards": each award's allocation and use (a removed award's
      allocation is what it used).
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
        used = award_usage(resource)
        allocation = (
            used
            if resource.state == TERMINATED
            else allocation_of(resource.options, resource.offering) or 0.0
        )
        awards.append(
            {
                "resource_uuid": resource.uuid.hex,
                "resource_name": resource.name,
                "project_uuid": resource.project.uuid.hex,
                "project_name": resource.project.name,
                "start_date": resource.project.start_date,
                "end_date": resource.project.end_date,
                "joined": resource.joined,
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
        "awards": sorted(awards, key=lambda a: (a["joined"], a["project_name"])),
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
        allocated_ = sum(counted(a) for a in awards)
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
        if a.joined < start
        or a.joined >= end
        or (
            a.state != TERMINATED
            and (a.project.end_date is None or a.project.end_date > end)
        )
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
