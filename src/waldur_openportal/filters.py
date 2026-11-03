import django_filters
from django.db.models import Q
from django.utils import timezone

from waldur_core.core import filters as core_filters
from waldur_core.structure import filters as structure_filters
from waldur_core.structure import models as structure_models

from . import models, utils


class AllocationFilter(structure_filters.BaseResourceFilter):
    class Meta(structure_filters.BaseResourceFilter.Meta):
        model = models.Allocation
        fields = structure_filters.BaseResourceFilter.Meta.fields + ("is_active",)


class RemoteAllocationFilter(structure_filters.BaseResourceFilter):
    class Meta(structure_filters.BaseResourceFilter.Meta):
        model = models.RemoteAllocation
        fields = structure_filters.BaseResourceFilter.Meta.fields + ("is_active",)


class AllocationUserUsageFilter(django_filters.FilterSet):
    allocation = core_filters.URLFilter(
        view_name="openportal-allocation-detail",
        field_name="allocation__uuid",
    )
    allocation_uuid = core_filters.RelatedUUIDFilter(
        view_name="openportal-allocation-detail", field_name="allocation__uuid"
    )

    user = core_filters.URLFilter(view_name="user-detail", field_name="user__uuid")
    user_uuid = core_filters.RelatedUUIDFilter(
        view_name="user-detail", field_name="user__uuid"
    )
    month = django_filters.NumberFilter(field_name="month")
    year = django_filters.NumberFilter(field_name="year")


class AssociationFilter(django_filters.FilterSet):
    allocation = core_filters.URLFilter(
        view_name="openportal-allocation-detail", field_name="allocation__uuid"
    )
    allocation_uuid = core_filters.RelatedUUIDFilter(
        view_name="openportal-allocation-detail", field_name="allocation__uuid"
    )


class RemoteAssociationFilter(django_filters.FilterSet):
    allocation = core_filters.URLFilter(
        view_name="openportal-remote-allocation-detail", field_name="allocation__uuid"
    )
    allocation_uuid = core_filters.RelatedUUIDFilter(
        view_name="openportal-remote-allocation-detail", field_name="allocation__uuid"
    )


class UserInfoFilter(django_filters.FilterSet):
    user = core_filters.URLFilter(view_name="user-detail", field_name="user__uuid")
    user_uuid = core_filters.RelatedUUIDFilter(
        view_name="user-detail", field_name="user__uuid"
    )


class ProjectInfoFilter(django_filters.FilterSet):
    project = core_filters.URLFilter(
        view_name="project-detail", field_name="project__uuid"
    )
    project_uuid = core_filters.RelatedUUIDFilter(
        view_name="project-detail", field_name="project__uuid"
    )


class ProjectTemplateFilter(django_filters.FilterSet):
    name = django_filters.CharFilter(field_name="name", lookup_expr="icontains")
    portal = django_filters.CharFilter(field_name="portal", lookup_expr="icontains")
    uuid = django_filters.UUIDFilter(field_name="uuid")


def _identifiers_for_project_uuid(value):
    """Return the set of OpenPortal project_identifier strings for a project UUID.

    See utils.get_project_usage_identifiers, which this delegates to so that
    the filters, the board's usage reports and the award accounting all find
    a project's usage the same way. Soft-deleted projects are included: their
    usage history is still cached and still wanted.
    """
    project = structure_models.Project.all_objects.filter(uuid=value).first()
    if project is None:
        return set()
    return utils.get_project_usage_identifiers(project)


class CachedProjectUsageReportFilter(django_filters.FilterSet):
    year = django_filters.NumberFilter(field_name="year")
    month = django_filters.NumberFilter(field_name="month")
    project_identifier = django_filters.CharFilter(field_name="project_identifier")
    resource = django_filters.CharFilter(field_name="resource")
    is_complete = django_filters.BooleanFilter(field_name="is_complete")
    project_uuid = core_filters.RelatedUUIDFilter(
        view_name="project-detail", method="filter_by_project_uuid"
    )

    def filter_by_project_uuid(self, queryset, name, value):
        return queryset.filter(
            project_identifier__in=_identifiers_for_project_uuid(value)
        )

    class Meta:
        model = models.CachedProjectUsageReport
        fields = []


class CachedProjectStorageReportFilter(django_filters.FilterSet):
    year = django_filters.NumberFilter(field_name="year")
    month = django_filters.NumberFilter(field_name="month")
    project_identifier = django_filters.CharFilter(field_name="project_identifier")
    resource = django_filters.CharFilter(field_name="resource")
    project_uuid = core_filters.RelatedUUIDFilter(
        view_name="project-detail", method="filter_by_project_uuid"
    )

    def filter_by_project_uuid(self, queryset, name, value):
        return queryset.filter(
            project_identifier__in=_identifiers_for_project_uuid(value)
        )

    class Meta:
        model = models.CachedProjectStorageReport
        fields = []


class ProjectAccountingSummaryFilter(django_filters.FilterSet):
    project_uuid = core_filters.RelatedUUIDFilter(
        view_name="project-detail", field_name="uuid"
    )
    customer_uuid = core_filters.RelatedUUIDFilter(
        view_name="customer-detail", field_name="customer__uuid"
    )
    is_active = django_filters.BooleanFilter(method="filter_is_active")
    offering_name = django_filters.CharFilter(method="filter_offering_name")

    def filter_offering_name(self, queryset, name, value):
        from waldur_mastermind.marketplace import models as marketplace_models
        from waldur_mastermind.marketplace.enums import ResourceStates

        project_ids = marketplace_models.Resource.objects.filter(
            offering__name__icontains=value, state=ResourceStates.OK
        ).values_list("project_id", flat=True)
        return queryset.filter(id__in=project_ids)

    def filter_is_active(self, queryset, name, value):
        today = timezone.now().date()
        if value:
            # Active: no end_date set, or end_date is in the future
            return queryset.filter(end_date__isnull=True) | queryset.filter(
                end_date__gt=today
            )
        else:
            # Inactive: end_date is set and has passed
            return queryset.filter(end_date__lte=today)

    class Meta:
        model = structure_models.Project
        fields = []


class ManagedProjectAccountingSummaryFilter(django_filters.FilterSet):
    # RelatedUUIDFilter rather than a plain UUIDFilter: it carries view_name,
    # which is what lets the schema hook attach x-waldur-operation-id. A UUID
    # query parameter without one fails schema generation.
    project_uuid = core_filters.RelatedUUIDFilter(
        view_name="project-detail", field_name="uuid"
    )

    class Meta:
        model = structure_models.Project
        fields = []


class ManagedProjectFilter(django_filters.FilterSet):
    identifier = django_filters.CharFilter(
        field_name="identifier", lookup_expr="icontains"
    )
    local_identifier = django_filters.CharFilter(
        field_name="local_identifier", lookup_expr="icontains"
    )
    query = django_filters.CharFilter(method="filter_search")
    hide_embargoed = django_filters.BooleanFilter(method="filter_hide_embargoed")

    def filter_search(self, queryset, name, value):
        return queryset.filter(
            Q(identifier__icontains=value)
            | Q(project__name__icontains=value)
            | Q(project_template__name__icontains=value)
            | Q(details__name__icontains=value)
        )

    def filter_hide_embargoed(self, queryset, name, value):
        """
        Drop awards that cannot be approved yet because earliest_approve is
        still in the future.

        AwardDetails serialises the timestamp as a canonical UTC ISO-8601
        string of fixed width, so it orders correctly as a string and can be
        compared inside the JSON document.  A JSON null sorts below any string
        and so is kept by the comparison, but a missing key matches neither it
        nor an exclude(), hence the explicit isnull branch.
        """
        if not value:
            return queryset

        now = timezone.now().strftime("%Y-%m-%dT%H:%M:%SZ")
        return queryset.filter(
            Q(details__earliest_approve__lte=now)
            | Q(details__earliest_approve__isnull=True)
        )

    project = core_filters.URLFilter(
        view_name="project-detail", field_name="project__uuid"
    )

    project_template = core_filters.URLFilter(
        view_name="openportal-project-template", field_name="project_template__uuid"
    )

    project_uuid = core_filters.RelatedUUIDFilter(
        view_name="project-detail", field_name="project__uuid"
    )
    project_template_uuid = core_filters.RelatedUUIDFilter(
        view_name="openportal-project-template-detail",
        field_name="project_template__uuid",
    )
    state = core_filters.ReviewStateFilter()

    class Meta:
        model = models.ManagedProject
        fields = []


class RemoteProjectFilter(django_filters.FilterSet):
    project_uuid = core_filters.RelatedUUIDFilter(
        view_name="project-detail", field_name="current_project__uuid"
    )
    project = core_filters.URLFilter(
        view_name="project-detail",
        field_name="current_project__uuid",
    )
    customer = core_filters.URLFilter(
        view_name="customer-detail",
        field_name="current_project__customer__uuid",
    )
    customer_uuid = core_filters.RelatedUUIDFilter(
        view_name="customer-detail",
        field_name="current_project__customer__uuid",
    )
    state = django_filters.MultipleChoiceFilter(
        field_name="state",
        choices=models.RemoteProjectState.CHOICES,
    )
    identifier = django_filters.CharFilter(lookup_expr="icontains")
    destination = django_filters.CharFilter(lookup_expr="icontains")
    query = django_filters.CharFilter(method="filter_search")

    def filter_search(self, queryset, name, value):
        return queryset.filter(
            Q(identifier__icontains=value)
            | Q(destination__icontains=value)
            | Q(current_project__name__icontains=value)
            | Q(last_confirmed_details__name__icontains=value)
            | Q(last_confirmed_details__description__icontains=value)
            | Q(last_sent_details__name__icontains=value)
            | Q(last_sent_details__description__icontains=value)
        )

    class Meta:
        model = models.RemoteProject
        fields = []


class RemoteProjectAuditEntryFilter(django_filters.FilterSet):
    remote_project_uuid = core_filters.RelatedUUIDFilter(
        view_name="openportal-remote-project-detail", field_name="remote_project__uuid"
    )
    project_uuid = core_filters.RelatedUUIDFilter(
        view_name="project-detail", field_name="remote_project__current_project__uuid"
    )
    event_type = django_filters.CharFilter(field_name="event_type")
    timestamp_after = django_filters.DateTimeFilter(
        field_name="timestamp", lookup_expr="gte"
    )
    timestamp_before = django_filters.DateTimeFilter(
        field_name="timestamp", lookup_expr="lte"
    )
    q = django_filters.CharFilter(method="filter_search", label="Search")

    def filter_search(self, queryset, name, value):
        return queryset.filter(
            Q(note__icontains=value)
            | Q(previous_details__icontains=value)
            | Q(new_details__icontains=value)
            | Q(performed_by__first_name__icontains=value)
            | Q(performed_by__last_name__icontains=value)
        )

    class Meta:
        model = models.RemoteProjectAuditEntry
        fields = []


class RemoteProjectAllocationEntryFilter(django_filters.FilterSet):
    remote_project_uuid = core_filters.RelatedUUIDFilter(
        view_name="openportal-remote-project-detail", field_name="remote_project__uuid"
    )
    project_uuid = core_filters.RelatedUUIDFilter(
        view_name="project-detail", field_name="remote_project__current_project__uuid"
    )

    class Meta:
        model = models.RemoteProjectAllocationEntry
        fields = []


class ManagedProjectAuditEntryFilter(django_filters.FilterSet):
    managed_project_identifier = django_filters.CharFilter(field_name="identifier")
    managed_project_destination = django_filters.CharFilter(field_name="destination")
    event_type = django_filters.CharFilter(field_name="event_type")
    timestamp_after = django_filters.DateTimeFilter(
        field_name="timestamp", lookup_expr="gte"
    )
    timestamp_before = django_filters.DateTimeFilter(
        field_name="timestamp", lookup_expr="lte"
    )
    q = django_filters.CharFilter(method="filter_search", label="Search")

    def filter_search(self, queryset, name, value):
        # Only named fields of the award details: matching the whole JSON
        # would reveal, one character at a time, the template key that the
        # serializer hides (#1015).
        return queryset.filter(
            Q(note__icontains=value)
            | Q(identifier__icontains=value)
            | Q(destination__icontains=value)
            | Q(previous_details__name__icontains=value)
            | Q(previous_details__description__icontains=value)
            | Q(new_details__name__icontains=value)
            | Q(new_details__description__icontains=value)
            | Q(performed_by__first_name__icontains=value)
            | Q(performed_by__last_name__icontains=value)
        )

    class Meta:
        model = models.ManagedProjectAuditEntry
        fields = []


class AllocationBlockFilter(django_filters.FilterSet):
    customer_uuid = core_filters.RelatedUUIDFilter(
        view_name="customer-detail", field_name="customer__uuid"
    )
    offering_uuid = core_filters.RelatedUUIDFilter(
        view_name="marketplace-provider-offering-detail", field_name="offering__uuid"
    )
    covers = django_filters.DateFilter(
        method="filter_covers",
        label="Blocks whose window holds this date (start inclusive, end exclusive).",
    )

    def filter_covers(self, queryset, name, value):
        return queryset.filter(start_date__lte=value, end_date__gt=value)

    class Meta:
        model = models.AllocationBlock
        fields = []
