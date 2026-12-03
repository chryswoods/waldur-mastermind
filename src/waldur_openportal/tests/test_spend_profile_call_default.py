"""A call's default spend profile: percentages of the awarded amount over a
number of equal periods, worked out into an ordinary, absolute profile when
an award is created for a proposal on the call."""

import datetime
from unittest import mock

import openportal
from django.test import SimpleTestCase, TestCase

from waldur_core.structure.tests import factories as structure_factories
from waldur_mastermind.proposal.tests import factories as proposal_factories
from waldur_openportal import models, remote_project_service, spend_profiles

DESTINATION = "airr.brics.isambard-ai"


def allocation(text):
    return openportal.Allocation.from_string(text)


class ProfileFromPercentagesTest(SimpleTestCase):
    """The same arithmetic as HomePort's periodsFromPercentages: equal-length
    periods from the award's start to its end, each with its share of the
    whole award."""

    def profile(self, minimums=(), maximums=(), count=4, total="10000 GPUHR"):
        return spend_profiles.profile_from_percentages(
            count,
            list(minimums),
            list(maximums),
            datetime.date(2027, 1, 1),
            datetime.date(2027, 12, 31),
            allocation(total),
        )

    def test_homeports_rising_example(self):
        self.assertEqual(
            self.profile([10, 20, 30, 40], [10, 20, 30, 40]),
            [
                {
                    "from": "2027-01-01",
                    "minimum": "1000 GPUHR",
                    "maximum": "1000 GPUHR",
                },
                {
                    "from": "2027-04-02",
                    "minimum": "2000 GPUHR",
                    "maximum": "2000 GPUHR",
                },
                {
                    "from": "2027-07-02",
                    "minimum": "3000 GPUHR",
                    "maximum": "3000 GPUHR",
                },
                {
                    "from": "2027-10-01",
                    "minimum": "4000 GPUHR",
                    "maximum": "4000 GPUHR",
                },
            ],
        )

    def test_only_maximums(self):
        profile = self.profile(maximums=[25, 25, 25, 25])
        self.assertEqual(profile[0], {"from": "2027-01-01", "maximum": "2500 GPUHR"})
        self.assertTrue(all("minimum" not in entry for entry in profile))

    def test_the_periods_cover_the_days_the_award_can_be_used(self):
        """End dates are exclusive, so no period starts on the end date, even
        with as many periods as days."""
        profile = spend_profiles.profile_from_percentages(
            3,
            [],
            [30, 30, 40],
            datetime.date(2027, 1, 1),
            datetime.date(2027, 1, 4),
            allocation("100 NHR"),
        )
        self.assertEqual(
            [entry["from"] for entry in profile],
            ["2027-01-01", "2027-01-02", "2027-01-03"],
        )

    def test_amounts_are_rounded_to_hundredths(self):
        profile = self.profile([33.33, 33.33, 33.34], count=3, total="1000 NHR")
        self.assertEqual(
            [entry["minimum"] for entry in profile],
            ["333.3 NHR", "333.3 NHR", "333.4 NHR"],
        )

    def test_fewer_days_than_periods_is_refused(self):
        with self.assertRaises(spend_profiles.SpendProfileError):
            spend_profiles.profile_from_percentages(
                4,
                [25, 25, 25, 25],
                [],
                datetime.date(2027, 1, 1),
                datetime.date(2027, 1, 3),
                allocation("100 NHR"),
            )


class ValidatePatternTest(SimpleTestCase):
    """HomePort's patternError rules, without the award's dates."""

    def refused(self, count, minimums=(), maximums=()):
        with self.assertRaises(spend_profiles.SpendProfileError) as caught:
            spend_profiles.validate_pattern(count, list(minimums), list(maximums))
        return str(caught.exception)

    def test_a_good_pattern(self):
        spend_profiles.validate_pattern(4, [10, 10, 20, 20], [20, 20, 30, 30])
        spend_profiles.validate_pattern(2, [], [50, 50])

    def test_bad_patterns(self):
        self.assertIn("between 1 and 24", self.refused(0, [], [100]))
        self.assertIn("between 1 and 24", self.refused(25, [], [4] * 25))
        self.assertIn("minimum or maximum", self.refused(2))
        self.assertIn("each of the 2 periods", self.refused(2, [50]))
        self.assertIn("between 0 and 100", self.refused(2, [-1, 50]))
        self.assertIn("more than 100", self.refused(2, [60, 50]))
        self.assertIn("more than its maximum", self.refused(2, [30, 30], [20, 40]))


class AppliedWhenAnAwardIsCreatedTest(TestCase):
    def setUp(self):
        self.today = spend_profiles.today()
        self.proposal = proposal_factories.ProposalFactory()
        self.project = self.proposal.project
        self.settings = structure_factories.ServiceSettingsFactory(
            customer=self.project.customer
        )
        self.number = 0
        self.start = self.today
        self.end = self.today + datetime.timedelta(days=363)
        self.total = "10000 GPUHR"

    def set_default(self, count=4, minimums=(), maximums=()):
        return models.CallSpendProfileDefault.objects.create(
            call=self.proposal.round.call,
            count=count,
            minimums=list(minimums),
            maximums=list(maximums),
        )

    def details(self):
        details = openportal.AwardDetails("{}")
        if self.start:
            details.start_date = self.start
        if self.end:
            details.end_date = self.end
        if self.total:
            details.allocation = allocation(self.total)
        return details

    def create(self, remote_identifier=None):
        self.number += 1
        remote_allocation = models.RemoteAllocation.objects.create(
            name=f"award {self.number}",
            project=self.project,
            service_settings=self.settings,
            backend_id=f"airr-gw_{self.number}.airr",
        )
        with mock.patch.object(
            models.RemoteAllocation, "get_project_details", return_value=self.details()
        ):
            return remote_project_service.get_or_create_remote_project(
                remote_allocation, DESTINATION, remote_identifier=remote_identifier
            )

    def test_the_calls_default_becomes_the_awards_profile(self):
        self.set_default(4, [10, 20, 30, 40], [10, 20, 30, 40])
        profile = self.create().spend_profile
        self.assertEqual(len(profile), 4)
        self.assertEqual(
            profile[0],
            {
                "from": self.start.isoformat(),
                "minimum": "1000 GPUHR",
                "maximum": "1000 GPUHR",
            },
        )
        self.assertEqual(profile[3]["minimum"], "4000 GPUHR")
        # The award can be used on 363 days (its end date is exclusive), so
        # the second period starts 363 // 4 = 90 days in.
        self.assertEqual(
            profile[1]["from"], (self.start + datetime.timedelta(days=90)).isoformat()
        )

    def test_the_approved_path_applies_it_too(self):
        self.set_default(2, [], [50, 50])
        profile = self.create(remote_identifier="u6aa.brics").spend_profile
        self.assertEqual([entry["maximum"] for entry in profile], ["5000 GPUHR"] * 2)

    def test_a_call_without_a_default_gives_no_profile(self):
        self.assertIsNone(self.create().spend_profile)

    def test_a_project_not_from_a_call_gives_no_profile(self):
        self.set_default(2, [], [50, 50])
        self.project = structure_factories.ProjectFactory(
            customer=self.project.customer
        )
        self.assertIsNone(self.create().spend_profile)

    def test_an_award_that_exists_already_is_left_alone(self):
        remote_project = self.create()
        self.set_default(2, [], [50, 50])
        found = remote_project_service.get_or_create_remote_project(
            remote_project.remote_allocation, DESTINATION
        )
        self.assertEqual(found.pk, remote_project.pk)
        self.assertIsNone(found.spend_profile)

    def test_it_is_detached_from_the_call_afterwards(self):
        default = self.set_default(2, [], [50, 50])
        remote_project = self.create()
        default.maximums = [10, 90]
        default.save()
        remote_project.refresh_from_db()
        self.assertEqual(remote_project.spend_profile[0]["maximum"], "5000 GPUHR")

    def test_an_award_without_dates_or_amount_gets_none(self):
        self.set_default(2, [], [50, 50])
        for missing in ("end", "total"):
            with self.subTest(missing=missing):
                saved = self.end, self.total
                setattr(self, missing, None)
                self.assertIsNone(self.create().spend_profile)
                self.end, self.total = saved

    def test_a_period_already_over_skips_the_default(self):
        """The edit rules fix an ended period at once, and its minimum would
        be charged: the allocator sets the profile by hand instead."""
        self.set_default(4, [25, 25, 25, 25])
        self.start = self.today - datetime.timedelta(days=200)
        self.end = self.today + datetime.timedelta(days=163)
        with self.assertLogs("waldur_openportal.spend_profiles", "WARNING") as logs:
            self.assertIsNone(self.create().spend_profile)
        self.assertIn("already ended", "\n".join(logs.output))

    def test_a_period_begun_but_not_over_is_fine(self):
        self.set_default(2, [50, 50])
        self.start = self.today - datetime.timedelta(days=10)
        self.assertEqual(len(self.create().spend_profile), 2)

    def test_an_error_working_it_out_does_not_stop_the_award(self):
        self.set_default(2, [], [50, 50])
        remote_allocation = models.RemoteAllocation.objects.create(
            name="award",
            project=self.project,
            service_settings=self.settings,
            backend_id="airr-gw_x.airr",
        )
        with (
            mock.patch.object(
                models.RemoteAllocation,
                "get_project_details",
                side_effect=ValueError("broken"),
            ),
            self.assertLogs("waldur_openportal.spend_profiles", "WARNING"),
        ):
            remote_project = remote_project_service.get_or_create_remote_project(
                remote_allocation, DESTINATION
            )
        self.assertIsNotNone(remote_project.pk)
        self.assertIsNone(remote_project.spend_profile)
