"""An awarding portal follows the receiving portal to a corrected project identifier.

brics minted its projects' identifiers with the sending portal's name
("u6uk.airr" for "u6uk.brics") until September 2026, and the awarding portal
stored that identifier twice: on the allocation, and as the award record's
key. When brics corrected its identifiers, update_mapping logged that it was
changing the stored one but called a setter that refuses any change, so every
update failed at its last step and 317 awards sat in "Pending".
"""

import io
import os
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import openportal
from django.test import TestCase

from waldur_core.structure.tests import factories as structure_factories
from waldur_core.structure.tests import fixtures as structure_fixtures
from waldur_openportal import models

DESTINATION = "airr.brics.isambard-ai"
SCRIPT = (
    Path(__file__).resolve().parents[3] / "scripts/repair_remote_award_identifiers.py"
)


class AwardFixture:
    def setUp(self):
        self.fixture = structure_fixtures.ProjectFixture()
        self.settings = structure_factories.ServiceSettingsFactory(
            customer=self.fixture.customer
        )
        self.number = 0

    def award(self, identifier, destination=DESTINATION, with_allocation=True):
        self.number += 1
        allocation = None
        if with_allocation:
            allocation = models.RemoteAllocation.objects.create(
                name=f"award {self.number}",
                project=self.fixture.project,
                service_settings=self.settings,
                backend_id=f"airr-gw_{self.number}.airr",
                remote_project_identifier=identifier,
            )
        return models.RemoteProject.objects.create(
            destination=destination,
            identifier=identifier,
            state=models.RemoteProjectState.PENDING,
            remote_allocation=allocation,
            current_project=structure_factories.ProjectFactory(
                customer=self.fixture.customer
            ),
        )


class UpdateMappingFollowsTheReceivingPortalTest(AwardFixture, TestCase):
    def mapping(self, allocation, identifier):
        return openportal.ProjectMapping(f"{allocation.backend_id}:{identifier}")

    def test_a_corrected_identifier_moves_the_allocation_and_the_award(self):
        award = self.award("u6uk.airr")
        allocation = award.remote_allocation

        allocation.update_mapping(self.mapping(allocation, "u6uk.brics"))

        allocation.refresh_from_db()
        award.refresh_from_db()
        self.assertEqual(allocation.remote_project_identifier, "u6uk.brics")
        self.assertEqual(award.identifier, "u6uk.brics")

    def test_an_unchanged_identifier_changes_nothing(self):
        award = self.award("u6uk.brics")
        allocation = award.remote_allocation

        allocation.update_mapping(self.mapping(allocation, "u6uk.brics"))

        award.refresh_from_db()
        self.assertEqual(award.identifier, "u6uk.brics")

    def test_a_clash_with_another_award_changes_nothing(self):
        award = self.award("u6uk.airr")
        self.award("u6uk.brics", with_allocation=False)
        allocation = award.remote_allocation

        with self.assertRaises(ValueError):
            allocation.update_mapping(self.mapping(allocation, "u6uk.brics"))

        allocation.refresh_from_db()
        award.refresh_from_db()
        self.assertEqual(allocation.remote_project_identifier, "u6uk.airr")
        self.assertEqual(award.identifier, "u6uk.airr")


class RepairScriptTest(AwardFixture, TestCase):
    def run_script(self, apply):
        out = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"REPAIR_APPLY": "1" if apply else "0"}),
            redirect_stdout(out),
        ):
            exec(SCRIPT.read_text(), {"__name__": "__main__"})
        return out.getvalue()

    def setUp(self):
        super().setUp()
        self.stuck = self.award("u6uk.airr")
        self.phase2 = self.award("u6vf.airr", destination=DESTINATION + "-phase2")
        self.other_site = self.award("u7aa.airr", destination="airr.cam-dawn.dawn")
        self.deleted = self.award("u6zz.airr", with_allocation=False)
        self.blocked = self.award("u6qq.airr")
        self.award("u6qq.brics", with_allocation=False)
        self.correct = self.award("u6ab.brics")

    def identifiers(self):
        return {
            name: models.RemoteProject.objects.get(pk=award.pk).identifier
            for name, award in (
                ("stuck", self.stuck),
                ("phase2", self.phase2),
                ("other_site", self.other_site),
                ("deleted", self.deleted),
                ("blocked", self.blocked),
                ("correct", self.correct),
            )
        }

    def test_dry_run_changes_nothing(self):
        before = self.identifiers()

        output = self.run_script(apply=False)

        self.assertEqual(self.identifiers(), before)
        self.assertIn("would change", output)

    def test_apply_repairs_only_live_awards_to_brics(self):
        output = self.run_script(apply=True)

        self.assertEqual(
            self.identifiers(),
            {
                "stuck": "u6uk.brics",
                "phase2": "u6vf.brics",
                "other_site": "u7aa.airr",
                "deleted": "u6zz.airr",
                "blocked": "u6qq.airr",
                "correct": "u6ab.brics",
            },
        )
        self.assertIn("[CLASH]", output)
        self.stuck.remote_allocation.refresh_from_db()
        self.assertEqual(
            self.stuck.remote_allocation.remote_project_identifier, "u6uk.brics"
        )

    def test_a_second_run_finds_nothing(self):
        self.run_script(apply=True)

        output = self.run_script(apply=True)

        self.assertNotIn("[change]", output)


class ADeletedAwardGivesUpItsIdentifierTest(AwardFixture, TestCase):
    """A site moved an award onto a project an earlier award was on. Here
    the earlier one is deleted, so it gives the identifier up, keeping it
    as <identifier>_deleted_<its id>; a live one still blocks the move."""

    def mapping(self, allocation, identifier):
        return openportal.ProjectMapping(f"{allocation.backend_id}:{identifier}")

    def deleted(self, identifier):
        award = self.award(identifier, with_allocation=False)
        award.state = models.RemoteProjectState.DELETED
        award.save()
        return award

    def test_the_live_award_takes_the_identifier(self):
        old = self.deleted("u6xe.brics")
        award = self.award("u6acq.brics")
        allocation = award.remote_allocation

        allocation.update_mapping(self.mapping(allocation, "u6xe.brics"))

        award.refresh_from_db()
        old.refresh_from_db()
        allocation.refresh_from_db()
        self.assertEqual(award.identifier, "u6xe.brics")
        self.assertEqual(allocation.remote_project_identifier, "u6xe.brics")
        self.assertEqual(old.identifier, f"u6xe.brics_deleted_{old.pk}")
        self.assertEqual(old.state, models.RemoteProjectState.DELETED)
        entry = models.RemoteProjectAuditEntry.objects.get(remote_project=old)
        self.assertIn(f"award #{award.pk}", entry.note)

    def test_a_project_can_change_hands_again(self):
        first = self.deleted("u6xe.brics")
        first.release_identifier()
        second = self.deleted("u6xe.brics")
        award = self.award("u6acq.brics")

        award.remote_allocation.update_mapping(
            self.mapping(award.remote_allocation, "u6xe.brics")
        )

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertNotEqual(first.identifier, second.identifier)
        self.assertEqual(second.identifier, f"u6xe.brics_deleted_{second.pk}")

    def test_a_live_holder_still_blocks_the_move(self):
        live = self.award("u6xe.brics", with_allocation=False)
        award = self.award("u6acq.brics")

        with self.assertRaises(ValueError):
            award.remote_allocation.update_mapping(
                self.mapping(award.remote_allocation, "u6xe.brics")
            )

        live.refresh_from_db()
        award.refresh_from_db()
        self.assertEqual(live.identifier, "u6xe.brics")
        self.assertEqual(award.identifier, "u6acq.brics")


RELEASE_SCRIPT = (
    Path(__file__).resolve().parents[3] / "scripts/release_deleted_award_identifiers.py"
)


class ReleaseScriptTest(AwardFixture, TestCase):
    def run_script(self, apply):
        out = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"REPAIR_APPLY": "1" if apply else "0"}),
            redirect_stdout(out),
        ):
            exec(RELEASE_SCRIPT.read_text(), {"__name__": "__main__"})
        return out.getvalue()

    def linked(self, identifier, site_project, **kwargs):
        award = self.award(identifier, **kwargs)
        award.link_project = {"id": site_project, "url": "https://site/projects/x/"}
        award.save()
        return award

    def deleted(self, identifier):
        award = self.award(identifier, with_allocation=False)
        award.state = models.RemoteProjectState.DELETED
        award.save()
        return award

    def setUp(self):
        super().setUp()
        self.old = self.deleted("u6xe.brics")
        self.stuck = self.linked("u6acq.brics", "u6xe")
        self.free = self.linked("u6aaa.brics", "u6bbb")
        self.held = self.linked("u6ccc.brics", "u6ddd")
        self.holder = self.award("u6ddd.brics")
        self.correct = self.linked("u6eee.brics", "u6eee")

    def identifiers(self):
        return {
            name: models.RemoteProject.objects.get(pk=award.pk).identifier
            for name, award in (
                ("old", self.old),
                ("stuck", self.stuck),
                ("free", self.free),
                ("held", self.held),
                ("holder", self.holder),
                ("correct", self.correct),
            )
        }

    def test_dry_run_changes_nothing(self):
        before = self.identifiers()

        output = self.run_script(apply=False)

        self.assertEqual(self.identifiers(), before)
        self.assertIn("[RELEASE]", output)
        self.assertIn("[FREE]", output)
        self.assertIn("[CLASH]", output)

    def test_apply_releases_and_moves_only_what_it_may(self):
        self.run_script(apply=True)

        self.assertEqual(
            self.identifiers(),
            {
                "old": f"u6xe.brics_deleted_{self.old.pk}",
                "stuck": "u6xe.brics",
                "free": "u6bbb.brics",
                "held": "u6ccc.brics",
                "holder": "u6ddd.brics",
                "correct": "u6eee.brics",
            },
        )
        self.stuck.remote_allocation.refresh_from_db()
        self.assertEqual(
            self.stuck.remote_allocation.remote_project_identifier, "u6xe.brics"
        )
        self.assertTrue(
            models.RemoteProjectAuditEntry.objects.filter(
                remote_project=self.old, event_type="state_changed"
            ).exists()
        )

    def test_a_second_run_finds_nothing_to_do(self):
        self.run_script(apply=True)

        output = self.run_script(apply=False)

        self.assertNotIn("[RELEASE]", output)
        self.assertNotIn("[FREE]", output)
        self.assertIn("[CLASH]", output)
