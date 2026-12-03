"""The project.allow_end_date_change_requests feature: on by default, as
upstream. Switched off, nobody can ask for a project end date change, while
the requests made already can still be approved, rejected or cancelled."""

from datetime import timedelta

from django.utils import timezone
from rest_framework import status, test

from waldur_core.core import features as core_features
from waldur_core.core import models as core_models
from waldur_core.core.enums import ReviewStates
from waldur_core.permissions.enums import PermissionEnum
from waldur_core.permissions.fixtures import CustomerRole
from waldur_core.structure import models
from waldur_core.structure.tests import factories, fixtures

FEATURE = "project.allow_end_date_change_requests"


class EndDateChangeRequestSwitchTest(test.APITestCase):
    def setUp(self):
        self.fixture = fixtures.ProjectFixture()
        self.project = self.fixture.project
        self.list_url = factories.ProjectEndDateChangeRequestFactory.get_list_url()

    def switch(self, on):
        core_models.Feature.objects.update_or_create(
            key=FEATURE, defaults={"value": on}
        )

    def ask(self):
        self.client.force_authenticate(self.fixture.manager)
        return self.client.post(
            self.list_url,
            {
                "project": factories.ProjectFactory.get_url(self.project),
                "requested_end_date": (timezone.now() + timedelta(days=60))
                .date()
                .isoformat(),
            },
        )

    def pending(self):
        return models.ProjectEndDateChangeRequest.objects.create(
            project=self.project,
            requested_end_date=(timezone.now() + timedelta(days=30)).date(),
            created_by=self.fixture.manager,
            state=ReviewStates.PENDING,
        )

    def test_on_by_default(self):
        self.assertTrue(core_features.is_enabled(FEATURE))
        self.assertEqual(self.ask().status_code, status.HTTP_201_CREATED)

    def test_off_refuses_a_request_and_says_why(self):
        self.switch(False)
        response = self.ask()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("not available", str(response.data))
        self.assertFalse(models.ProjectEndDateChangeRequest.objects.exists())

    def test_off_still_lets_an_owner_reject_one_made_before(self):
        # Reviewing needs UPDATE_PROJECT, as in upstream's own tests.
        CustomerRole.OWNER.add_permission(PermissionEnum.UPDATE_PROJECT)
        self.addCleanup(
            lambda: CustomerRole.OWNER.delete_permission(PermissionEnum.UPDATE_PROJECT)
        )
        request = self.pending()
        self.switch(False)
        self.client.force_authenticate(self.fixture.owner)
        url = factories.ProjectEndDateChangeRequestFactory.get_url(request, "reject")
        response = self.client.post(url, {"comment": "Please email the allocator."})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        request.refresh_from_db()
        self.assertEqual(request.state, ReviewStates.REJECTED)

    def test_off_still_lets_the_requester_cancel(self):
        request = self.pending()
        self.switch(False)
        self.client.force_authenticate(self.fixture.manager)
        url = factories.ProjectEndDateChangeRequestFactory.get_url(request, "cancel")
        self.assertEqual(self.client.post(url).status_code, status.HTTP_200_OK)
