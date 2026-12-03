"""The OpenAPI schema describes what the API returns, so the generated
waldur-js-client types it correctly."""

from unittest import mock

from django.test import TestCase
from drf_spectacular.generators import SchemaGenerator
from drf_spectacular.settings import spectacular_settings
from rest_framework.routers import DefaultRouter

from waldur_mastermind.ai_reporting import urls


def _schema():
    router = DefaultRouter()
    urls.register_in(router)
    # The project's post-processing hooks expect the whole API's schema;
    # this is just this app's.
    with mock.patch.object(spectacular_settings, "POSTPROCESSING_HOOKS", []):
        return SchemaGenerator(patterns=router.urls).get_schema(
            request=None, public=True
        )


class ReportingMessageSchemaTest(TestCase):
    def test_new_files_is_a_list_of_file_names(self):
        field = _schema()["components"]["schemas"]["ReportingMessage"]["properties"][
            "new_files"
        ]
        self.assertEqual(field["type"], "array")
        self.assertEqual(field["items"], {"type": "string"})
        self.assertTrue(field.get("readOnly"))
