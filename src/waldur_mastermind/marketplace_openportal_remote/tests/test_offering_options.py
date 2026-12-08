"""An OpenPortal-Remote site's awards take their allocation from the resource
option "allocation", which an order sets from its user input of the same
name. Both are added to the offering when missing; options already there, as
staff set them, are left alone."""

from django.test import TestCase

from waldur_core.structure.tests import factories as structure_factories
from waldur_mastermind.marketplace.tests import factories as marketplace_factories
from waldur_mastermind.marketplace_openportal_remote import PLUGIN_NAME


class AllocationOptionTest(TestCase):
    def site(self, **kwargs):
        settings = structure_factories.ServiceSettingsFactory(
            options={
                "allocation_unit": "GPUHR",
                "default_allocation": 5000,
                "max_allocation": 20000,
            }
        )
        offering = marketplace_factories.OfferingFactory(
            type=PLUGIN_NAME, scope=settings, **kwargs
        )
        offering.refresh_from_db()
        return offering

    def test_both_are_added_when_missing(self):
        offering = self.site()
        user_input = offering.options["options"]["allocation"]
        self.assertEqual(user_input["type"], "integer")
        self.assertEqual(user_input["label"], "Allocation (GPUHR)")
        self.assertEqual(user_input["default"], 5000)
        self.assertEqual(user_input["max"], 20000)
        self.assertEqual(user_input["min"], 0)
        self.assertIn("allocation", offering.options["order"])
        resource_option = offering.resource_options["options"]["allocation"]
        self.assertEqual(resource_option["type"], "integer")
        self.assertEqual(resource_option["max"], 20000)
        self.assertIn("allocation", offering.resource_options["order"])

    def test_options_staff_set_are_left_alone(self):
        offering = self.site()
        mine = {"type": "integer", "label": "Allocation (GPUHr)", "default": 10000}
        offering.options["options"]["allocation"] = mine
        offering.resource_options["options"]["allocation"] = {
            **offering.resource_options["options"]["allocation"],
            "label": "Mine",
        }
        offering.save()
        offering.refresh_from_db()
        self.assertEqual(offering.options["options"]["allocation"], mine)
        self.assertEqual(
            offering.resource_options["options"]["allocation"]["label"], "Mine"
        )

    def test_other_options_are_kept(self):
        offering = self.site(
            options={
                "options": {"name": {"type": "string", "label": "Name"}},
                "order": ["name"],
            }
        )
        self.assertEqual(offering.options["order"], ["name", "allocation"])
        self.assertIn("name", offering.options["options"])

    def test_other_offerings_are_not_touched(self):
        offering = marketplace_factories.OfferingFactory()
        offering.refresh_from_db()
        self.assertNotIn("allocation", (offering.options or {}).get("options", {}))
