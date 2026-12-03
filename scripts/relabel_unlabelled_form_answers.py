"""Find stored Formbricks answers still shown under a question id, and say why.

Answers are labelled from the flow's saved copy of each survey, and Sync
relabels the answers already stored - but only to the surveys that are steps
of the flow it syncs. An answer keeps its raw id (e.g.
"b4igl0elf3tpu7uxrz39hbiq") when:

- [OLD SURVEY]  its survey is no longer a step of the subject's flow (the
                flow's step was pointed at another survey, or the call was
                given another flow), so no Sync reaches it;
- [NOT A QUESTION NOW]  the survey has no question with that id any more
                (removed or replaced after the answer was given), so no
                label can be had from Formbricks;
- [EMPTY LABEL IN SURVEY]  the question is there, but its headline gives no
                text, so there is no label to store;
- [MISSED]      the survey does have the question: a relabel just did not
                reach this response.

With REPAIR_APPLY=1, every survey with unlabelled answers is read from
Formbricks and its stored answers are relabelled with its current wording,
as Sync does (only labels and their order change; answers and dates do not).
That fixes [OLD SURVEY] and [MISSED]; [NOT A QUESTION NOW] is reported only.

Prints proposal/project and survey ids, step keys and question ids - never
answers, names or emails.

    # report
    waldur shell < scripts/relabel_unlabelled_form_answers.py

    # relabel what Formbricks can still label
    REPAIR_APPLY=1 waldur shell < scripts/relabel_unlabelled_form_answers.py

    # only some proposals: PROPOSAL_UUIDS=<uuid>,<uuid>
"""

import os
from collections import Counter, defaultdict

from waldur_mastermind.proposal_forms import client, models, responses

APPLY = os.environ.get("REPAIR_APPLY") == "1"
ONLY = {
    u.strip().replace("-", "")
    for u in os.environ.get("PROPOSAL_UUIDS", "").split(",")
    if u.strip()
}


def where_in(value, target, path=""):
    """Paths in a survey definition where an "id" equals target."""
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            here = f"{path}.{key}" if path else key
            if key == "id" and item == target:
                found.append(path or "(top)")
            else:
                found.extend(where_in(item, target, here))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(where_in(item, target, f"{path}[{index}]"))
    return found


def stored_state(response, question_id):
    label = (response.question_labels or {}).get(question_id)
    if label is None:
        return "missing"
    return "empty" if not label else ("= id" if label == question_id else "set")


def describe(headline, label):
    """The shape of a question's headline, not its text."""
    if label:
        return f"set ({len(label)} chars)"
    if isinstance(headline, dict):
        sizes = {
            k: len(v or "") if isinstance(v, str) else type(v).__name__
            for k, v in headline.items()
        }
        return f"EMPTY, headline keys/raw lengths {sizes}"
    return f"EMPTY, headline {type(headline).__name__}"


def unlabelled(response):
    answers = responses._answers(response.raw_response)
    labels = response.question_labels or {}
    return sorted(k for k in answers if not labels.get(k) or labels.get(k) == k)


stored = models.FormStepResponse.objects.select_related(
    "proposal__round__call", "project"
).order_by("survey_id", "id")
if ONLY:
    stored = stored.filter(proposal__uuid__in=ONLY)

gaps = defaultdict(list)  # survey_id -> [(response, [question ids])]
for response in stored:
    missing = unlabelled(response)
    if missing:
        gaps[response.survey_id].append((response, missing))

summary = Counter()
print(
    f"{sum(len(v) for v in gaps.values())} stored response(s) with unlabelled answers, "
    f"across {len(gaps)} survey(s).\n"
)

for survey_id, items in gaps.items():
    try:
        survey = client.get_survey_definition(survey_id)
        live = {q["id"]: q["label"] for q in client.survey_questions(survey)}
        kinds = {q["id"]: q["type"] for q in client.survey_questions(survey)}
        raw = {
            e["id"]: e
            for e in [
                el for b in survey.get("blocks") or [] for el in b.get("elements") or []
            ]
            + list(survey.get("questions") or [])
        }
    except (client.FormbricksError, KeyError, TypeError, AttributeError) as e:
        survey, live = None, None
        print(
            f"survey {survey_id}: cannot be read from Formbricks ({type(e).__name__})"
        )
    else:
        print(f"survey {survey_id}: {len(live)} question(s) now")

    for response, missing in items:
        subject = response.proposal or response.project
        kind = "proposal" if response.proposal_id else "project"
        flow = responses.flow_for(subject)
        flow_surveys = {s["survey_id"] for s in (flow.steps if flow else [])}
        state = getattr(subject, "state", "") if kind == "proposal" else ""
        in_flow = survey_id in flow_surveys
        print(
            f"  {kind} {subject.uuid.hex}{f' ({state})' if state else ''}"
            f"  step {response.step_key}  response {response.uuid.hex}"
            f"  flow {flow.uuid.hex if flow else '-'}"
            f"{'' if in_flow else '  [OLD SURVEY: not a step of its flow now]'}"
        )
        for question_id in missing:
            if live is None:
                cause = "survey unreadable"
            elif question_id in live:
                cause = (
                    "[OLD SURVEY] labellable" if not in_flow else "[MISSED] labellable"
                )
                if not live[question_id]:
                    cause = "[EMPTY LABEL IN SURVEY]"
                cause += (
                    f" - type {kinds.get(question_id) or '?'}, stored label "
                    f"{stored_state(response, question_id)}, live label "
                    f"{describe(raw.get(question_id, {}).get('headline'), live[question_id])}"
                )
            else:
                paths = where_in(survey, question_id)
                cause = "[NOT A QUESTION NOW]" + (
                    f" - id found at {', '.join(paths)}"
                    if paths
                    else " - id not in the survey"
                )
            summary[cause.split(" - ")[0]] += 1
            print(f"      {question_id}: {cause}")

    if APPLY and live:
        count = responses.relabel_survey_responses(survey_id, live)
        print(f"  relabelled {count} stored response(s) to this survey")
        summary["responses relabelled"] += count
    print()

for label, count in sorted(summary.items()):
    print(f"  {count:>5}  {label}")
if not APPLY and any("labellable" in k for k in summary):
    print("\nDry run. Re-run with REPAIR_APPLY=1 to relabel the labellable ones.")
