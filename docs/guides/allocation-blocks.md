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
  of its blocks (one that joined the site before every block or in a gap
  between them), or, for a new block, running past the block's
  end. Live means not terminated and the project not ended; awards without
  the site do not count. The refusal lists the awards. Only what the change
  would cause is refused: awards already in no block before it are left to
  the report below, and a block's other details can be changed while they
  are.

## Its awards

An award is an OpenPortal-Remote resource, and its allocation is the
resource's `allocation` option. It belongs to the block of its organisation
and site whose window holds the date it **joined the site**: the later of
its project's start date and the first time the project held the site (its
earliest resource on the offering, removed ones included). Blocks on a site
do not overlap, so that is the only one, and nothing else is stored.

- **Sticky.** Removing the site from a project and adding it again keeps the
  award in the same block, so one award's time on a site never spans two
  blocks. To continue in a new block, the award is re-made (a new project
  with new dates) and the site added there.
- **Removed awards still count.** A terminated award stays in its block and
  takes from it what it used; its unused allocation is free again.
- **A project may start before its block** if it only takes the site within
  it, as long as it ends by the block's end while it holds the site.

## Block control

An organisation with any allocation block is **under block control**: it
may allocate only on the sites, and for the dates, its blocks cover. On any
other site, or outside its blocks' windows, it is as if it had been
allocated nothing, so staff do not have to exclude every other site. Its
allow-list of sites is the set of sites it has blocks on.

- Setting or raising an award's allocation above zero is refused unless one
  of the organisation's blocks on the site covers the date the award joins
  the site (for an award made now, the later of its project's start and
  today). Lowering an allocation, or setting it to zero, is always allowed.
- **Staff are exempt** (`is_staff`), so they can allocate for an
  organisation anywhere; they are still bound by a block's budget and an
  award's usage. Support users are not exempt.
- Who decides: the user of the request (carried into background tasks with
  the event context). An update order is decided by its author, checked
  when it is placed and not re-judged when it completes. An award a call
  makes outside a request is decided by whoever completed the call's
  decision. The system robot, or nobody, is not staff.
- A site whose blocks have all ended is closed to new allocations until
  staff add or extend a block.

The refusal is a 400 on `allocation`: "There is no allocation block for
*organisation* on *site* covering *date*: nothing is available to allocate
there."

## The rules

Checked whenever an award's allocation is set or changed (a `pre_save` on
marketplace `Resource`), so every path is covered: API orders, awards made
from a call, option updates directly or by order, and admin edits. Where
the organisation has blocks on the site:

1. A **new award** must join the site within a block (see block control
   above), and, in a block, its project end no later than the block's end.
2. An award may not take its block **over budget**: all its awards'
   allocations together may not exceed the block's amount.
3. An award may not be **reduced below what it has used**. Unspent
   allocation moves between awards by reducing one, then raising another.

4. While a project holds the site, its **end date** may not move past its
   block's end (nor be removed), and no change of its **start date** may
   move one of its awards, removed ones included, to another block or out
   of one. A change that brings an award that lay in no block into one must
   fit that block's end and budget. Once the site is removed, the project's
   dates are free (the removed award stays where it was).

A refusal is a 400 that says why, with the figures in the site's unit.
Any other save of an award is let through, so an award brought in over
budget can still be synced and reduced, but not raised. Organisations
without any block are not limited.

A block's amount cannot be lowered below what its awards are allocated, nor
its dates changed so that one of its awards no longer lies within it (the
API and the admin both check), and a block with awards cannot be removed.

## Moving allocation between awards

`POST /api/openportal-allocation-blocks/<uuid>/move_allocation/` with
`{from_resource_uuid, to_resource_uuid, amount}` lowers the first award by
`amount` and raises the second by the same, in one transaction, so the
block's total is unchanged. Both new allocations are saved as an option
change saves them, which pushes them to the site.

- Both awards must be live (not terminated) awards in this block, have no
  order in progress, and be different; otherwise a 400 on the field
  concerned.
- `amount` must be more than zero and no more than the first award's
  unspent allocation (its allocation less what it has used); where the
  site's allocation is a whole number, a whole number. Otherwise a 400 on
  `amount`.
- For staff, and for those who may update both awards' options
  (`UPDATE_RESOURCE_OPTIONS` on their project, organisation or the site's
  provider). The block is looked up among those the caller may see, so
  another organisation's block is a 404; an award that does not exist and
  one the caller may not change get the same 400. The terms-of-service
  consent check of an option change applies.
- The receiving award may not exceed the site's limit on one award (the
  `allocation` resource option's `max`).
- Block control applies as for any change, and the budget is not re-checked
  (the total does not change), so a move works in a block brought in over
  budget.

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
(per site) on the organisation dashboard. `?covers=<date>` lists the blocks
whose window holds that date: with `customer_uuid`, the sites open to an
award joining then.

`GET /api/openportal-allocation-blocks/project_dates/?project_uuid=`, for
anyone who can see the project, says whether its awards are in blocks and
what dates it may take, so a date editor can limit them:

- `earliest_start_date`, `latest_start_date`: bounds on the start date that
  keep each award in its block (null where there is none: an award that
  joined its site after its block started does not limit how early the
  project may start);
- `latest_end_date`: the latest end date (exclusive) while it holds a site in
  a block, and `end_date_required`;
- `blocks`: each award's block, when the award joined its site, and whether
  it still holds the site.

## Bringing existing awards in

Awards are members by their dates, so bringing existing awards in means
creating the blocks, starting the first early enough to hold the
organisation's oldest live award on the site (the rule above refuses one
that would not), and making sure each award's project dates lie within one. `scripts/report_allocation_blocks.py` lists, for each organisation with
blocks, the awards on those sites that lie in no block, and any block over
budget. An award moved to a new block is re-made as a new award there, so
that each block's record stays clean.
