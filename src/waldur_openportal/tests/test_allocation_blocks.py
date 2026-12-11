"""Allocation blocks: a budget an organisation (a HEC) has to allocate to its
awards on one OpenPortal-Remote site, between two dates.

An award belongs to the block of its organisation and site whose window
holds its project's start date. A new award must lie within a block, an
award may not take its block over budget, and an award may not be reduced
below what it has used. Organisations without blocks on a site are not
limited there.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import signals
from django.test import TestCase
from freezegun import freeze_time
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from waldur_core.logging.middleware import reset_event_context, set_event_context
from waldur_core.permissions.enums import PermissionEnum
from waldur_core.permissions.fixtures import CustomerRole
from waldur_core.structure.models import Project
from waldur_core.structure.tests import factories as structure_factories
from waldur_mastermind.marketplace import callbacks
from waldur_mastermind.marketplace import models as marketplace_models
from waldur_mastermind.marketplace.enums import OrderStates, OrderTypes
from waldur_mastermind.marketplace.tests import factories as marketplace_factories
from waldur_mastermind.marketplace_openportal_remote import PLUGIN_NAME
from waldur_mastermind.proposal import utils as proposal_utils
from waldur_mastermind.proposal.enums import ProposalStates
from waldur_mastermind.proposal.tests import factories as proposal_factories
from waldur_mastermind.proposal.tests import fixtures as proposal_fixtures
from waldur_openportal import admin, allocation_blocks, models

START = datetime.date(2026, 10, 1)
END = datetime.date(2027, 10, 1)  # exclusive: the last day is 30 Sep 2027


TODAY = "2026-12-07"


class AllocationBlockTestBase(TestCase):
    def setUp(self):
        freezer = freeze_time(TODAY)
        freezer.start()
        self.addCleanup(freezer.stop)
        self.hec = structure_factories.CustomerFactory()
        self.site = self.offering(unit="COREHR")
        self.block = models.AllocationBlock.objects.create(
            customer=self.hec,
            offering=self.site,
            name="Isambard 3, 2026-27",
            amount=Decimal("250000"),
            start_date=START,
            end_date=END,
        )
        patcher = mock.patch.object(allocation_blocks, "award_usage", return_value=0.0)
        self.usage = patcher.start()
        self.addCleanup(patcher.stop)

    def offering(self, unit="COREHR"):
        settings = structure_factories.ServiceSettingsFactory(
            options={"allocation_unit": unit}
        )
        return marketplace_factories.OfferingFactory(type=PLUGIN_NAME, scope=settings)

    def project(self, start=START, end=END, customer=None):
        return structure_factories.ProjectFactory(
            customer=customer or self.hec, start_date=start, end_date=end
        )

    def award(self, allocation, project=None, offering=None, **kwargs):
        return marketplace_factories.ResourceFactory(
            offering=offering or self.site,
            project=project or self.project(),
            options={"allocation": allocation},
            **kwargs,
        )

    def change(self, resource, allocation):
        resource.options = {**(resource.options or {}), "allocation": allocation}
        resource.save()


class BlockRulesTest(AllocationBlockTestBase):
    def test_the_unit_is_the_sites(self):
        self.assertEqual(self.block.units, "COREHR")

    def test_blocks_on_one_site_may_not_overlap(self):
        block = models.AllocationBlock(
            customer=self.hec,
            offering=self.site,
            name="overlapping",
            amount=Decimal("1"),
            start_date=datetime.date(2027, 9, 1),
            end_date=datetime.date(2028, 9, 1),
        )
        with self.assertRaises(DjangoValidationError):
            block.full_clean()

    def test_the_next_block_may_start_when_this_one_ends(self):
        models.AllocationBlock(
            customer=self.hec,
            offering=self.site,
            name="next",
            amount=Decimal("1"),
            start_date=END,
            end_date=datetime.date(2028, 10, 1),
        ).full_clean()

    def test_it_ends_after_it_starts(self):
        block = models.AllocationBlock(
            customer=self.hec,
            offering=self.site,
            name="backwards",
            amount=Decimal("1"),
            start_date=END,
            end_date=START,
        )
        with self.assertRaises(DjangoValidationError):
            block.full_clean()

    def test_only_for_openportal_remote_sites(self):
        block = models.AllocationBlock(
            customer=self.hec,
            offering=marketplace_factories.OfferingFactory(),
            name="not a site",
            amount=Decimal("1"),
            start_date=START,
            end_date=END,
        )
        with self.assertRaises(DjangoValidationError):
            block.full_clean()


class NewAwardTest(AllocationBlockTestBase):
    def test_awards_up_to_the_budget(self):
        self.award(150000)
        self.award(100000)
        self.assertEqual(allocation_blocks.allocated(self.block), 250000)

    def test_not_beyond_it(self):
        self.award(200000)
        with self.assertRaises(ValidationError) as caught:
            self.award(60000)
        message = str(caught.exception)
        self.assertIn("50,000", message)  # what is left
        self.assertIn("COREHR", message)

    def test_an_award_must_lie_within_a_block(self):
        for start, end in (
            (START, datetime.date(2027, 10, 2)),  # ends after it
            (START, None),  # never ends
        ):
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValidationError):
                    self.award(10, project=self.project(start=start, end=end))

    def test_nor_join_the_site_before_it(self):
        with freeze_time("2026-09-15"):
            with self.assertRaises(ValidationError):
                self.award(10, project=self.project(start=datetime.date(2026, 9, 1)))

    def test_a_project_that_started_before_may_take_the_site_within_it(self):
        award = self.award(10, project=self.project(start=datetime.date(2026, 4, 1)))
        self.assertIn(award, allocation_blocks.members(self.block))

    def test_the_same_end_date_as_the_block_is_within_it(self):
        self.award(10, project=self.project(end=END))

    def test_another_organisation_is_not_limited_nor_counted(self):
        self.award(
            10**9,
            project=self.project(customer=structure_factories.CustomerFactory()),
        )
        self.award(250000)
        self.assertEqual(allocation_blocks.allocated(self.block), 250000)

    def test_a_removed_award_counts_what_it_used(self):
        removed = self.award(200000)
        removed.state = marketplace_models.Resource.States.TERMINATED
        removed.save()
        self.usage.side_effect = lambda r: (
            50000.0 if r.state == marketplace_models.Resource.States.TERMINATED else 0.0
        )
        self.assertIn(removed, allocation_blocks.members(self.block))
        with self.assertRaises(ValidationError):
            self.award(250000)
        self.award(200000)
        self.assertEqual(allocation_blocks.allocated(self.block), 250000)


class ChangingAnAwardTest(AllocationBlockTestBase):
    def test_an_increase_within_the_budget(self):
        award = self.award(100000)
        self.change(award, 250000)

    def test_not_beyond_it(self):
        award = self.award(100000)
        self.award(100000)
        with self.assertRaises(ValidationError):
            self.change(award, 160000)
        award.refresh_from_db()
        self.assertEqual(award.options["allocation"], 100000)

    def test_unspent_allocation_moves_between_awards(self):
        first = self.award(150000)
        second = self.award(100000)
        self.usage.return_value = 40000.0
        self.change(first, 50000)
        self.change(second, 200000)
        self.assertEqual(allocation_blocks.allocated(self.block), 250000)

    def test_not_below_what_it_has_used(self):
        award = self.award(100000)
        self.usage.return_value = 60000.0
        with self.assertRaises(ValidationError) as caught:
            self.change(award, 50000)
        self.assertIn("60,000", str(caught.exception))

    def test_other_saves_are_never_refused(self):
        """An award over budget (brought in from before blocks) can still be
        saved, as long as its allocation is not raised."""
        award = self.award(100000)
        marketplace_models.Resource.objects.filter(pk=award.pk).update(
            options={"allocation": 900000}
        )
        award.refresh_from_db()
        award.name = "renamed"
        award.save()
        self.change(award, 800000)


class ThroughTheApiTest(AllocationBlockTestBase):
    """Raising an award's allocation through the resource options is refused
    with a 400 that says why, not a server error."""

    def setUp(self):
        super().setUp()
        self.site.resource_options = {
            "options": {
                "allocation": {
                    "type": "integer",
                    "label": "allocation",
                    "required": False,
                }
            }
        }
        self.site.save()
        self.first = self.award(100000, state=marketplace_models.Resource.States.OK)
        self.award(100000)
        self.client = APIClient()
        self.client.force_authenticate(structure_factories.UserFactory(is_staff=True))
        self.url = marketplace_factories.ResourceFactory.get_url(
            self.first, "update_options"
        )

    def test_within_the_budget(self):
        response = self.client.post(
            self.url, {"options": {"allocation": 150000}}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.first.refresh_from_db()
        self.assertEqual(self.first.options["allocation"], 150000)

    def test_over_it(self):
        response = self.client.post(
            self.url, {"options": {"allocation": 160000}}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("only 150,000 COREHR is left", str(response.data))
        self.first.refresh_from_db()
        self.assertEqual(self.first.options["allocation"], 100000)


class BlockApiTest(AllocationBlockTestBase):
    url = "/api/openportal-allocation-blocks/"

    def setUp(self):
        super().setUp()
        self.staff = structure_factories.UserFactory(is_staff=True)
        self.owner = structure_factories.UserFactory()
        self.hec.add_user(self.owner, CustomerRole.OWNER)
        self.client = APIClient()

    def detail(self, block=None, action=""):
        block = block or self.block
        return f"{self.url}{block.uuid.hex}/" + (f"{action}/" if action else "")

    def payload(self, **overrides):
        return {
            "name": "Isambard 3, 2027-28",
            "customer": self.hec.uuid.hex,
            "offering": self.site.uuid.hex,
            "amount": "300000",
            "start_date": "2027-10-01",
            "end_date": "2028-10-01",
            **overrides,
        }

    def test_staff_create_a_block(self):
        self.client.force_authenticate(self.staff)
        response = self.client.post(self.url, self.payload(), format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["units"], "COREHR")
        self.assertEqual(response.data["created_by"], self.staff.uuid)

    def test_an_overlapping_block_is_refused(self):
        self.client.force_authenticate(self.staff)
        response = self.client.post(
            self.url, self.payload(start_date="2027-09-01"), format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_the_hec_sees_its_own_blocks_but_cannot_set_them(self):
        other = models.AllocationBlock.objects.create(
            customer=structure_factories.CustomerFactory(),
            offering=self.site,
            name="someone else's",
            amount=Decimal("1"),
            start_date=START,
            end_date=END,
        )
        self.client.force_authenticate(self.owner)
        listed = [b["uuid"] for b in self.client.get(self.url).data]
        self.assertEqual(listed, [self.block.uuid.hex])
        self.assertEqual(self.client.get(self.detail(other)).status_code, 404)
        self.assertEqual(
            self.client.post(self.url, self.payload(), format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.patch(
                self.detail(), {"amount": "999999"}, format="json"
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_the_summary(self):
        self.award(150000, project=self.project())
        self.award(50000, project=self.project())
        self.usage.return_value = 30000.0
        self.client.force_authenticate(self.owner)
        with mock.patch.object(
            allocation_blocks.timezone,
            "now",
            return_value=datetime.datetime(2027, 4, 1, tzinfo=datetime.UTC),
        ):
            data = self.client.get(self.detail(action="summary")).data
        self.assertEqual(data["status"], "active")
        self.assertEqual(data["units"], "COREHR")
        self.assertEqual(data["allocated"], 200000)
        self.assertEqual(data["unallocated"], 50000)
        self.assertEqual(data["spent"], 60000)
        self.assertEqual(data["unspent"], 140000)
        self.assertEqual(data["days_total"], 365)
        self.assertEqual(data["days_left"], 365 - 182)
        self.assertAlmostEqual(data["expected_spent"], 250000 * 182 / 365)
        self.assertAlmostEqual(data["projected_spent"], 60000 / 182 * 365)
        self.assertEqual(data["award_count"], 2)
        self.assertEqual(
            sorted(a["allocation"] for a in data["awards"]), [50000, 150000]
        )

    def test_a_block_cannot_shrink_below_its_awards(self):
        self.award(200000)
        self.client.force_authenticate(self.staff)
        response = self.client.patch(self.detail(), {"amount": "150000"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        response = self.client.patch(
            self.detail(), {"end_date": "2027-06-01"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        response = self.client.patch(self.detail(), {"amount": "200000"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_a_block_with_awards_is_not_removed(self):
        self.award(10)
        self.client.force_authenticate(self.staff)
        self.assertEqual(
            self.client.delete(self.detail()).status_code,
            status.HTTP_400_BAD_REQUEST,
        )


class AdminFormTest(AllocationBlockTestBase):
    def form(self, **changes):
        data = {
            "name": self.block.name,
            "customer": self.hec.pk,
            "offering": self.site.pk,
            "amount": self.block.amount,
            "start_date": self.block.start_date,
            "end_date": self.block.end_date,
            **changes,
        }
        return admin.AllocationBlockForm(data=data, instance=self.block)

    def test_it_cannot_shrink_a_block_below_its_awards(self):
        self.award(200000)
        form = self.form(amount=Decimal("150000"))
        self.assertFalse(form.is_valid())
        self.assertIn("200,000", str(form.errors))
        self.assertTrue(self.form(amount=Decimal("200000")).is_valid())


class NoAwardLeftBehindTest(AllocationBlockTestBase):
    """A new block, or new dates for one, may not leave a live award of the
    organisation on the site in none of its blocks, nor (for a new block)
    running past its end. Awards that have ended, are terminated or are not
    on the site do not count."""

    def setUp(self):
        super().setUp()
        self.other = structure_factories.CustomerFactory()

    def new_block(self, start, end, customer=None, offering=None):
        return models.AllocationBlock(
            customer=customer or self.other,
            offering=offering or self.site,
            name="block",
            amount=Decimal("1000000"),
            start_date=start,
            end_date=end,
        )

    def old_award(self, start, end, held=None, **kwargs):
        """An award that took the site on ``held`` (its start by default)."""
        with freeze_time(held or start):
            return self.award(
                100, project=self.project(start, end, customer=self.other), **kwargs
            )

    def test_a_first_block_must_cover_live_awards_that_started_before_it(self):
        award = self.old_award(datetime.date(2026, 4, 1), END)
        with self.assertRaises(DjangoValidationError) as e:
            self.new_block(START, END).full_clean()
        self.assertIn("start_date", e.exception.message_dict)
        self.assertIn(award.uuid.hex, str(e.exception))
        self.new_block(datetime.date(2026, 4, 1), END).full_clean()

    def test_awards_that_have_ended_are_ignored(self):
        self.old_award(datetime.date(2025, 4, 1), datetime.date(2026, 4, 1))
        self.new_block(START, END).full_clean()

    def test_terminated_awards_are_ignored(self):
        self.old_award(
            datetime.date(2026, 4, 1),
            END,
            state=marketplace_models.Resource.States.TERMINATED,
        )
        self.new_block(START, END).full_clean()

    def test_awards_without_the_site_are_ignored(self):
        self.old_award(datetime.date(2026, 4, 1), END, offering=self.offering())
        self.new_block(START, END).full_clean()

    def test_an_award_without_a_start_date_joined_when_it_took_the_site(self):
        self.old_award(None, END, held=datetime.date(2026, 4, 1))
        with self.assertRaises(DjangoValidationError) as e:
            self.new_block(START, END).full_clean()
        self.assertIn("joined the site 2026-04-01", str(e.exception))

    def test_a_project_that_took_the_site_within_the_block_fits(self):
        self.old_award(datetime.date(2026, 4, 1), END, held=datetime.date(2026, 11, 1))
        self.new_block(START, END).full_clean()

    def test_the_next_block_may_follow_one_with_awards(self):
        self.award(100)  # self.hec's award in this year's block
        self.new_block(END, datetime.date(2028, 10, 1), customer=self.hec).full_clean()

    def test_moving_a_blocks_start_may_not_leave_its_awards_behind(self):
        self.award(100, project=self.project(datetime.date(2026, 11, 1), END))
        self.block.start_date = datetime.date(2026, 12, 10)
        with self.assertRaises(DjangoValidationError) as e:
            self.block.full_clean()
        self.assertIn("start_date", e.exception.message_dict)

    def test_awards_left_behind_before_do_not_stop_other_blocks(self):
        self.old_award(datetime.date(2025, 1, 1), END)  # before any block
        first = self.new_block(datetime.date(2025, 6, 1), datetime.date(2026, 6, 1))
        first.save()  # as if brought in before this rule
        self.new_block(
            datetime.date(2026, 6, 1), datetime.date(2027, 6, 1)
        ).full_clean()

    def test_a_new_block_may_not_hold_a_live_award_that_runs_past_it(self):
        award = self.old_award(datetime.date(2026, 11, 1), datetime.date(2028, 1, 1))
        with self.assertRaises(DjangoValidationError) as e:
            self.new_block(START, END).full_clean()
        self.assertIn("end_date", e.exception.message_dict)
        self.assertIn(award.uuid.hex, str(e.exception))
        self.new_block(START, datetime.date(2028, 1, 1)).full_clean()

    def test_unchanged_dates_are_not_rechecked(self):
        self.old_award(datetime.date(2025, 1, 1), END)
        first = self.new_block(START, END)
        first.save()
        first.name = "renamed"
        first.full_clean()

    def test_the_api_refuses_it(self):
        self.old_award(datetime.date(2026, 4, 1), END)
        client = APIClient()
        client.force_authenticate(structure_factories.UserFactory(is_staff=True))
        response = client.post(
            "/api/openportal-allocation-blocks/",
            {
                "name": "Isambard 3, 2026-27",
                "customer": self.other.uuid.hex,
                "offering": self.site.uuid.hex,
                "amount": "250000",
                "start_date": START.isoformat(),
                "end_date": END.isoformat(),
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("start_date", response.data)

    def test_a_block_with_an_award_running_late_can_still_be_renamed(self):
        resource = self.award(100)
        Project.objects.filter(pk=resource.project.pk).update(
            end_date=datetime.date(2028, 1, 1)
        )  # as if from before blocks
        form = admin.AllocationBlockForm(
            data={
                "name": "renamed",
                "customer": self.hec.pk,
                "offering": self.site.pk,
                "amount": self.block.amount,
                "start_date": self.block.start_date,
                "end_date": self.block.end_date,
            },
            instance=self.block,
        )
        self.assertTrue(form.is_valid(), form.errors)


class StickyMembershipTest(AllocationBlockTestBase):
    """An award joins its site's block on the later of its project's start and
    the first time it held the site, and stays there: removing the site and
    adding it again does not move it to another block."""

    def setUp(self):
        super().setUp()
        self.next_block = models.AllocationBlock.objects.create(
            customer=self.hec,
            offering=self.site,
            name="Isambard 3, 2027-28",
            amount=Decimal("250000"),
            start_date=END,
            end_date=datetime.date(2028, 10, 1),
        )

    def test_re_adding_the_site_keeps_the_award_in_its_first_block(self):
        project = self.project()
        first = self.award(100, project=project)
        first.state = marketplace_models.Resource.States.TERMINATED
        first.save()
        # The site removed, the project's dates are free again.
        project.end_date = datetime.date(2028, 6, 1)
        project.save()
        with freeze_time("2027-11-01"):
            with self.assertRaises(ValidationError):
                self.award(100, project=project)
        self.assertIn(first, allocation_blocks.members(self.block))
        self.assertFalse(allocation_blocks.members(self.next_block).exists())


class ProjectDatesTest(AllocationBlockTestBase):
    """While a project holds a site, its dates must keep its award in its
    block."""

    def test_the_end_may_not_move_past_the_block(self):
        project = self.award(100).project
        project.end_date = datetime.date(2027, 11, 1)
        with self.assertRaises(ValidationError) as e:
            project.save()
        self.assertIn("end_date", e.exception.detail)
        project.end_date = None
        with self.assertRaises(ValidationError):
            project.save()

    def test_the_end_may_move_within_it(self):
        project = self.award(100).project
        project.end_date = datetime.date(2027, 6, 1)
        project.save()

    def test_once_the_site_is_removed_the_dates_are_free(self):
        award = self.award(100)
        award.state = marketplace_models.Resource.States.TERMINATED
        award.save()
        award.project.end_date = datetime.date(2028, 6, 1)
        award.project.save()

    def test_the_start_may_not_move_an_award_to_another_block(self):
        models.AllocationBlock.objects.create(
            customer=self.hec,
            offering=self.site,
            name="next",
            amount=Decimal("250000"),
            start_date=END,
            end_date=datetime.date(2028, 10, 1),
        )
        award = self.award(100)
        award.state = marketplace_models.Resource.States.TERMINATED
        award.save()  # even a removed award stays in its block
        project = award.project
        project.start_date = datetime.date(2027, 11, 1)
        project.end_date = datetime.date(2028, 6, 1)
        with self.assertRaises(ValidationError) as e:
            project.save()
        self.assertIn("start_date", e.exception.detail)

    def test_other_changes_are_not_checked(self):
        project = self.award(100).project
        Project.objects.filter(pk=project.pk).update(
            end_date=datetime.date(2028, 1, 1)
        )  # as if from before blocks
        project.refresh_from_db()
        project.name = "renamed"
        project.save()

    def legacy_award(self, allocation):
        """An award from before its organisation's blocks, lying in none."""
        other = structure_factories.CustomerFactory()
        with freeze_time("2026-04-01"):
            award = self.award(
                allocation,
                project=self.project(datetime.date(2026, 4, 1), END, customer=other),
            )
        block = models.AllocationBlock.objects.create(
            customer=other,
            offering=self.site,
            name="block",
            amount=Decimal("1000"),
            start_date=START,
            end_date=END,
        )
        return award, block

    def test_moving_the_start_brings_a_legacy_award_into_a_block(self):
        award, block = self.legacy_award(500)
        award.project.start_date = START
        award.project.save()
        self.assertIn(award, allocation_blocks.members(block))

    def test_but_only_within_its_budget(self):
        award, _block = self.legacy_award(5000)
        award.project.start_date = START
        with self.assertRaises(ValidationError) as e:
            award.project.save()
        self.assertIn("only 1,000 COREHR left", str(e.exception))


class ProjectDatesApiTest(AllocationBlockTestBase):
    url = "/api/openportal-allocation-blocks/project_dates/"

    def setUp(self):
        super().setUp()
        self.client = APIClient()

    def get(self, project, user=None):
        self.client.force_authenticate(
            user or structure_factories.UserFactory(is_staff=True)
        )
        return self.client.get(self.url, {"project_uuid": project.uuid.hex})

    def test_a_project_in_a_block(self):
        project = self.project(start=datetime.date(2026, 4, 1))
        award = self.award(100, project=project)  # joins the site today
        response = self.get(project)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        data = response.json()
        self.assertTrue(data["in_allocation_block"])
        self.assertIsNone(data["earliest_start_date"])  # it took the site later
        self.assertEqual(data["latest_start_date"], "2027-09-30")
        self.assertEqual(data["latest_end_date"], END.isoformat())
        self.assertTrue(data["end_date_required"])
        self.assertEqual(data["blocks"][0]["uuid"], self.block.uuid.hex)
        self.assertEqual(data["blocks"][0]["resource_uuid"], award.uuid.hex)
        self.assertEqual(data["blocks"][0]["joined"], TODAY)
        self.assertTrue(data["blocks"][0]["live"])

    def test_the_start_is_bounded_when_it_decides_the_block(self):
        with freeze_time("2026-09-01"):
            project = self.project(start=START)
            award = self.award(100, project=project)
        self.assertIn(award, allocation_blocks.members(self.block))
        self.assertEqual(self.get(project).json()["earliest_start_date"], "2026-10-01")

    def test_a_removed_award_frees_the_end(self):
        award = self.award(100)
        award.state = marketplace_models.Resource.States.TERMINATED
        award.save()
        data = self.get(award.project).json()
        self.assertTrue(data["in_allocation_block"])
        self.assertIsNone(data["latest_end_date"])
        self.assertFalse(data["end_date_required"])
        self.assertFalse(data["blocks"][0]["live"])

    def test_a_project_in_no_block(self):
        data = self.get(self.project()).json()
        self.assertFalse(data["in_allocation_block"])
        self.assertEqual(data["blocks"], [])

    def test_only_for_those_who_can_see_the_project(self):
        response = self.get(self.project(), user=structure_factories.UserFactory())
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class BlockControlTest(AllocationBlockTestBase):
    """An organisation with any allocation block may allocate only where its
    blocks cover: on any other site, or outside its blocks' windows, it has
    nothing to allocate, unless staff decide it."""

    def setUp(self):
        super().setUp()
        self.closed = self.offering(unit="AU")  # no block for the HEC here
        self.staff = structure_factories.UserFactory(is_staff=True)

    def acting_as(self, user):
        set_event_context({"user_uuid": user.uuid.hex})
        self.addCleanup(reset_event_context)

    def test_refused_on_a_site_without_a_block(self):
        with self.assertRaises(ValidationError) as e:
            self.award(100, offering=self.closed)
        message = str(e.exception)
        self.assertIn(f"no allocation block for {self.hec.name}", message)
        self.assertIn(self.closed.name, message)
        self.assertIn(TODAY, message)

    def test_allowed_within_a_block(self):
        self.award(100)

    def test_refused_before_a_block_starts(self):
        with freeze_time("2026-09-15"):
            with self.assertRaises(ValidationError) as e:
                self.award(100, project=self.project(start=datetime.date(2026, 9, 1)))
        self.assertIn("covering 2026-09-15", str(e.exception))

    def test_refused_on_or_after_it_ends(self):
        project = self.project(start=END, end=datetime.date(2028, 1, 1))
        with self.assertRaises(ValidationError) as e:
            self.award(100, project=project)
        self.assertIn(f"covering {END}", str(e.exception))

    def test_lowering_or_zero_is_allowed(self):
        self.acting_as(self.staff)
        award = self.award(100, offering=self.closed)
        reset_event_context()
        self.change(award, 50)
        self.change(award, 0)
        self.award(0, offering=self.closed)

    def test_raising_is_refused(self):
        self.acting_as(self.staff)
        award = self.award(100, offering=self.closed)
        reset_event_context()
        with self.assertRaises(ValidationError):
            self.change(award, 150)

    def test_staff_are_allowed(self):
        self.acting_as(self.staff)
        award = self.award(100, offering=self.closed)
        self.change(award, 150)

    def test_support_and_the_system_robot_are_not(self):
        for user in (
            structure_factories.UserFactory(is_support=True),
            structure_factories.UserFactory(is_staff=True, username="system_robot"),
        ):
            with self.subTest(user=user.username):
                self.acting_as(user)
                with self.assertRaises(ValidationError):
                    self.award(100, offering=self.closed)

    def test_an_organisation_without_blocks_is_not_controlled(self):
        other = structure_factories.CustomerFactory()
        self.award(100, offering=self.closed, project=self.project(customer=other))

    def test_staff_are_still_bound_by_the_budget(self):
        self.acting_as(self.staff)
        with self.assertRaises(ValidationError):
            self.award(300000)


class BlockControlOrdersTest(AllocationBlockTestBase):
    """An update order changing an allocation is decided by its author:
    checked when it is placed, and not re-judged by whoever completes it."""

    def setUp(self):
        super().setUp()
        self.closed = self.offering(unit="AU")
        self.staff = structure_factories.UserFactory(is_staff=True)
        set_event_context({"user_uuid": self.staff.uuid.hex})
        self.resource = self.award(100, offering=self.closed)
        reset_event_context()

    def order(self, author, allocation):
        return marketplace_models.Order.objects.create(
            resource=self.resource,
            project=self.resource.project,
            offering=self.closed,
            type=OrderTypes.UPDATE,
            created_by=author,
            state=OrderStates.EXECUTING,
            attributes={
                "old_options": self.resource.options,
                "new_options": {"allocation": allocation},
            },
        )

    def test_a_non_staff_order_is_refused_when_placed(self):
        with self.assertRaises(ValidationError):
            self.order(structure_factories.UserFactory(), 200)

    def test_a_staff_order_completes_whoever_completes_it(self):
        self.order(self.staff, 200)
        callbacks.resource_update_succeeded(self.resource)  # no acting user
        self.resource.refresh_from_db()
        self.assertEqual(self.resource.options["allocation"], 200)

    def test_lowering_by_order_is_allowed(self):
        self.order(structure_factories.UserFactory(), 50)


class BlockControlCallTest(TestCase):
    """An award made from a call is judged by whoever completed the call's
    decision; the system, acting for a call, is not staff."""

    def setUp(self):
        freezer = freeze_time(TODAY)
        freezer.start()
        self.addCleanup(freezer.stop)
        self.fixture = proposal_fixtures.ProposalFixture()
        self.proposal = self.fixture.proposal
        self.proposal.state = ProposalStates.IN_REVIEW
        self.proposal.project = None
        self.proposal.save()
        settings = structure_factories.ServiceSettingsFactory(
            options={"allocation_unit": "COREHR"}
        )
        self.site = marketplace_factories.OfferingFactory(
            type=PLUGIN_NAME,
            scope=settings,
            resource_options={"options": {"allocation": {"type": "integer"}}},
        )
        proposal_factories.RequestedResourceFactory(
            proposal=self.proposal,
            requested_offering=proposal_factories.RequestedOfferingFactory(
                call=self.fixture.call, offering=self.site
            ),
            resource=None,
            attributes={"allocation": 100},
        )
        # The organisation the call's projects belong to is under block
        # control, with no block on this site.
        models.AllocationBlock.objects.create(
            customer=self.fixture.call.manager.customer,
            offering=AllocationBlockTestBase.offering(self),
            name="elsewhere",
            amount=Decimal("1000"),
            start_date=START,
            end_date=END,
        )
        patcher = mock.patch.object(allocation_blocks, "award_usage", return_value=0.0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_refused_with_no_block(self):
        with self.assertRaises(ValidationError) as e:
            proposal_utils.allocate_proposal(
                self.proposal, approved_by=self.fixture.call_manager
            )
        self.assertIn("nothing is available to allocate", str(e.exception))

    def test_refused_for_the_system(self):
        with self.assertRaises(ValidationError) as e:
            proposal_utils.allocate_proposal(self.proposal)
        self.assertIn("nothing is available to allocate", str(e.exception))

    def test_allowed_when_staff_decide(self):
        proposal_utils.allocate_proposal(self.proposal, approved_by=self.fixture.staff)


class CoversFilterTest(AllocationBlockTestBase):
    def test_blocks_whose_window_holds_a_date(self):
        later = models.AllocationBlock.objects.create(
            customer=self.hec,
            offering=self.site,
            name="next",
            amount=Decimal("1"),
            start_date=END,
            end_date=datetime.date(2028, 10, 1),
        )
        client = APIClient()
        client.force_authenticate(structure_factories.UserFactory(is_staff=True))
        url = "/api/openportal-allocation-blocks/"
        for day, expected in (
            (START, [self.block]),
            (datetime.date(2027, 9, 30), [self.block]),
            (END, [later]),
            (datetime.date(2026, 9, 30), []),
        ):
            with self.subTest(day=day):
                response = client.get(url, {"covers": day.isoformat()})
                self.assertEqual(
                    [b["uuid"] for b in response.data],
                    [b.uuid.hex for b in expected],
                )


class BlockControlApiTest(AllocationBlockTestBase):
    """Through the API, the request's user decides."""

    def setUp(self):
        super().setUp()
        self.closed = self.offering(unit="AU")
        self.closed.resource_options = {
            "options": {"allocation": {"type": "integer", "required": False}}
        }
        self.closed.save()
        self.resource = self.award(
            0, offering=self.closed, state=marketplace_models.Resource.States.OK
        )
        self.url = marketplace_factories.ResourceFactory.get_url(
            self.resource, "update_options"
        )
        self.client = APIClient()

    def post(self, user, allocation):
        self.client.force_authenticate(user)
        return self.client.post(
            self.url, {"options": {"allocation": allocation}}, format="json"
        )

    def test_staff_may_allocate(self):
        response = self.post(structure_factories.UserFactory(is_staff=True), 100)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_the_organisation_may_not(self):
        owner = structure_factories.UserFactory()
        self.hec.add_user(owner, CustomerRole.OWNER)
        CustomerRole.OWNER.add_permission(PermissionEnum.LIST_RESOURCES)
        CustomerRole.OWNER.add_permission(PermissionEnum.UPDATE_RESOURCE_OPTIONS)
        response = self.post(owner, 100)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("nothing is available to allocate", str(response.data))


class MoveAllocationTest(AllocationBlockTestBase):
    """Moving allocation between two live awards in a block: one lowered and
    the other raised by the same, so the block's total is unchanged."""

    def setUp(self):
        super().setUp()
        self.first = self.award(100000)
        self.second = self.award(100000)
        self.url = (
            f"/api/openportal-allocation-blocks/{self.block.uuid.hex}/move_allocation/"
        )
        self.client = APIClient()
        self.staff = structure_factories.UserFactory(is_staff=True)
        self.saved = []

        def record(sender, instance, **kwargs):
            if "options" in instance.tracker.changed():
                self.saved.append(instance.pk)

        signals.post_save.connect(record, sender=marketplace_models.Resource)
        self.addCleanup(
            signals.post_save.disconnect, record, sender=marketplace_models.Resource
        )

    def move(self, amount, source=None, target=None, user=None):
        self.client.force_authenticate(user or self.staff)
        return self.client.post(
            self.url,
            {
                "from_resource_uuid": (source or self.first).uuid.hex,
                "to_resource_uuid": (target or self.second).uuid.hex,
                "amount": amount,
            },
            format="json",
        )

    def allocations(self):
        for award in (self.first, self.second):
            award.refresh_from_db()
        return self.first.options["allocation"], self.second.options["allocation"]

    def test_a_move(self):
        self.usage.side_effect = lambda r: 30000.0 if r.pk == self.first.pk else 0.0
        response = self.move(50000)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(self.allocations(), (50000, 150000))
        self.assertEqual(response.data["from_allocation"], 50000)
        self.assertEqual(response.data["to_allocation"], 150000)
        self.assertEqual(response.data["units"], "COREHR")
        self.assertEqual(allocation_blocks.allocated(self.block), 200000)
        # Saved as an option change is, which is what pushes to the site.
        self.assertEqual(self.saved, [self.first.pk, self.second.pk])

    def test_not_more_than_the_unspent_allocation(self):
        self.usage.side_effect = lambda r: 60000.0 if r.pk == self.first.pk else 0.0
        response = self.move(50000)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("amount", response.data)
        self.assertIn("only 40,000 COREHR is unspent", str(response.data))
        self.assertEqual(self.allocations(), (100000, 100000))
        self.assertEqual(self.saved, [])

    def test_an_award_outside_the_block(self):
        elsewhere = self.award(
            100, project=self.project(customer=structure_factories.CustomerFactory())
        )
        response = self.move(10, target=elsewhere)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("to_resource_uuid", response.data)
        self.assertEqual(self.allocations(), (100000, 100000))

    def test_a_terminated_award(self):
        self.first.state = marketplace_models.Resource.States.TERMINATED
        self.first.save()
        response = self.move(10)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("from_resource_uuid", response.data)

    def test_a_non_positive_amount(self):
        for amount in (0, -5):
            with self.subTest(amount=amount):
                response = self.move(amount)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("amount", response.data)
        self.assertEqual(self.allocations(), (100000, 100000))

    def test_not_to_itself(self):
        response = self.move(10, target=self.first)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("to_resource_uuid", response.data)

    def test_no_permission(self):
        """Someone outside the organisation does not find its block."""
        response = self.move(10, user=structure_factories.UserFactory())
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.allocations(), (100000, 100000))

    def test_another_organisations_block_is_not_found(self):
        owner = structure_factories.UserFactory()
        other = structure_factories.CustomerFactory()
        other.add_user(owner, CustomerRole.OWNER)
        CustomerRole.OWNER.add_permission(PermissionEnum.UPDATE_RESOURCE_OPTIONS)
        response = self.move(10, user=owner)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertNotIn(self.block.name, str(response.data))

    def test_not_beyond_the_sites_limit_on_one_award(self):
        self.site.resource_options = {
            "options": {"allocation": {"type": "integer", "max": 120000}}
        }
        self.site.save()
        response = self.move(30000)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("amount", response.data)
        self.assertIn("120,000", str(response.data))
        self.assertEqual(self.allocations(), (100000, 100000))
        response = self.move(20000)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_those_who_may_update_both_awards_options(self):
        owner = structure_factories.UserFactory()
        self.hec.add_user(owner, CustomerRole.OWNER)
        CustomerRole.OWNER.add_permission(PermissionEnum.UPDATE_RESOURCE_OPTIONS)
        response = self.move(10, user=owner)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        # But not if they may update only one of them.
        other = structure_factories.CustomerFactory()
        foreign = self.award(100, project=self.project(customer=other))
        response = self.move(10, target=foreign, user=owner)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("to_resource_uuid", response.data)
        # An award that does not exist gets the same answer.
        missing = self.client.post(
            self.url,
            {
                "from_resource_uuid": self.first.uuid.hex,
                "to_resource_uuid": "0" * 32,
                "amount": 10,
            },
            format="json",
        )
        self.assertEqual(missing.data, response.data)

    def test_a_move_in_a_block_over_budget(self):
        """Possible only for awards brought in from before blocks: a move
        leaves the total unchanged, so it is still allowed."""
        marketplace_models.Resource.objects.filter(pk=self.first.pk).update(
            options={"allocation": 400000}
        )
        response = self.move(50000)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(self.allocations(), (350000, 150000))

    def test_not_while_an_order_is_in_progress(self):
        marketplace_factories.OrderFactory(
            resource=self.second,
            project=self.second.project,
            offering=self.site,
            type=OrderTypes.UPDATE,
            state=OrderStates.EXECUTING,
        )
        response = self.move(10)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("to_resource_uuid", response.data)

    def test_whole_units_where_the_site_allocates_them(self):
        self.site.resource_options = {"options": {"allocation": {"type": "integer"}}}
        self.site.save()
        response = self.move("10.5")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("amount", response.data)
