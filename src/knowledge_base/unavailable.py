"""The one error every use case shares."""


class UnavailableError(Exception):
    """Something this service needs does not answer now; trying later may work."""
