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

- an award may not be given or raised an allocation outside the blocks
  (unless by staff);
- a new award within a block must end by the block's end;
- an award may not take its block over budget;
- an award may not be reduced below what it has used.

An organisation with any allocation block is under block control: it may
allocate only on the sites, and for the dates, its blocks cover. Anywhere
else it is as if it had been allocated nothing, so setting or raising an
allocation above zero there is refused, unless staff decide it. Lowering an
allocation, or setting it to zero, is always allowed. Who decides is the
user of the request (carried into background tasks with the event context);
for an update order, its author, when it is completed; for an award a call
makes outside a request, whoever completed the call's decision. Nobody, or
the system robot, counts as not staff.

check_project_dates() is run whenever a project's dates change: while the
project holds a site, its end may not move past its block's end, and no
award (removed ones included) may move to another block or out of one.

Any other save is let through, so an award brought in over budget can still
be synced and reduced. Organisations without any block are not limited.
"""

import datetime
import threading

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from waldur_core.core import models as core_models
from waldur_core.logging.middleware import get_event_context
from waldur_mastermind.marketplace import models as marketplace_models
from waldur_mastermind.marketplace import utils as marketplace_utils
from waldur_mastermind.marketplace.enums import OrderStates, OrderTypes
from waldur_mastermind.marketplace_openportal_remote import PLUGIN_NAME
from waldur_mastermind.proposal import models as proposal_models

from . import models, utils

TERMINATED = marketplace_models.Resource.States.TERMINATED
ROBOT = "system_robot"
# Where UPDATE_RESOURCE_OPTIONS on an award may come from, as for the
# marketplace's own option updates.
OPTION_SOURCES = ["project", "project.customer", "offering.customer"]

# Update orders being completed in this thread: resource pk -> the order's
# author, who decided the change (see check_order).
_completing = threading.local()
# Awards being raised by a move within their block in this thread: the move
# leaves the block's total unchanged, so its budget is not re-checked.
_moving = threading.local()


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


def acting_user():
    """Who is acting: the request's user, carried into background tasks with
    the event context; None outside a request."""
    uuid = (get_event_context() or {}).get("user_uuid")
    if not uuid:
        return None
    return core_models.User.objects.filter(uuid=uuid).first()


def _decider(resource):
    """Who decides an award's allocation change: the acting user; else, for
    a new award in a project made from a call (placed outside a request),
    whoever completed the call's decision. None for the system."""
    user = acting_user()
    if user is None and resource.pk is None and resource.project_id:
        proposal = (
            proposal_models.Proposal.objects.filter(project_id=resource.project_id)
            .select_related("approved_by")
            .first()
        )
        user = proposal.approved_by if proposal is not None else None
    return user


def is_staff(user) -> bool:
    """Staff decide over block control; the system robot, acting for a call
    or a schedule, does not."""
    return bool(user is not None and user.is_staff and user.username != ROBOT)


def is_controlled(customer) -> bool:
    """Whether the organisation is under block control: it has any allocation
    block, on any site."""
    return models.AllocationBlock.objects.filter(customer=customer).exists()


def _raises(new, old) -> bool:
    """Whether a change sets or raises an allocation above zero."""
    return new is not None and new > 0 and (old is None or new > old)


def _nothing_to_allocate(customer, offering, joined) -> ValidationError:
    return ValidationError(
        {
            "allocation": (
                f"There is no allocation block for {customer.name} on "
                f"{offering.name} covering {joined}: nothing is available to "
                "allocate there."
            )
        }
    )


def check_gate(resource, new, old, decided_by) -> None:
    """Refuse setting or raising an award's allocation above zero where its
    organisation is under block control and no block of it on the site
    covers the date the award joins the site, unless staff decide it."""
    if not _raises(new, old) or is_staff(decided_by):
        return
    customer = resource.project.customer
    if not is_controlled(customer):
        return
    joined = models.joined_date(resource)
    if block_for(customer, resource.offering, joined) is None:
        raise _nothing_to_allocate(customer, resource.offering, joined)


def check(resource) -> None:
    """Refuse an award's allocation that breaks its organisation's allocation
    blocks (see the module docstring). Raises ValidationError."""
    if not is_site(resource.offering) or resource.state == TERMINATED:
        return
    completing = getattr(_completing, "authors", {})
    decided_by = completing.pop(resource.pk, None) if resource.pk else None
    new = allocation_of(resource.options, resource.offering)
    is_new = resource.pk is None
    old = _previous_allocation(resource)
    if not is_new and new == old:
        return

    project = resource.project
    customer = project.customer
    if not is_controlled(customer):
        return

    unit = models.site_unit(resource.offering)
    joined = models.joined_date(resource)
    block = block_for(customer, resource.offering, joined)

    if block is None:
        if _raises(new, old) and not is_staff(decided_by or _decider(resource)):
            raise _nothing_to_allocate(customer, resource.offering, joined)
        return
    if is_new and (project.end_date is None or project.end_date > block.end_date):
        raise ValidationError(
            {
                "allocation": (
                    f"Allocation block '{block.name}' on {resource.offering.name} "
                    f"ends {block.end_date}, and an award in it must end by then; "
                    f"this award's project ends {project.end_date or 'never'}."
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

    if resource.pk in getattr(_moving, "pks", ()):
        return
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


def check_order(order) -> None:
    """An update order that changes an award's allocation is decided by its
    author: refuse it when it is placed if block control forbids it, and when
    it is completed (by a background task, or by the site), let its author,
    not whoever completes it, stand as the one who decided."""
    if order.type != OrderTypes.UPDATE or not is_site(order.offering):
        return
    new_options = (order.attributes or {}).get("new_options") or {}
    if "allocation" not in new_options or order.resource is None:
        return
    resource = order.resource
    if order.pk is None:
        old = allocation_of(resource.options, resource.offering)
        new = allocation_of({**(resource.options or {}), **new_options}, order.offering)
        check_gate(resource, new, old, order.created_by)
    elif order.state == OrderStates.DONE and order.tracker.has_changed("state"):
        if not hasattr(_completing, "authors"):
            _completing.authors = {}
        _completing.authors[resource.pk] = order.created_by


def check_order_allocation(sender, instance, **kwargs):
    """pre_save on marketplace Order."""
    check_order(instance)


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


def _option_value(value: float):
    """An allocation as the site's options hold it: whole where it is."""
    return int(value) if float(value).is_integer() else float(value)


def _allocation_option(offering) -> dict:
    """The site's "allocation" resource option: its type and limits."""
    return ((offering.resource_options or {}).get("options") or {}).get(
        "allocation"
    ) or {}


def _whole_only(offering) -> bool:
    return _allocation_option(offering).get("type") == "integer"


def move_allocation(block, source, target, amount) -> dict:
    """Move ``amount`` of allocation from one live award in the block to
    another, in one transaction: the first is lowered and the second raised
    by the same, so the block's total is unchanged. Only the first award's
    unspent allocation (its allocation less what it has used) can move.
    Saving each award pushes its new allocation to the site, as an option
    change does. Raises ValidationError on the field concerned."""
    amount = float(amount)
    if amount <= 0:
        raise ValidationError({"amount": "The amount to move must be more than zero."})
    if source.pk == target.pk:
        raise ValidationError(
            {"to_resource_uuid": "An award's allocation cannot move to itself."}
        )
    unit = models.site_unit(block.offering)
    with transaction.atomic():
        # One move at a time in a block, and each award locked, in a fixed
        # order, so that nothing changes them between the checks and saves.
        models.AllocationBlock.objects.select_for_update().get(pk=block.pk)
        locked = {
            r.pk: r
            for r in marketplace_models.Resource.objects.select_for_update()
            .filter(pk__in=[source.pk, target.pk])
            .order_by("pk")
        }
        source, target = locked[source.pk], locked[target.pk]
        in_block = set(
            members(block)
            .filter(pk__in=[source.pk, target.pk])
            .values_list("pk", flat=True)
        )
        for field, award in (
            ("from_resource_uuid", source),
            ("to_resource_uuid", target),
        ):
            if award.pk not in in_block:
                raise ValidationError(
                    {
                        field: (
                            f"Award {award.uuid.hex} is not in allocation block "
                            f"'{block.name}'."
                        )
                    }
                )
            if award.state == TERMINATED:
                raise ValidationError(
                    {
                        field: (
                            f"Award {award.uuid.hex} has been removed from "
                            f"{block.offering.name}; its allocation cannot change."
                        )
                    }
                )
            if marketplace_utils.check_pending_order_exists(award):
                raise ValidationError(
                    {
                        field: (
                            f"Award {award.uuid.hex} has an order in progress; "
                            "wait for it to finish."
                        )
                    }
                )
        if _whole_only(block.offering) and not amount.is_integer():
            raise ValidationError(
                {"amount": f"{block.offering.name} allocates whole {unit} only."}
            )
        current = allocation_of(source.options, source.offering) or 0.0
        used = award_usage(source)
        unspent = max(0.0, current - used)
        if amount > unspent:
            raise ValidationError(
                {
                    "amount": (
                        f"Award {source.uuid.hex} is allocated {_number(current)} "
                        f"{unit} and has used {_number(used)} {unit}: only "
                        f"{_number(unspent)} {unit} is unspent and can move, not "
                        f"{_number(amount)} {unit}."
                    )
                }
            )
        source.options = {
            **(source.options or {}),
            "allocation": _option_value(current - amount),
        }
        source.save()
        raised = (allocation_of(target.options, target.offering) or 0.0) + amount
        # The site's limit on one award, as an option change is held to.
        cap = _allocation_option(block.offering).get("max")
        if cap not in (None, "") and raised > float(cap):
            raise ValidationError(
                {
                    "amount": (
                        f"{block.offering.name} allows an award at most "
                        f"{_number(float(cap))} {unit}; award {target.uuid.hex} "
                        f"would have {_number(raised)} {unit}."
                    )
                }
            )
        target.options = {**(target.options or {}), "allocation": _option_value(raised)}
        _moving.pks = {target.pk}
        try:
            target.save()
        finally:
            _moving.pks = set()
    return {
        "units": unit,
        "amount": amount,
        "from_resource_uuid": source.uuid.hex,
        "from_allocation": float(source.options["allocation"]),
        "to_resource_uuid": target.uuid.hex,
        "to_allocation": float(target.options["allocation"]),
    }
