# Allocation blocks

An **allocation block** is a budget an organisation allocates to its awards
on one OpenPortal-Remote site, between two dates. It is for organisations
that award on behalf of a main allocator (on the NCR portal, the HECs): for
example, 250,000 core-hours on Isambard 3 from 1 October 2026 to 30
September 2027. Code: `src/waldur_openportal/allocation_blocks.py`, model
`AllocationBlock`.

## The block

- **Per organisation and site.** A site is an OpenPortal-Remote offering,
  and the block is in its allocation unit (`allocation_unit` in the
  offering's settings). Blocks on different sites are never combined, even
  where their units look alike.
- **Dates.** `start_date` to `end_date`, the end exclusive as for project
  end dates: a block ending 1 October 2027 has 30 September as its last day.
- **No overlaps.** An organisation's blocks on one site may follow one
  another, but not overlap.
- **Set by staff.** Staff create and change blocks; the organisation's
  members see their own.
- **History and the future.** An organisation keeps its past blocks on a
  site, and blocks can be made ahead of time. A block may start in the past,
  to bring awards already running into it.
- **No award left behind.** A new block, or new dates for one, is refused if
  it would leave one of the organisation's live awards on the site in none
  of its blocks (one that started before every block, in a gap between them,
  or without a start date), or, for a new block, running past the block's
  end. Live means not terminated and the project not ended; awards without
  the site do not count. The refusal lists the awards. Only what the change
  would cause is refused: awards already in no block before it are left to
  the report below, and a block's other details can be changed while they
  are.

## Its awards

An award is an OpenPortal-Remote resource, and its allocation is the
resource's `allocation` option. It belongs to the block of its organisation
and site whose window holds its project's start date. Blocks on a site do
not overlap, so that is the only one, and nothing else is stored.

## The rules

Checked whenever an award's allocation is set or changed (a `pre_save` on
marketplace `Resource`), so every path is covered: API orders, awards made
from a call, option updates directly or by order, and admin edits. Where
the organisation has blocks on the site:

1. A **new award** must start and end within one block: its project's start
   date in the window, and its end date no later than the block's.
2. An award may not take its block **over budget**: all its awards'
   allocations together may not exceed the block's amount.
3. An award may not be **reduced below what it has used**. Unspent
   allocation moves between awards by reducing one, then raising another.

A refusal is a 400 that says why, with the figures in the site's unit.
Any other save of an award is let through, so an award brought in over
budget can still be synced and reduced, but not raised. Organisations
without blocks on a site are not limited there.

A block's amount cannot be lowered below what its awards are allocated, nor
its dates changed so that one of its awards no longer lies within it (the
API and the admin both check), and a block with awards cannot be removed.

## Reporting

`GET /api/openportal-allocation-blocks/<uuid>/summary/`, in the site's unit:

- `allocated`, `unallocated`: what the awards are allocated, and the rest;
- `spent`, `unspent`: what the awards have used (from the sites' usage
  reports, forfeits included), and what is allocated but not yet used;
- `days_total`, `days_left`: the window, and what is left of it;
- `expected_spent`: the budget spread evenly over the window, to today;
- `projected_spent`, `projected_unspent`: at the rate spent so far, what will
  be spent by the end, and the budget less that;
- `awards`: each award's dates, allocation and use.

List an organisation's blocks with `?customer_uuid=`; one card per block
(per site) on the organisation dashboard.

## Bringing existing awards in

Awards are members by their dates, so bringing existing awards in means
creating the blocks, starting the first early enough to hold the
organisation's oldest live award on the site (the rule above refuses one
that would not), and making sure each award's project dates lie within one. `scripts/report_allocation_blocks.py` lists, for each organisation with
blocks, the awards on those sites that lie in no block, and any block over
budget. An award moved to a new block is re-made as a new award there, so
that each block's record stays clean.
