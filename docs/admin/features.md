# Features

## customer.payments_for_staff_only

Make payments menu visible for staff users only.

## customer.show_banking_data

Display banking related data under customer profile.

## customer.show_domain

Allows to hide domain field in organization detail.

## customer.show_onboarding

Enable onboarding functionality.

## customer.show_openportal_accounting_only

Show only OpenPortal award accounting for this organization, hiding the marketplace usage, limit and credit widgets that describe a different accounting model.

## customer.show_openportal_remote_projects

Allows to show OpenPortal Remote Projects (remotes) in an organization.

## customer.show_organisation_reporting

Show the Reporting menu with organisation-scoped reports to organisation owners.

## customer.show_permission_reviews

Allows to show permission reviews tab and popups for organisations.

## customer.show_project_digest

Enable display of project digest configuration in organization settings.

## dashboard.spend_forecast

Show credit burn-down with a projected exhaustion date on the project dashboard.

## dashboard.usage_include_terminated

Let usage charts include terminated resources: an organization dashboard switch, and a removed project's own usage. While off, the usage endpoints ignore include_terminated.

## dashboard.usage_limit_horizon

Show a saturation bar per offering component against a timeline, with the current date and the next limit reset marked.

## dashboard.usage_per_offering_bars

Show usage against the remaining cap as one stacked bar per offering.

## dashboard.usage_period_over_period

Show usage for the current period overlaid on the previous one, per offering component.

## dashboard.usage_treemap

Show usage as a treemap of offering, billing type and component.

## deployment.application_portal_only

Configure Waldur to function as an application and awards portal only.

## deployment.enable_cookie_notice

Enable cookie notice in marketplace.

## deployment.enable_disclaimer_area

Enable disclaimer area below the footer.

## deployment.make_slugs_immutable

Make slugs immutable, i.e. disallow direct changes to slugs after they have been set. Note that slugs may still be changed indirectly.

## deployment.send_metrics

Send telemetry metrics.

## invitations.civil_number_required

Make civil number field mandatory in invitation creation form.

## invitations.conceal_civil_number

Conceal civil number in invitation creation dialog.

## invitations.show_course_accounts

Show course accounts of the scopes.

## invitations.show_service_accounts

Show service accounts of the scopes.

## marketplace.allow_display_of_images_in_markdown

Allow display of images in markdown format.

## marketplace.call_only

List calls that are run outside Waldur: each call links to an external URL where applications are made, and rounds, proposals and reviews are hidden.

## marketplace.catalogue_only

Run the marketplace as a catalogue: offerings can be browsed but not ordered, order lists and pricing are hidden, and anonymous visitors land on the marketplace instead of the login page.

## marketplace.conceal_audit_log_from_end_users

Hide audit log tab from non-staff and non-support users.

## marketplace.conceal_offering_pricing_tab_in_public_view

Conceal offering pricing tab in the offering's public view.

## marketplace.conceal_pending_consumer_orders

Hide pending consumer orders section from the pending confirmations drawer.

## marketplace.conceal_pending_provider_orders

Hide pending provider orders section from the pending confirmations drawer.

## marketplace.conceal_prices

Do not render prices in order details.

## marketplace.conceal_resource_metadata

Conceal resource metadata from non-staff users in resource detail view.

## marketplace.display_offering_partitions

Enable display of offering partitions in UI.

## marketplace.display_software_catalog

Enable display of software catalog in UI.

## marketplace.display_user_tos

Enable display of user terms of service in UI.

## marketplace.hide_marketplace_from_end_users

Hide marketplace functionality from end users but allow staff access.

## marketplace.hide_organization_information_from_project_members

Hide organization information from project-level users. Organization owners, managers, and staff retain full access.

## marketplace.import_resources

Allow to import resources from service provider to project.

## marketplace.lexis_links

Enabled LEXIS link integrations for offerings.

## marketplace.realtime_updates

Enable push-driven UI updates over the event-consumer WebSocket (experimental). When disabled, the UI relies on polling and manual refresh as before. Requires RabbitMQ web-STOMP to be reachable at /rmqws-stomp on the API host.

## marketplace.show_call_management_functionality

Show call management: the call-managing organization's workspace, providers' requests for offerings, and proposal reports. Independent of SERVICE_ACCESS_MODE, which governs how applicants reach services.

## marketplace.show_experimental_ui_components

Enabled display of experimental or mocked components in marketplace.

## marketplace.show_managed_projects

Allows to show managed (openportal) remote projects in organization.

## marketplace.show_openstack_duplicate_offerings

Show the staff diagnostics page listing tenants with duplicate per-tenant OpenStack offerings.

## marketplace.show_posix_id_pools

Render POSIX ID pool management UI for service providers.

## marketplace.show_provider_accounts

Render service provider account management UI: provider accounts, username conflicts, the shared GLAuth directory and provider account settings.

## marketplace.show_resource_end_date

Show resource end date as a non optional column in resources list.

## openstack.hide_volume_type_selector

Allow to hide OpenStack volume type selector when instance or volume is provisioned.

## openstack.show_migrations

Show OpenStack tenant migrations action and tab

## project.allow_end_date_change_requests

Allow project members who cannot change a project's end date to request a change for its organisation owners to approve. Off: new requests are refused and HomePort does not offer them; requests made already can still be approved, rejected or cancelled.

## project.enforce_allowed_domains

Enforce allowed-domain restrictions from OpenPortal AwardDetails when adding or inviting users to a project.

## project.estimated_cost

Render estimated cost column in projects list.

## project.mandatory_start_date

Make the project start date mandatory.

## project.oecd_fos_2007_code

Enable OECD code.

## project.science_domain

Enable science domain/sub-domain selection for projects.

## project.show_credit_in_create_dialog

Show credit field in project create dialog.

## project.show_custom_metrics

Show custom metrics: the project Metrics tab and the offering metrics a provider adopts.

## project.show_description_in_create_dialog

Show description field in project create dialog.

## project.show_end_date_in_create_dialog

Show end date field in project create dialog.

## project.show_image_in_create_dialog

Show image field in project create dialog.

## project.show_industry_flag

Show industry flag.

## project.show_kind_in_create_dialog

Show kind field in project create dialog.

## project.show_matrix_chat

Render the project Matrix chat UI. Backend access is gated separately on the MATRIX_ENABLED Constance setting.

## project.show_openportal_accounting_pages

Show OpenPortal accounting pages to users in the project workspace.

## project.show_permission_reviews

Allows to show permission reviews tab and popups for projects.

## project.show_start_date_in_create_dialog

Show start date field in project create dialog.

## project.show_type_in_create_dialog

Show type field in project create dialog.

## proposal.auto_assign_award_id

Give each new proposal an award ID (for example 0261-4064-4676-1) as its slug, and carry it onto the project created when the proposal is accepted. Only takes effect together with application_portal_only, which stops the OpenPortal shortname from overwriting the project slug.

## proposal.formbricks_forms

Let calls take applications through Formbricks surveys (fork-only). Shows the Formbricks settings, form flows and each call's flow choice; applying also needs the Formbricks connection configured and enabled.

## rancher.apps

Render Rancher apps as a separate tab in resource details page.

## rancher.volume_mount_point

Allow to select mount point for data volume when Rancher cluster is provisioned.

## reseller.affiliates

Show affiliate program menus and pages. Backend enforcement is controlled separately by the AFFILIATES_ENABLED Constance setting.

## reseller.arrow

Enable Arrow integration menu in administration.

## sram.integration

Render the SRAM integration administration page and SRAM markers in team lists. Backend access is gated separately on the SRAM_INTEGRATION_ENABLED Constance setting.

## support.conceal_change_request

Conceal "Change request" from a selection of issue types for non-staff/non-support users.

## support.enable_llm_assistant

Enable AI Assistant

## support.pricelist

Render marketplace plan components pricelist in support workspace.

## support.vm_type_overview

Enable VM type overview in support workspace.

## user.allow_user_creation

Allow users to create new user accounts when adding team members to projects and proposals. An account created by adding a proposal team member by email takes the email as its username.

## user.conceal_api_token

Hide API token management tab from non-staff and non-support users.

## user.conceal_permission_requests

Hide permission requests tab from non-staff and non-support users.

## user.conceal_remote_accounts

Hide remote accounts tab from non-staff and non-support users.

## user.credentials

Enable credentials management (SSH keys, API tokens, etc.) in user workspace.

## user.disable_long_tokens

Disallow non-staff/support users from creating API tokens with unlimited or long expiration times (more than an hour).

## user.disable_user_termination

Disable user termination in user workspace.

## user.minimal_user_profile

Show and allow editing of minimal set of user profile fields (e.g. just name and email).

## user.notifications

Enable email and webhook notifications management in user workspace.

## user.pending_user_actions

Show pending user actions.

## user.permission_requests

Enable permission requests management in user workspace.

## user.preferred_language

Render preferred language column in users list.

## user.show_data_access

Enable Data Access tab showing who can access user profile data.

## user.show_identity_bridge

Show identity bridge information in user profiles and admin views.

## user.show_openportal_identifier

Identify users by their OpenPortal username: show it in place of the username in user lists, show it on the user profile, and let a user choose it once if it has not been set.

## user.show_slug

Enable display of slug field in user summary.

## user.show_slug_as_id

Show the user slug as an identifier on the dashboard and all user lists.

## user.show_username

Enable display of username field in user tables.

## user.ssh_keys

Enable SSH keys management in user workspace.
