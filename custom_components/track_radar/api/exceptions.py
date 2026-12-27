"""Exceptions raised by the API client.

Messages never contain credentials, tokens, names or full URLs, because Home
Assistant may write them to the log.
"""


class ApiError(Exception):
    """The API could not be reached or returned something unusable."""


class AuthError(ApiError):
    """The credentials were rejected."""


class NotFoundError(ApiError):
    """The requested resource does not exist."""


class RateLimitedError(ApiError):
    """A rate limit was hit and waiting inline would take too long."""

    def __init__(self, message: str, retry_after: float) -> None:
        """Store how long to wait."""
        super().__init__(message)
        self.retry_after = retry_after
