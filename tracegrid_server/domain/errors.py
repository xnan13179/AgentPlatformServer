"""Errors deliberately safe to show to an authenticated operator."""


class RequestError(ValueError):
    def __init__(self, message, code='INVALID_REQUEST'):
        super().__init__(message)
        self.code = code
