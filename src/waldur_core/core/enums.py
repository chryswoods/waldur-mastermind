from django.db import models

GENDER_CHOICES = [
    ("male", "Male"),
    ("female", "Female"),
    ("unknown", "Unknown"),
]


class CoreStates(models.IntegerChoices):
    CREATION_SCHEDULED = 5, "CREATION_SCHEDULED"
    CREATING = 6, "CREATING"
    UPDATE_SCHEDULED = 1, "UPDATE_SCHEDULED"
    UPDATING = 2, "UPDATING"
    DELETION_SCHEDULED = 7, "DELETION_SCHEDULED"
    DELETING = 8, "DELETING"
    OK = 3, "OK"
    ERRED = 4, "ERRED"


class ReviewStates:
    DRAFT = 1
    PENDING = 2
    APPROVED = 3
    REJECTED = 4
    CANCELED = 5

    CHOICES = (
        (DRAFT, "draft"),
        (PENDING, "pending"),
        (APPROVED, "approved"),
        (REJECTED, "rejected"),
        (CANCELED, "canceled"),
    )


class LoginFailureCode(models.TextChoices):
    """Why a SAML2 or OIDC sign-in failed, as the login-failed page is told.

    Ported from upstream (#1349). The backend redirects a failed browser
    sign-in to the frontend's ``login_failed/?code=<code>``. The code is the
    only thing the URL carries: the page shows its own text for each code, so
    nobody can make the portal show text of their choosing by crafting a link.
    Detail goes to the logs instead.

    An unknown or missing code must be shown as a generic failure. Codes are
    only ever added, never renamed (the same codes as upstream, so HomePort
    reads them alike).

    - ``saml2_denied``: the SAML2 identity provider denied the request.
    - ``saml2_invalid_response``: the SAML2 response could not be parsed or
      verified.
    - ``saml2_empty_response``: the SAML2 response could not be matched to a
      request (it parsed to nothing).
    - ``saml2_no_assertion``: the SAML2 response carried no assertion.
    - ``saml2_rejected``: the SAML2 attributes failed validation while the user
      was being signed in or created.
    - ``saml2_failed``: SAML2 authentication found or created no user.
    - ``oidc_invalid_state``: the OIDC sign-in expired or was already used.
    - ``oidc_blocked``: the user may not sign in through OIDC; the page shows
      the configured ``OIDC_BLOCKED_LOGIN_RESPONSE_MESSAGE``.
    - ``oidc_uninvited``: the user has no account and may not get one without
      an invitation; the page shows the configured
      ``OIDC_BLOCK_CREATION_OF_UNINVITED_USERS_RESPONSE_MESSAGE``.
    - ``oidc_email_missing``: account creation needs an email, and the
      identity provider sent none.
    - ``oidc_email_not_trusted``: the email the identity provider sent belongs
      to accounts whose users set it themselves, so it cannot sign them in.
      (Not sent by this fork yet; listed so the codes match upstream's.)
    """

    SAML2_DENIED = "saml2_denied"
    SAML2_INVALID_RESPONSE = "saml2_invalid_response"
    SAML2_EMPTY_RESPONSE = "saml2_empty_response"
    SAML2_NO_ASSERTION = "saml2_no_assertion"
    SAML2_REJECTED = "saml2_rejected"
    SAML2_FAILED = "saml2_failed"
    OIDC_INVALID_STATE = "oidc_invalid_state"
    OIDC_BLOCKED = "oidc_blocked"
    OIDC_UNINVITED = "oidc_uninvited"
    OIDC_EMAIL_MISSING = "oidc_email_missing"
    OIDC_EMAIL_NOT_TRUSTED = "oidc_email_not_trusted"


class LogoutFailureCode(models.TextChoices):
    """Why a SAML2 logout failed, as the logout-failed page is told.

    Ported from upstream (#1350). The backend redirects to the frontend's
    ``logout_failed/?code=<code>``, and the page shows its own text for each
    code, for the same reason as ``LoginFailureCode``. Detail goes to the
    logs. An unknown or missing code must be shown as a generic failure.

    - ``saml2_logout_failed``: the logout could not be started.
    - ``saml2_not_logged_in``: the session is not signed in to any identity
      provider that the logout could be sent to.
    - ``saml2_logout_wrong_session``: an identity provider asked to log out a
      session other than this one, so the request was not answered.
    - ``saml2_logout_invalid``: the logout message could not be processed.
    """

    SAML2_LOGOUT_FAILED = "saml2_logout_failed"
    SAML2_NOT_LOGGED_IN = "saml2_not_logged_in"
    SAML2_LOGOUT_WRONG_SESSION = "saml2_logout_wrong_session"
    SAML2_LOGOUT_INVALID = "saml2_logout_invalid"
