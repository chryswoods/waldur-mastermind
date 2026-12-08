import logging

from waldur_mastermind.marketplace import models as marketplace_models
from waldur_mastermind.marketplace import utils as marketplace_utils
from waldur_mastermind.marketplace_openportal_remote import PLUGIN_NAME
from waldur_openportal import models as openportal_models

logger = logging.getLogger(__name__)

COMPONENT_FIELDS = {
    "node_usage",
    "node_limit",
}


def update_component_quota(sender, instance, created=False, **kwargs):
    if created:
        return

    if not set(instance.tracker.changed()) & COMPONENT_FIELDS:
        return

    marketplace_utils.update_component_quota(instance, PLUGIN_NAME)


def create_offering_user_for_openportal_remote_user(sender, allocation, user, **kwargs):
    logger.info(
        f"OpenPortal Remote - creating offering user for user {user} in {allocation}"
    )
    try:
        offering = marketplace_models.Offering.objects.get(
            scope=allocation.service_settings
        )
    except marketplace_models.Offering.DoesNotExist:
        logger.warning(
            "Skipping OpenPortal Remote user synchronization because offering is not found. "
            "OpenPortal settings ID: %s",
            allocation.service_settings_id,
        )
        return

    # Through the shared creator so a provider-scoped offering gets a backed
    # account rather than one that stays unbacked until an adoption run.
    marketplace_utils.create_offering_user(user, offering)


def drop_offering_user_for_openportal_remote_user(sender, allocation, user, **kwargs):
    logger.info(
        f"OpenPortal Remote - dropping offering user for user {user} in {allocation}"
    )
    try:
        offering = marketplace_models.Offering.objects.get(
            scope=allocation.service_settings
        )
    except marketplace_models.Offering.DoesNotExist:
        logger.warning(
            "Skipping OpenPortal Remote user synchronization because offering is not found. "
            "OpenPortal settings ID: %s",
            allocation.service_settings_id,
        )
        return

    marketplace_models.OfferingUser.objects.filter(
        offering=offering, user=user
    ).delete()


def sync_component_user_usage_when_allocation_user_usage_is_submitted(
    sender, instance, **kwargs
):
    marketplace_utils.sync_component_user_usage(instance, PLUGIN_NAME)


def _site_option(offering, name):
    """A setting of the site (the offering's service settings), or None."""
    if not offering.scope:
        return None
    try:
        return offering.scope.get_option(name)
    except Exception as e:
        logger.error(f"Error getting {name} from scope: {e}")
        return None


def _as_int(value, name):
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (ValueError, TypeError) as e:
        logger.error(f"Error converting {name} to int: {e}.")
        return None


def _add_option_if_missing(options, name, definition) -> tuple[dict, bool]:
    """``options`` ({"options": {...}, "order": [...]}) with ``name`` added if
    it is missing; an option already there is left exactly as it is."""
    if (
        not isinstance(options, dict)
        or not isinstance(options.get("options"), dict)
        or not isinstance(options.get("order"), list)
    ):
        options = {
            "options": dict((options or {}).get("options") or {})
            if isinstance(options, dict)
            else {},
            "order": list((options or {}).get("order") or [])
            if isinstance(options, dict)
            else [],
        }
        changed = True
    else:
        options = {
            "options": dict(options["options"]),
            "order": list(options["order"]),
        }
        changed = False
    if name not in options["options"]:
        options["options"][name] = definition
        changed = True
    if name not in options["order"]:
        options["order"].append(name)
        changed = True
    return options, changed


def sync_offering_resource_options(sender, instance, **kwargs):
    """An OpenPortal-Remote site's awards take their allocation from the
    resource option "allocation", which an order sets from its user input of
    the same name. Add both if they are missing; options already there, as
    staff set them, are left alone."""
    offering: marketplace_models.Offering = instance
    if offering.type != PLUGIN_NAME:
        return

    unit = openportal_models.site_unit(offering)
    max_allocation = _as_int(_site_option(offering, "max_allocation"), "max_allocation")
    default_allocation = _as_int(
        _site_option(offering, "default_allocation"), "default_allocation"
    )

    resource_option = {
        "type": "integer",
        "label": "Allocation",
        "help_text": "Allocation in resource units",
        "required": False,
        "min": 0,
    }
    user_input = {
        "type": "integer",
        "label": f"Allocation ({unit})",
        "help_text": f"The allocation to award, in {unit}.",
        "required": False,
        "min": 0,
    }
    if max_allocation is not None:
        resource_option["max"] = max_allocation
        user_input["max"] = max_allocation
    if default_allocation is not None:
        user_input["default"] = default_allocation

    resource_options, resource_changed = _add_option_if_missing(
        offering.resource_options, "allocation", resource_option
    )
    options, options_changed = _add_option_if_missing(
        offering.options, "allocation", user_input
    )
    if not (resource_changed or options_changed):
        return

    logger.info(
        "Adding the allocation option to OpenPortal-Remote offering %s",
        offering.uuid.hex,
    )
    offering.resource_options = resource_options
    offering.options = options
    # A queryset update sends no signal, so this handler is not run again.
    marketplace_models.Offering.objects.filter(pk=offering.pk).update(
        resource_options=resource_options, options=options
    )
