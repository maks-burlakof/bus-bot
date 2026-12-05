class DomainError(Exception):
    pass


class InvalidInputError(DomainError):
    pass


class UserNotFoundError(DomainError):
    pass


class InviteCodeInvalidError(DomainError):
    pass


class ProviderError(DomainError):
    pass


class ProviderUnavailableError(ProviderError):
    pass


class InvalidRideDataError(ProviderError):
    pass
