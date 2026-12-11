"""A call's resource template sets, per numeric option of its offering, a
default and a minimum and maximum for what an applicant requests. The
applicant gets the default unless they enter a value, which must lie within
the template's bounds and the offering's own."""

import datetime
from unittest import mock

from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from waldur_core.permissions.fixtures import ProposalRole
from waldur_core.structure.tests import factories as structure_factories
from waldur_mastermind.marketplace.tests import factories as marketplace_factories
from waldur_mastermind.proposal import models
from waldur_mastermind.proposal.enums import (
    CallStates,
    ProposalStates,
    RequestedOfferingStates,
)
from waldur_mastermind.proposal.tests import factories as proposal_factories
from waldur_mastermind.proposal.tests import fixtures as proposal_fixtures

OPTIONS = {
    "options": {
        "allocation": {
            "type": "integer",
            "label": "Allocation",
            "min": 0,
            "max": 50000,
        },
        "name": {"type": "string", "label": "Name"},
    },
    "order": ["allocation", "name"],
}
BOUNDS = {"allocation": {"default": 10000, "min": 1000, "max": 20000}}


class TemplateOptionBoundsTest(APITestCase):
    def setUp(self):
        self.staff = structure_factories.UserFactory(is_staff=True)
        self.call = proposal_factories.CallFactory(state=CallStates.ACTIVE)
        self.round = proposal_factories.RoundFactory(
            call=self.call, start_time=timezone.now() - datetime.timedelta(days=1)
        )
        self.offering = marketplace_factories.OfferingFactory(options=OPTIONS)
        self.requested_offering = proposal_factories.RequestedOfferingFactory(
            call=self.call,
            offering=self.offering,
            state=RequestedOfferingStates.ACCEPTED,
        )
        self.template = proposal_factories.CallResourceTemplateFactory(
            call=self.call,
            requested_offering=self.requested_offering,
            name="Small",
            attributes={},
            option_bounds=BOUNDS,
        )
        self.proposal = proposal_factories.ProposalFactory(
            round=self.round, state=ProposalStates.DRAFT
        )
        self.client.force_authenticate(self.staff)

    # The template

    def save_template(self, bounds):
        url = proposal_factories.CallResourceTemplateFactory.get_url(
            self.call, self.template
        )
        return self.client.patch(
            url, {"name": self.template.name, "option_bounds": bounds}, format="json"
        )

    def test_a_template_takes_bounds(self):
        response = self.save_template(
            {"allocation": {"default": 5000, "min": 5000, "max": 5000}}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.template.refresh_from_db()
        self.assertEqual(
            self.template.option_bounds,
            {"allocation": {"default": 5000, "min": 5000, "max": 5000}},
        )

    def test_bounds_that_do_not_fit_are_refused(self):
        for bounds in (
            {"storage": {"max": 10}},  # no such option
            {"name": {"max": 10}},  # not a number
            {"allocation": {"min": 20, "max": 10}},
            {"allocation": {"default": 30, "max": 10}},
            {"allocation": {"max": 60000}},  # beyond the offering's own max
            {"allocation": {"max": 10.5}},  # an integer option
            {"allocation": {"ceiling": 10}},
        ):
            with self.subTest(bounds=bounds):
                response = self.save_template(bounds)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("option_bounds", response.data)

    # The request

    def request(self, **payload):
        url = proposal_factories.RequestedResourceFactory.get_list_url(self.proposal)
        return self.client.post(
            url,
            {"call_resource_template_uuid": self.template.uuid.hex, **payload},
            format="json",
        )

    def test_the_applicant_gets_the_default(self):
        response = self.request()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        resource = models.RequestedResource.objects.get(uuid=response.data["uuid"])
        self.assertEqual(resource.attributes["allocation"], 10000)

    def test_other_values_keep_the_template_default(self):
        """The template's attributes and the applicant's are merged."""
        response = self.request(attributes={"name": "Ours"})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        resource = models.RequestedResource.objects.get(uuid=response.data["uuid"])
        self.assertEqual(resource.attributes, {"allocation": 10000, "name": "Ours"})

    def test_a_value_within_the_bounds(self):
        response = self.request(attributes={"allocation": 15000})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)

    def test_a_value_outside_them_is_refused(self):
        for value in (500, 25000, "NaN", "Infinity", "sNaN"):
            with self.subTest(value=value):
                response = self.request(attributes={"allocation": value})
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("attributes", response.data)

    def test_a_fixed_value(self):
        self.template.option_bounds = {
            "allocation": {"default": 10000, "min": 10000, "max": 10000}
        }
        self.template.save()
        self.assertEqual(
            self.request(attributes={"allocation": 12000}).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(self.request().status_code, status.HTTP_201_CREATED)

    def test_changing_a_request_is_held_to_them_too(self):
        response = self.request()
        url = proposal_factories.RequestedResourceFactory.get_url(
            self.proposal,
            models.RequestedResource.objects.get(uuid=response.data["uuid"]),
        )
        response = self.client.patch(
            url, {"attributes": {"allocation": 30000}}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        response = self.client.patch(
            url, {"attributes": {"allocation": 12000}}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_the_offerings_own_limits_without_bounds(self):
        self.template.option_bounds = {}
        self.template.save()
        response = self.request(attributes={"allocation": 60000})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("attributes", response.data)

    def test_no_direct_request_around_the_bounds(self):
        url = proposal_factories.RequestedResourceFactory.get_list_url(self.proposal)
        response = self.client.post(
            url,
            {
                "requested_offering_uuid": self.requested_offering.uuid.hex,
                "attributes": {"allocation": 40000},
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


@mock.patch(
    "waldur_mastermind.proposal.views.tasks.notify_user_about_proposal_state_update.delay"
)
@mock.patch(
    "waldur_mastermind.proposal.views.tasks.notify_call_managers_about_new_proposal_submission.delay"
)
class SubmissionRechecksBoundsTest(APITestCase):
    """A request is checked when it is made or changed; submission checks it
    again against the bounds as they stand, in case they were revised since."""

    def setUp(self):
        self.fixture = proposal_fixtures.ProposalFixture()
        self.proposal = self.fixture.proposal
        self.proposal.state = ProposalStates.DRAFT
        self.proposal.save()
        self.proposal.add_user(self.proposal.created_by, ProposalRole.MANAGER)
        models.CallWorkflowStep.objects.filter(call=self.proposal.round.call).delete()
        self.proposal.requestedresource_set.all().delete()
        offering = self.fixture.offering
        offering.components.all().delete()  # no amount to name
        offering.options = OPTIONS
        offering.save()
        self.offering = offering
        requested_offering = proposal_factories.RequestedOfferingFactory(
            call=self.fixture.call,
            offering=offering,
            state=RequestedOfferingStates.ACCEPTED,
        )
        self.template = proposal_factories.CallResourceTemplateFactory(
            call=self.fixture.call,
            requested_offering=requested_offering,
            name="Small",
            attributes={},
            option_bounds=BOUNDS,
        )
        self.requested = proposal_factories.RequestedResourceFactory(
            proposal=self.proposal,
            requested_offering=requested_offering,
            call_resource_template=self.template,
            resource=None,
            attributes={"allocation": 15000},
        )
        self.url = proposal_factories.ProposalFactory.get_url(self.proposal, "submit")
        self.client.force_authenticate(self.fixture.staff)

    def test_a_request_within_the_bounds_is_submitted(self, *mocks):
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_bounds_lowered_since_refuse_it(self, *mocks):
        self.template.option_bounds = {"allocation": {"default": 5000, "max": 10000}}
        self.template.save()
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        message = str(response.data)
        self.assertIn("Small", message)
        self.assertIn("no more than 10,000", message)
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.state, ProposalStates.DRAFT)

    def test_the_offerings_own_limits_too(self, *mocks):
        self.requested.call_resource_template = None
        self.requested.attributes = {"allocation": 60000}
        self.requested.save()
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(self.offering.name, str(response.data))
