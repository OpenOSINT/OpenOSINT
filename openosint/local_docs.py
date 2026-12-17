"""The website's pages under /docs/ of the local server.

The pages are written for the root of openosint.tech, so their links start with "/". Here they live one
level down: root-relative links get the prefix while the file is served; the files stay as they are.
"""

from __future__ import annotations

import re
from pathlib import Path

from starlette.responses import PlainTextResponse, Response
from starlette.staticfiles import StaticFiles

PREFIX = "/docs"
NOT_INCLUDED = "The documentation pages are not part of this install. Read them at https://openosint.tech/docs/"

_ATTRIBUTE_RE = re.compile(r"""\b(href|src|poster|action|data-video-src)=(["'])/(?!/)""")
_SRCSET_RE = re.compile(r"""\bsrcset=(["'])(.*?)\1""", re.DOTALL)
_SRCSET_PATH_RE = re.compile(r"(^|,)(\s*)/(?!/)")
_PREFIXED_PATH = rf"\1\2{PREFIX}/"
_CSS_URL_RE = re.compile(r"""url\((["']?)/(?!/)""")
_META_REFRESH_RE = re.compile(r"""(;\s*url=)/(?!/)""", re.IGNORECASE)
_ASSET_STRING_RE = re.compile(r"""(["'`])/assets/""")
_REWRITTEN = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}


def localize(text: str, suffix: str) -> str:
    if suffix == ".js":
        return _ASSET_STRING_RE.sub(rf"\1{PREFIX}/assets/", text)
    text = _CSS_URL_RE.sub(rf"url(\1{PREFIX}/", text)
    if suffix == ".css":
        return text
    text = _ATTRIBUTE_RE.sub(rf"\1=\2{PREFIX}/", text)
    text = _META_REFRESH_RE.sub(rf"\1{PREFIX}/", text)
    return _SRCSET_RE.sub(lambda m: f"srcset={m[1]}{_SRCSET_PATH_RE.sub(_PREFIXED_PATH, m[2])}{m[1]}", text)


class LocalDocs(StaticFiles):
    def file_response(self, full_path, stat_result, scope, status_code: int = 200) -> Response:
        path = Path(full_path)
        if path.suffix not in _REWRITTEN:
            return super().file_response(full_path, stat_result, scope, status_code)
        text = localize(path.read_text(encoding="utf-8"), path.suffix)
        return Response(text, status_code=status_code, media_type=_REWRITTEN[path.suffix])


async def not_included(path: str = "") -> Response:
    return PlainTextResponse(NOT_INCLUDED, status_code=404)

