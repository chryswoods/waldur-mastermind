"""Setting a call's default spend profile: by those who manage the call."""

from rest_framework import status, test

from waldur_core.permissions.enums import PermissionEnum
from waldur_core.permissions.fixtures import CallRole
from waldur_core.structure.tests import factories as structure_factories
from waldur_mastermind.proposal.enums import CallStates
from waldur_mastermind.proposal.tests import factories as proposal_factories
from waldur_openportal import models

RISING = {"count": 4, "minimums": [10, 20, 30, 40], "maximums": [10, 20, 30, 40]}


class CallSpendProfileDefaultApiTest(test.APITestCase):
    def setUp(self):
        self.call = proposal_factories.CallFactory(state=CallStates.ACTIVE)
        self.url = f"/api/openportal-call-spend-profiles/{self.call.uuid.hex}/"
        self.call_manager = structure_factories.UserFactory()
        CallRole.MANAGER.add_permission(PermissionEnum.UPDATE_CALL)
        CallRole.MANAGER.add_permission(PermissionEnum.LIST_CALLS)
        self.call.add_user(self.call_manager, CallRole.MANAGER)
        self.client.force_authenticate(self.call_manager)

    def test_a_call_without_one(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(
            response.data,
            {
                "call_uuid": self.call.uuid.hex,
                "count": None,
                "minimums": [],
                "maximums": [],
            },
        )

    def test_call_manager_sets_reads_and_clears_it(self):
        response = self.client.put(self.url, RISING, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["count"], 4)
        stored = models.CallSpendProfileDefault.objects.get(call=self.call)
        self.assertEqual(stored.minimums, [10, 20, 30, 40])

        self.assertEqual(self.client.get(self.url).data["maximums"], [10, 20, 30, 40])

        changed = {"count": 2, "minimums": [], "maximums": [33.33, 66.67]}
        response = self.client.put(self.url, changed, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        stored.refresh_from_db()
        self.assertEqual((stored.count, stored.minimums), (2, []))
        self.assertEqual(stored.maximums, [33.33, 66.67])

        response = self.client.delete(self.url)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(models.CallSpendProfileDefault.objects.exists())
        self.assertIsNone(self.client.get(self.url).data["count"])

    def test_a_bad_pattern_is_refused_with_why(self):
        bad = {"count": 2, "minimums": [60, 50], "maximums": []}
        response = self.client.put(self.url, bad, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("more than 100", str(response.data))
        self.assertFalse(models.CallSpendProfileDefault.objects.exists())

    def test_others_cannot_set_it(self):
        reviewer = structure_factories.UserFactory()
        CallRole.REVIEWER.add_permission(PermissionEnum.LIST_CALLS)
        self.call.add_user(reviewer, CallRole.REVIEWER)
        for user, expected in (
            (reviewer, status.HTTP_403_FORBIDDEN),
            (structure_factories.UserFactory(), status.HTTP_404_NOT_FOUND),
        ):
            with self.subTest(expected=expected):
                self.client.force_authenticate(user)
                self.assertEqual(
                    self.client.put(self.url, RISING, format="json").status_code,
                    expected,
                )
                self.assertEqual(self.client.delete(self.url).status_code, expected)
        self.assertFalse(models.CallSpendProfileDefault.objects.exists())

    def test_staff_can_set_it(self):
        self.client.force_authenticate(structure_factories.UserFactory(is_staff=True))
        response = self.client.put(self.url, RISING, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
