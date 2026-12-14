"""Domain errors safe to display in the upload interface."""


class DocumentError(ValueError):
    """A document could not be accepted or previewed."""
