from rest_framework import status
from rest_framework.exceptions import APIException


class OAuthException(APIException):
    status_code = status.HTTP_401_UNAUTHORIZED

    def __init__(self, provider, error_message, error_description=None, code=None):
        # A LoginFailureCode: the OIDC complete view sends the browser to the
        # login-failed page with it (the page shows its own text for the code)
        # instead of returning a JSON response. The message stays server-side.
        self.code = code
        self.user_message = error_message
        if error_description:
            self.user_message = f"{error_message} ({error_description})"
        self.message = f"{provider} error: {self.user_message}"
        super().__init__(detail=self.message)

    def __str__(self):
        return self.message
