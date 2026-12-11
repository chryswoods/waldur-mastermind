"""Bounds a call's resource template sets on the values an applicant requests.

A call manager gives a template, per numeric option of its offering (such as
an OpenPortal-Remote site's ``allocation``), a default and a minimum and
maximum (``CallResourceTemplate.option_bounds``):

    {"allocation": {"default": 10000, "min": 1000, "max": 10000}}

An applicant who requests a resource from the template gets the default
unless they enter a value, which must then lie within the template's bounds
and the offering's own (the option's ``min`` and ``max``). A template with
the same minimum, maximum and default fixes the value.

The bounds bind applicants only: a call manager sets the awarded amounts
freely (AwardedResource), within whatever the marketplace itself enforces
when the award is made.
"""

from decimal import Decimal, InvalidOperation

from django.utils.translation import gettext_lazy as _
from rest_framework import serializers

NUMERIC_TYPES = ("integer", "money")
BOUND_KEYS = ("default", "min", "max")


def _number(value) -> Decimal | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    # NaN and infinities are not amounts, and NaN cannot be compared.
    return number if number.is_finite() else None


def _display(value: Decimal) -> str:
    return f"{value:,.0f}" if value == value.to_integral_value() else f"{value:,}"


def offering_options(offering) -> dict:
    """The offering's user-input options: what an order or request enters."""
    return ((offering.options or {}).get("options") or {}) if offering else {}


def validate_bounds(bounds, offering) -> dict:
    """Check a template's bounds against its offering: each a numeric option
    of it, with numbers, min <= default <= max, and within the option's own
    min and max. Returns the bounds with their numbers as plain numbers."""
    if not bounds:
        return {}
    if not isinstance(bounds, dict):
        raise serializers.ValidationError(_("Bounds must be an object."))
    options = offering_options(offering)
    cleaned = {}
    for name, bound in bounds.items():
        option = options.get(name)
        if option is None:
            raise serializers.ValidationError(
                _("%(offering)s has no option '%(name)s' to bound.")
                % {"offering": offering.name, "name": name}
            )
        if option.get("type") not in NUMERIC_TYPES:
            raise serializers.ValidationError(
                _("Option '%(name)s' is not a number, so it cannot be bounded.")
                % {"name": name}
            )
        if not isinstance(bound, dict) or set(bound) - set(BOUND_KEYS):
            raise serializers.ValidationError(
                _("Bounds of '%(name)s' may set only default, min and max.")
                % {"name": name}
            )
        values = {}
        for key in BOUND_KEYS:
            if key not in bound or bound[key] in (None, ""):
                continue
            number = _number(bound[key])
            if number is None:
                raise serializers.ValidationError(
                    _("The %(key)s of '%(name)s' must be a number.")
                    % {"key": key, "name": name}
                )
            if option.get("type") == "integer" and number != number.to_integral_value():
                raise serializers.ValidationError(
                    _("The %(key)s of '%(name)s' must be a whole number.")
                    % {"key": key, "name": name}
                )
            values[key] = number
        low, high = values.get("min"), values.get("max")
        if low is not None and high is not None and low > high:
            raise serializers.ValidationError(
                _("The min of '%(name)s' is more than its max.") % {"name": name}
            )
        if "default" in values:
            _check_value(name, values["default"], low, high, _("The default"))
        for key, number in values.items():
            _check_value(
                name,
                number,
                _number(option.get("min")),
                _number(option.get("max")),
                _("The %(key)s") % {"key": key},
                site=offering.name,
            )
        cleaned[name] = {
            key: int(number) if number == number.to_integral_value() else float(number)
            for key, number in values.items()
        }
    return cleaned


def _check_value(name, value, low, high, what, site=None):
    where = _("%(site)s allows") % {"site": site} if site else _("this template allows")
    if low is not None and value < low:
        raise serializers.ValidationError(
            _(
                "%(what)s of '%(name)s' is %(value)s, but %(where)s no less than %(low)s."
            )
            % {
                "what": what,
                "name": name,
                "value": _display(value),
                "where": where,
                "low": _display(low),
            }
        )
    if high is not None and value > high:
        raise serializers.ValidationError(
            _(
                "%(what)s of '%(name)s' is %(value)s, but %(where)s no more than %(high)s."
            )
            % {
                "what": what,
                "name": name,
                "value": _display(value),
                "where": where,
                "high": _display(high),
            }
        )


def template_attributes(template) -> dict:
    """What a request from the template starts with: its attributes, with
    each bounded option at its default."""
    attributes = dict(template.attributes or {})
    for name, bound in (template.option_bounds or {}).items():
        if bound.get("default") is not None:
            attributes[name] = bound["default"]
    return attributes


def check_request(attributes, offering, template=None) -> dict:
    """An applicant's requested attributes, with each of the template's
    bounded options at its default where none is entered, and every numeric
    value within the template's bounds and the offering's. Raises a
    ValidationError on "attributes"."""
    attributes = dict(attributes or {})
    bounds = (template.option_bounds or {}) if template is not None else {}
    for name, bound in bounds.items():
        if attributes.get(name) in (None, "") and bound.get("default") is not None:
            attributes[name] = bound["default"]
    options = offering_options(offering)
    try:
        for name, option in options.items():
            if option.get("type") not in NUMERIC_TYPES or attributes.get(name) in (
                None,
                "",
            ):
                continue
            value = _number(attributes[name])
            if value is None:
                raise serializers.ValidationError(
                    _("'%(name)s' must be a number.") % {"name": name}
                )
            bound = bounds.get(name) or {}
            _check_value(
                name,
                value,
                _number(bound.get("min")),
                _number(bound.get("max")),
                _("The value"),
            )
            _check_value(
                name,
                value,
                _number(option.get("min")),
                _number(option.get("max")),
                _("The value"),
                site=offering.name,
            )
    except serializers.ValidationError as e:
        raise serializers.ValidationError({"attributes": e.detail})
    return attributes
