"""The HTTP transport seam behind the real model providers.

A provider's ``complete`` needs exactly one thing from the network:
POST this JSON object there, with these headers, and hand back the
parsed JSON reply. That seam is a plain callable so tests can inject
a recording stub and exercise the providers end to end — request
shape, response parsing, error mapping — without any server existing
at all. The default implementation is stdlib ``urllib``; the project
takes no third-party HTTP dependency for two endpoints.

A transport raises :class:`RuntimeError` on any failure — unreachable
host, HTTP error, undecodable body, a body that is not a JSON object.
Providers let it propagate: a model that cannot be reached is a model
failure, and the loop records it as one rather than guessing.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping

Transport = Callable[[str, Mapping[str, object], Mapping[str, str]], Mapping[str, object]]
"""POST a JSON payload to a URL and return the parsed JSON reply."""


def urllib_transport(
    url: str,
    payload: Mapping[str, object],
    headers: Mapping[str, str],
    *,
    timeout: float = 120.0,
) -> Mapping[str, object]:
    """POST ``payload`` as JSON to ``url`` via stdlib ``urllib``.

    Returns the reply parsed as a JSON object. Raises
    :class:`RuntimeError` — with the underlying error chained — on a
    transport failure, an HTTP error status, or a reply body that is
    not a JSON object.
    """
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", **dict(headers)},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"POST {url} failed: {exc}") from exc
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"POST {url} returned an undecodable body: {exc}") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError(f"POST {url} returned a non-object JSON body: {parsed!r}")
    return parsed
