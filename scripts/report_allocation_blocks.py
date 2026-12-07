"""Allocation blocks and the awards they hold, for bringing existing awards in.
Read-only. Run on the awarding portal (e.g. NCR).

For each organisation with allocation blocks on a site:

- each block: its window, budget, what its awards are allocated, and how
  many awards; [OVER BUDGET] if they are allocated more than the block
  (possible only for awards brought in from before blocks);
- [ENDS LATE] an award in a block whose project ends after the block;
- [IN NO BLOCK] a live award on that site that lies in none of the
  organisation's blocks: its project dates need moving into one, or the
  award re-making in one, as allocation blocks require.

    kubectl exec -i deploy/waldur-mastermind-worker -- \\
        sh -c 'waldur shell' < report_allocation_blocks.py

Prints organisation names, project and award ids, dates and amounts - no
people's details.
"""

from collections import defaultdict

from waldur_mastermind.marketplace import models as marketplace_models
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
        allocated = sum(
            allocation_blocks.allocation_of(a.options, a.offering) or 0.0
            for a in awards
        )
        over = allocated > float(block.amount)
        print(
            f"  block {block.uuid.hex} '{block.name}' {block.start_date} to "
            f"{block.end_date}: {number(allocated)} of {number(block.amount)} {unit} "
            f"allocated, {len(awards)} award(s)" + ("  [OVER BUDGET]" if over else "")
        )
        totals["blocks"] += 1
        totals["over budget"] += over
        for award in awards:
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
        marketplace_models.Resource.objects.filter(
            offering=offering, project__customer=customer
        )
        .exclude(state=marketplace_models.Resource.States.TERMINATED)
        .exclude(pk__in=in_blocks)
        .select_related("project")
        .order_by("project__start_date", "id")
    )
    for award in outside:
        allocation = allocation_blocks.allocation_of(award.options, award.offering)
        print(
            f"  [IN NO BLOCK] award {award.uuid.hex} project {award.project.slug} "
            f"{award.project.start_date or '?'} to {award.project.end_date or '?'}, "
            f"{number(allocation or 0)} {unit}"
        )
        totals["in no block"] += 1
    print()

for label in ("blocks", "over budget", "ends late", "in no block"):
    print(f"  {totals[label]:>5}  {label}")
