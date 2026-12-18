"""Hides the user name and password of URLs (``http://user:password@host``) in the log.

Libraries log the full address of a request, and an exception can quote it, so this works on the finished line.
To show an address from the settings, use ``model_errors.safe_url``.
"""

from __future__ import annotations

import logging
import re

# The last "@" before the path ends the login, so a password with an unescaped "@" is hidden whole.
_LOGIN_RE = re.compile(r"""(?<=://)[^/?#\s"<>]+@""")


def hide(text: str) -> str:
    return _LOGIN_RE.sub("***@", text)


class _Formatter(logging.Formatter):
    def __init__(self, inner: logging.Formatter) -> None:
        super().__init__()
        self._inner = inner

    def format(self, record: logging.LogRecord) -> str:
        return hide(self._inner.format(record))


def hide_in_logs(*names: str) -> None:
    """For the handlers of the root logger and of the loggers *names*. Call it after they are set up."""
    for logger in (logging.getLogger(), *map(logging.getLogger, names)):
        for handler in logger.handlers:
            if not isinstance(handler.formatter, _Formatter):
                handler.setFormatter(_Formatter(handler.formatter or logging.Formatter()))
