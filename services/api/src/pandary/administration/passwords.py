"""Bounded secret input for local administration, without command-line passwords."""

import getpass
import sys
import warnings

from pandary.identity.models import IdentityManagementError, validate_password


def read_password(*, from_stdin: bool) -> str:
    if from_stdin:
        value = sys.stdin.read(1027)
        # Remove one optional transport line terminator; preserve password spaces.
        if value.endswith("\n"):
            value = value[:-1]
            if value.endswith("\r"):
                value = value[:-1]
        if "\n" in value or "\r" in value:
            raise IdentityManagementError("invalid", "Provide exactly one password line on stdin")
    else:
        if not sys.stdin.isatty():
            raise IdentityManagementError(
                "invalid", "A terminal is required for the hidden prompt; use --password-stdin"
            )
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                value = getpass.getpass("Temporary password: ")
                confirmation = getpass.getpass("Confirm temporary password: ")
            except getpass.GetPassWarning as error:
                raise IdentityManagementError(
                    "invalid", "A hidden password prompt is unavailable; use --password-stdin"
                ) from error
        if value != confirmation:
            raise IdentityManagementError("invalid", "Passwords do not match")
    validate_password(value)
    return value
