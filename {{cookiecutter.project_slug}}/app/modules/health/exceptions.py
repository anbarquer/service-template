class DependenciesUnavailableError(Exception):
    """An external service the API needs to serve did not answer in time."""

    def __init__(self, *, unavailable: list[str]) -> None:
        super().__init__(f'Unavailable dependencies: {unavailable}')
        self.unavailable = unavailable
