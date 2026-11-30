"""Small accounting fixes found tracing a project that moved between awards.

- A site works an award's allocation back from its accounts, and it comes
  out a hair off what was sent (9999.999995 GPUHR for 10000). The site
  echoes the award as sent, and the awarding portal takes a confirmation
  within rounding as the award, so neither sees a change that is not there.
- Waldur's month-end records that a charge was paid from credit are not
  more credit.
"""

import datetime
import decimal
from unittest import mock

import openportal
from django.test import TestCase

from waldur_core.structure.tests import fixtures as structure_fixtures
from waldur_mastermind.invoices import models as invoice_models
from waldur_mastermind.invoices.tests import factories as invoice_factories
from waldur_openportal import models, remote_project_service, utils
from waldur_openportal.board import OpenPortalBoard, _within_rounding

DESTINATION = "airr.brics.isambard-ai"


def _allocation(text):
    return openportal.Allocation.from_string(text)


class WithinRoundingTest(TestCase):
    def test_a_hair_off_is_the_same_award(self):
        self.assertTrue(
            _within_rounding(
                _allocation("10000 GPUHR"), _allocation("9999.999995 GPUHR")
            )
        )

    def test_a_real_change_is_not(self):
        self.assertFalse(
            _within_rounding(_allocation("10000 GPUHR"), _allocation("9999 GPUHR"))
        )

    def test_nor_are_other_units(self):
        self.assertFalse(
            _within_rounding(_allocation("10000 GPUHR"), _allocation("10000 NHR"))
        )


class SiteEchoesTheAwardAsSentTest(TestCase):
    def setUp(self):
        patcher = mock.patch(
            "waldur_openportal.config.ensure_config_loaded", return_value=True
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        project = structure_fixtures.ProjectFixture().project
        template = models.ProjectTemplate.objects.create(
            name="gpu", portal="testportal", allocation_units_mapping={"GPUHR": 4.0}
        )
        models.ManagedProject.objects.create(
            destination=DESTINATION,
            identifier="award.airr",
            project=project,
            project_template=template,
            details={"name": "Award", "allocation": "10000 GPUHR"},
        )

    def award(self, inferred):
        with mock.patch(
            "waldur_openportal.utils.infer_allocation_from_accounting",
            return_value=decimal.Decimal(inferred),
        ):
            details = OpenPortalBoard(DESTINATION).get_award(
                openportal.ProjectIdentifier("award.airr")
            )
        return str(details.allocation)

    def test_within_rounding_the_award_is_echoed_as_sent(self):
        self.assertEqual(
            self.award("9999.999994960118"), str(_allocation("10000 GPUHR"))
        )

    def test_a_real_difference_is_reported(self):
        self.assertEqual(self.award("9000"), str(_allocation("9000 GPUHR")))


class AwardingPortalTakesRoundingAsConfirmedTest(TestCase):
    def remote_project(self, sent, confirmed):
        project = models.RemoteProject(
            destination=DESTINATION,
            last_sent_details={"allocation": sent},
            last_confirmed_details={"allocation": confirmed},
        )
        remote_project_service.reconcile_allocation(project)
        return project

    def test_a_hair_off_is_confirmed(self):
        project = self.remote_project("10000 GPUHR", "9999.999994960119 GPUHR")
        self.assertEqual(project.current_allocation, decimal.Decimal("10000"))
        self.assertIsNone(project.pending_allocation)

    def test_a_real_difference_is_still_pending(self):
        project = self.remote_project("10000 GPUHR", "3129.65 GPUHR")
        self.assertEqual(project.current_allocation, decimal.Decimal("3129.65"))
        self.assertEqual(project.pending_allocation, decimal.Decimal("10000"))


class CompensationIsNotCreditTest(TestCase):
    """A month's charge, and Waldur's record that credit paid for it: the
    spend counts once, and the payment is not more credit."""

    def setUp(self):
        fixture = structure_fixtures.ProjectFixture()
        self.project = fixture.project
        invoice_models.CustomerCredit.objects.create(
            customer=fixture.customer, value=1000
        )
        invoice_models.ProjectCredit.objects.create(project=self.project, value=100)
        last_month = datetime.date.today().replace(day=1) - datetime.timedelta(days=1)
        invoice = invoice_factories.InvoiceFactory(
            customer=fixture.customer, year=last_month.year, month=last_month.month
        )
        charge = invoice_factories.InvoiceItemFactory(
            invoice=invoice, project=self.project, unit_price=40, quantity=1
        )
        invoice_factories.InvoiceItemFactory(
            invoice=invoice,
            project=self.project,
            unit_price=-40,
            quantity=1,
            details={"is_compensation": True, "compensation_of_item": charge.uuid.hex},
        )

    def test_the_payment_is_not_counted_as_credit(self):
        credits, spend = utils.get_project_spend_info(
            self.project, include_current_month=False
        )
        self.assertEqual(credits, decimal.Decimal(100))
        self.assertEqual(spend, decimal.Decimal(40))
        self.assertEqual(utils.get_project_credits(self.project), decimal.Decimal(140))

    def test_a_real_credit_still_is(self):
        invoice = (
            invoice_models.InvoiceItem.objects.filter(project=self.project)
            .first()
            .invoice
        )
        invoice_factories.InvoiceItemFactory(
            invoice=invoice, project=self.project, unit_price=-10, quantity=1
        )
        credits, _ = utils.get_project_spend_info(
            self.project, include_current_month=False
        )
        self.assertEqual(credits, decimal.Decimal(110))
