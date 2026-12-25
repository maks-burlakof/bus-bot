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


class AtlasError(DomainError):
    pass


class AtlasAuthError(AtlasError):
    pass


class AtlasRateLimitError(AtlasError):
    def __init__(self, seconds: int) -> None:
        self.seconds = seconds
        super().__init__(f"Atlasbus rate limit: retry after {seconds}s")


class AtlasSessionExpiredError(AtlasError):
    pass


class AtlasNotLinkedError(AtlasError):
    pass


class AtlasSeatTakenError(AtlasError):
    pass


class AutoBookError(DomainError):
    pass


class AutoBookNotAllowedError(AutoBookError):
    pass


class AutoBookLimitError(AutoBookError):
    pass
