"""Errors that Komşu shows to the user as one clear line."""


class KomsuError(Exception):
    """Base class: the CLI prints the message, never a traceback."""


class DataError(KomsuError):
    """A data file is missing, damaged or does not have the columns we need."""


class InputError(KomsuError):
    """The user typed something we cannot use."""
