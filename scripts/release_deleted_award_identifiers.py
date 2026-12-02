"""Find awards stuck because a deleted award holds their new identifier, and free it. Run on the AWARDING portal.

When a site moves an award onto another of its projects, it reports the
award under that project's identifier, and this portal follows. If an
earlier award on that project has since been deleted here, it still holds
the identifier, and before this fix the move was refused: every update for
the live award failed at its last step and left it "Pending".

The site's project for each award is the one its project link names
(RemoteProject.link_project, else the confirmed project_link): its id is
the site project's short name, so the identifier the site now uses is
"<that name>.<site portal>". For every live award (one with an allocation)
whose identifier names a different project, this reports:

- [FREE]     nothing holds the new identifier: the award moves by itself on
             its next update (with REPAIR_APPLY=1 it is moved now);
- [RELEASE]  a DELETED award holds it: with REPAIR_APPLY=1 the deleted award
             is renamed "<identifier>_deleted_<its id>", with an audit entry,
             and the live award takes the identifier;
- [CLASH]    a LIVE award holds it: a real conflict, left for a person.

    # see what it would change
    waldur shell < scripts/release_deleted_award_identifiers.py

    # do it
    REPAIR_APPLY=1 waldur shell < scripts/release_deleted_award_identifiers.py

Written to run on older code as well as current: it uses only fields both
have. Prints award identifiers, destinations and ids, not personal data.
"""

import os
from collections import Counter

from django.db import transaction

from waldur_openportal import models

APPLY = os.environ.get("REPAIR_APPLY") == "1"
DELETED = "deleted"


def site_project(remote_project):
    """The site project the award links to, by its short name, or None."""
    for link in (
        remote_project.link_project,
        (remote_project.last_confirmed_details or {}).get("project_link"),
    ):
        if isinstance(link, dict) and link.get("id"):
            return str(link["id"])
    return None


def release(holder, taken_by):
    """Rename a deleted award's identifier so that another may take it."""
    old = holder.identifier
    new = f"{old}_deleted_{holder.pk}"
    models.RemoteProject.objects.filter(pk=holder.pk).update(identifier=new)
    models.RemoteProjectAuditEntry.objects.create(
        remote_project=holder,
        event_type="state_changed",
        note=(
            f"Identifier {old} released to award #{taken_by.pk}, which the site "
            f"has moved onto that project; this deleted award is now {new}."
        ),
    )
    return new


def move(remote_project, new):
    """Point a live award, and its allocation, at the new identifier."""
    models.RemoteProject.objects.filter(pk=remote_project.pk).update(identifier=new)
    allocation = remote_project.remote_allocation
    type(allocation).objects.filter(pk=allocation.pk).update(
        remote_project_identifier=new
    )


summary = Counter()

for remote_project in (
    models.RemoteProject.objects.exclude(identifier=None)
    .exclude(remote_allocation=None)
    .exclude(state=DELETED)
    .select_related("remote_allocation")
    .order_by("destination", "identifier")
):
    project, _, portal = remote_project.identifier.rpartition(".")
    linked = site_project(remote_project)
    if not project or not portal or not linked:
        summary["no project link or unparsable identifier: left alone"] += 1
        continue
    if linked == project:
        summary["matches its project"] += 1
        continue

    old = remote_project.identifier
    new = f"{linked}.{portal}"
    allocation = remote_project.remote_allocation
    where = (
        f"{old} -> {new} @ {remote_project.destination} (award #{remote_project.pk})"
    )

    if allocation.remote_project_identifier not in (old, None, ""):
        summary["allocation names something else: left alone"] += 1
        print(
            f"  [SKIP]    {where}: its allocation holds {allocation.remote_project_identifier!r}"
        )
        continue

    holders = list(
        models.RemoteProject.objects.filter(
            destination=remote_project.destination, identifier=new
        ).exclude(pk=remote_project.pk)
    )
    live = [h for h in holders if h.state != DELETED]
    if live:
        summary["held by a live award: left alone"] += 1
        print(
            f"  [CLASH]   {where}: held by live award "
            + ", ".join(f"#{h.pk} ({h.state})" for h in live)
        )
        continue

    if holders:
        summary["released" if APPLY else "to release"] += 1
        print(
            f"  [RELEASE] {where}: held by deleted award "
            + ", ".join(f"#{h.pk}" for h in holders)
        )
    else:
        summary["moved" if APPLY else "to move"] += 1
        print(f"  [FREE]    {where}")

    if APPLY:
        with transaction.atomic():
            for holder in holders:
                renamed = release(holder, remote_project)
                print(f"            deleted award #{holder.pk} is now {renamed}")
            move(remote_project, new)

print()
for label, count in sorted(summary.items()):
    print(f"  {count:>6}  {label}")
if summary["to release"] or summary["to move"]:
    print("\nDry run. Re-run with REPAIR_APPLY=1 to write.")
elif APPLY and (summary["released"] or summary["moved"]):
    print(
        "\nThe next sync sends each moved award again; it should come back "
        "Active once the site confirms it."
    )
