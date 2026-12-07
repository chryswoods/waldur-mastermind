"""Allocation blocks and the awards they hold, for bringing existing awards in.
Read-only. Run on the awarding portal (e.g. NCR).

For each organisation with allocation blocks on a site:

- each block: its window, budget, what its awards take from it (a removed
  award, what it used), and how many awards; [OVER BUDGET] if that is more
  than the block (possible only for awards brought in from before blocks);
- [ENDS LATE] a live award in a block whose project ends after the block;
- [IN NO BLOCK] a live award on that site that joined it outside all of the
  organisation's blocks (an award joins its site on the later of its
  project's start and the first time the project held the site): its
  project's start date needs moving into one, or the award re-making in one;
- [NO BLOCK ON SITE] a live award of an organisation with blocks, on a site
  where it has none: under block control it has nothing to allocate there,
  so the award can be lowered but not raised (unless by staff).

    kubectl exec -i deploy/waldur-mastermind-worker -- \\
        sh -c 'waldur shell' < report_allocation_blocks.py

Prints organisation names, project and award ids, dates and amounts - no
people's details.
"""

from collections import defaultdict

from waldur_mastermind.marketplace import models as marketplace_models
from waldur_mastermind.marketplace_openportal_remote import PLUGIN_NAME
from waldur_openportal import allocation_blocks, models


def number(value):
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}"


groups = defaultdict(list)
for block in models.AllocationBlock.objects.select_related(
    "customer", "offering"
).order_by("customer__name", "offering__name", "start_date", "id"):
    groups[(block.customer, block.offering)].append(block)

totals = defaultdict(int)
for (customer, offering), blocks in groups.items():
    unit = models.site_unit(offering)
    print(f"{customer.name} ({customer.uuid.hex}) on {offering.name} [{unit}]")
    in_blocks = set()
    for block in blocks:
        awards = list(allocation_blocks.members(block))
        in_blocks.update(a.pk for a in awards)
        allocated = allocation_blocks.allocated(block)
        over = allocated > float(block.amount)
        print(
            f"  block {block.uuid.hex} '{block.name}' {block.start_date} to "
            f"{block.end_date}: {number(allocated)} of {number(block.amount)} {unit} "
            f"allocated, {len(awards)} award(s)" + ("  [OVER BUDGET]" if over else "")
        )
        totals["blocks"] += 1
        totals["over budget"] += over
        for award in awards:
            if award.state == marketplace_models.Resource.States.TERMINATED:
                continue
            if (
                award.project.end_date is None
                or award.project.end_date > block.end_date
            ):
                print(
                    f"    [ENDS LATE] award {award.uuid.hex} project "
                    f"{award.project.slug} ends {award.project.end_date or 'never'}"
                )
                totals["ends late"] += 1
    outside = (
        models.awards_with_joined(
            marketplace_models.Resource.objects.filter(
                offering=offering, project__customer=customer
            )
        )
        .exclude(state=marketplace_models.Resource.States.TERMINATED)
        .exclude(pk__in=in_blocks)
        .select_related("project")
        .order_by("joined", "id")
    )
    for award in outside:
        allocation = allocation_blocks.allocation_of(award.options, award.offering)
        print(
            f"  [IN NO BLOCK] award {award.uuid.hex} project {award.project.slug} "
            f"{award.project.start_date or '?'} to {award.project.end_date or '?'} "
            f"(joined the site {award.joined}), "
            f"{number(allocation or 0)} {unit}"
        )
        totals["in no block"] += 1
    print()

# Under block control an organisation allocates only where its blocks are:
# its awards on sites where it has none can no longer be raised.
controlled = {customer for customer, _offering in groups}
for customer in sorted(controlled, key=lambda c: c.name):
    with_blocks = {o.pk for c, o in groups if c == customer}
    elsewhere = (
        marketplace_models.Resource.objects.filter(
            project__customer=customer, offering__type=PLUGIN_NAME
        )
        .exclude(offering__in=with_blocks)
        .exclude(state=marketplace_models.Resource.States.TERMINATED)
        .select_related("project", "offering")
        .order_by("offering__name", "id")
    )
    for award in elsewhere:
        allocation = allocation_blocks.allocation_of(award.options, award.offering)
        print(
            f"[NO BLOCK ON SITE] {customer.name}: award {award.uuid.hex} project "
            f"{award.project.slug} on {award.offering.name}, "
            f"{number(allocation or 0)} {models.site_unit(award.offering)}"
        )
        totals["no block on site"] += 1

for label in ("blocks", "over budget", "ends late", "in no block", "no block on site"):
    print(f"  {totals[label]:>5}  {label}")
