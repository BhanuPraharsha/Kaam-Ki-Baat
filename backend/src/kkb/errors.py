"""Errors whose message is written for the person who uploaded the chat."""


class JobError(ValueError):
    """The job cannot finish for a reason the user should see. `code` lets the page show it in Hindi too."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
