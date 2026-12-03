"""Setting up a flow's surveys in Formbricks, so nobody has to by hand.

For each survey a flow uses, Waldur needs:

- single-use links on, unencrypted: Waldur mints one link per applicant and
  form, and recognises the response by the link's id;
- the hidden fields `proposal_uuid`, `call_uuid` and `round_uuid` (and, for
  an end-of-project flow, `project_uuid`), so staff browsing Formbricks can
  see whose response is whose, and filter by call and round (Waldur itself
  trusts only the link); an end-of-project survey also needs `user_name`,
  `user_email` and `project_name`, which Waldur writes into each response
  (never the link);
- every ending redirecting back to the proposal in Waldur (for an
  end-of-project flow, the project).

A survey's endings can return to one kind of page only, so a survey that is
a step of both an application flow and an end-of-project flow is reported
as a problem and left alone.

("Anonymize responses", which stops Formbricks keeping the page URL, browser
and country with each response, is worth turning on by hand where a
Formbricks version has it. Sync leaves it alone: Formbricks 4.9 reports the
setting but does not keep it, so it could never be in sync there.)

plan() works out what is missing, without changing anything; apply() makes
those changes. Syncing also keeps a copy of what each survey asks on the
flow, which labels the answers, and relabels the answers already stored
with it, so a survey edited after it went live reads right once synced.
Formbricks merges an update into the stored survey, so only
these settings are ever sent: questions, logic, styling and everything else
are never written. Only surveys that are a step of a flow are touched.
"""

import logging
import secrets
import string

from django.urls import reverse

from . import client, models, responses

logger = logging.getLogger(__name__)

PROPOSAL_HIDDEN_FIELD = "proposal_uuid"
PROJECT_HIDDEN_FIELD = "project_uuid"
Purposes = models.FormFlow.Purposes

# The hidden fields a flow's surveys need, by what the flow is for. The IDs
# are set on every link Waldur issues: labels only, as the person filling in
# can edit them in the link, so Waldur never reads them back.
HIDDEN_FIELDS = {
    Purposes.APPLICATION: (PROPOSAL_HIDDEN_FIELD, "call_uuid", "round_uuid"),
    Purposes.CLOSING: (
        PROJECT_HIDDEN_FIELD,
        PROPOSAL_HIDDEN_FIELD,
        "call_uuid",
        "round_uuid",
        # Not on the link: Waldur writes these into each response once it
        # arrives (responses.write_identity), and Formbricks keeps only the
        # survey's own fields.
        *responses.IDENTITY_FIELDS,
    ),
}
# The hidden field naming the page an ending returns to.
RETURN_FIELD = {
    Purposes.APPLICATION: PROPOSAL_HIDDEN_FIELD,
    Purposes.CLOSING: PROJECT_HIDDEN_FIELD,
}
RETURN_LABEL = {
    Purposes.APPLICATION: "Back to your proposal",
    Purposes.CLOSING: "Back to your project",
}


def return_url(api_base_url, survey_id, purpose=Purposes.APPLICATION) -> str:
    """Where a survey's endings send whoever filled it in: Waldur's return
    endpoint, which takes them on to the proposal (or, for an end-of-project
    form, the project) in HomePort. Formbricks fills in the #recall:...# part
    from the hidden field when the survey ends."""
    path = reverse("proposal-form-return")
    field = RETURN_FIELD[purpose]
    return (
        f"{api_base_url.rstrip('/')}{path}?survey={survey_id}"
        f"&{field}=#recall:{field}/fallback:#"
    )


def _new_ending_id() -> str:
    # Formbricks ids are cuid2: lower-case letters and digits, starting with
    # a letter.
    alphabet = string.ascii_lowercase + string.digits
    return "c" + "".join(secrets.choice(alphabet) for _ in range(23))


def plan(survey: dict, ending_url: str, purpose=Purposes.APPLICATION) -> dict:
    """What has to change in a survey: {"changes": {setting: new value},
    "notes": [what each change does, readably], "problems": [what Waldur
    cannot fix itself]}."""
    changes = {}
    notes = []
    problems = []

    if survey.get("type") != "link":
        problems.append(
            f"The survey is a {survey.get('type') or 'non-link'} survey; it must be a "
            "link survey to be filled in from Waldur."
        )
    status = survey.get("status")
    if status != "inProgress":
        problems.append(
            f"The survey is {status or 'not published'}: applicants cannot fill it "
            "in until it is published (in progress) in Formbricks."
        )

    single_use = survey.get("singleUse") or {}
    if not single_use.get("enabled") or single_use.get("isEncrypted"):
        changes["singleUse"] = {
            **single_use,
            "enabled": True,
            "isEncrypted": False,
        }
        notes.append("Turn on single-use links (unencrypted).")

    hidden = survey.get("hiddenFields") or {}
    field_ids = list(hidden.get("fieldIds") or [])
    missing_fields = [f for f in HIDDEN_FIELDS[purpose] if f not in field_ids]
    if not hidden.get("enabled") or missing_fields:
        changes["hiddenFields"] = {
            **hidden,
            "enabled": True,
            "fieldIds": field_ids + missing_fields,
        }
        if missing_fields:
            notes.append(f"Add the hidden fields {', '.join(missing_fields)}.")
        else:
            notes.append("Turn on hidden fields.")

    endings = survey.get("endings") or []
    new_endings = []
    for ending in endings:
        if ending.get("type") == "redirectToUrl" and ending.get("url") == ending_url:
            new_endings.append(ending)
            continue
        new_endings.append(
            {
                "id": ending["id"],
                "type": "redirectToUrl",
                "url": ending_url,
                "label": ending.get("label") or RETURN_LABEL[purpose],
            }
        )
    if not new_endings:
        new_endings.append(
            {
                "id": _new_ending_id(),
                "type": "redirectToUrl",
                "url": ending_url,
                "label": RETURN_LABEL[purpose],
            }
        )
    if new_endings != endings:
        changes["endings"] = new_endings
        replaced = sum(1 for old, new in zip(endings, new_endings) if old != new)
        if endings:
            notes.append(
                f"Make {replaced} of {len(endings)} ending(s) redirect back to the "
                "proposal in Waldur."
            )
        else:
            notes.append("Add an ending that redirects back to the proposal in Waldur.")

    return {"changes": changes, "notes": notes, "problems": problems}


def _purpose_conflict(flow, survey_id) -> str:
    """Why the survey cannot be set up for this flow, if it is also a step of
    a flow for the other purpose; empty otherwise."""
    others = [
        other.key
        for other in models.FormFlow.objects.exclude(purpose=flow.purpose)
        if any(step["survey_id"] == survey_id for step in other.steps)
    ]
    if not others:
        return ""
    return (
        "The survey is also a step of "
        + ", ".join(sorted(others))
        + ", which is for "
        + ("end of project" if flow.purpose == Purposes.APPLICATION else "applications")
        + "; its endings can return to only one kind of page. Use a copy of "
        "the survey for one of them."
    )


def check_flow(flow, api_base_url) -> list:
    """Each step's survey as Formbricks has it now, and what Sync would
    change: in Formbricks, and the labels of the answers Waldur has stored.
    Reads only."""
    results = []
    for step in flow.steps:
        result = {
            "key": step["key"],
            "survey_id": step["survey_id"],
            "survey_name": "",
            "changes": [],
            "problems": [],
            "questions": [],
        }
        conflict = _purpose_conflict(flow, step["survey_id"])
        try:
            survey = client.get_survey_definition(step["survey_id"])
        except client.FormbricksError as e:
            result["problems"].append(str(e))
        else:
            planned = plan(
                survey,
                return_url(api_base_url, step["survey_id"], flow.purpose),
                flow.purpose,
            )
            if conflict:
                planned = {"notes": [], "problems": [conflict]}
            result["survey_name"] = survey.get("name") or ""
            result["changes"] = planned["notes"]
            result["problems"] = planned["problems"]
            result["questions"] = client.survey_questions(survey)
            # Answers already stored take the survey's current wording only
            # at Sync: say so, so that Sync is offered for them even when
            # every setting in Formbricks is right.
            stale = responses.responses_to_relabel(
                step["survey_id"], {q["id"]: q["label"] for q in result["questions"]}
            )
            if stale:
                result["changes"] = [
                    *result["changes"],
                    f"Relabel {stale} {'response' if stale == 1 else 'responses'} "
                    "already stored in Waldur with the survey's current questions.",
                ]
        result["in_sync"] = not result["changes"] and not result["problems"]
        results.append(result)
    return results


def sync_flow(flow, api_base_url, user=None) -> list:
    """Make each step's survey ready, re-reading it immediately before
    writing so the change is worked out against the survey as it is now.
    Stores what each survey asks on the flow. Returns check_flow's shape,
    after the changes."""
    synced = {}
    for step in flow.steps:
        survey_id = step["survey_id"]
        try:
            survey = client.get_survey_definition(survey_id)
        except client.FormbricksError:
            continue  # reported by the check below
        planned = plan(
            survey, return_url(api_base_url, survey_id, flow.purpose), flow.purpose
        )
        if planned["changes"] and not _purpose_conflict(flow, survey_id):
            survey = client.update_survey(survey_id, planned["changes"])
            logger.info(
                "Formbricks survey %s updated by %s: %s",
                survey_id,
                getattr(user, "username", "system"),
                ", ".join(sorted(planned["changes"])),
            )
        synced[survey_id] = {
            "name": survey.get("name") or "",
            "questions": client.survey_questions(survey),
            "hidden_fields": sorted(client.survey_hidden_fields(survey)),
        }
    flow.survey_schemas = synced
    flow.save(update_fields=["survey_schemas", "modified"])
    # The answers already stored take the survey's current wording too, so
    # a survey edited after it went live reads right once synced.
    for survey_id, schema in synced.items():
        count = responses.relabel_survey_responses(
            survey_id, {q["id"]: q["label"] for q in schema["questions"]}
        )
        if count:
            logger.info(
                "Relabelled %s stored response(s) to Formbricks survey %s.",
                count,
                survey_id,
            )
    return check_flow(flow, api_base_url)
