from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlparse


_PATH_ID_RE = re.compile(r"/(?:drive/)?(?:folders|d)/([^/?#]+)")


def extract_drive_id(value: str) -> str:
    """Accept a Drive ID or common Google Drive/Docs URL and return the ID."""
    raw = value.strip()
    if not raw:
        raise ValueError("Drive ID cannot be empty")
    if raw == "root":
        return raw

    parsed = urlparse(raw)
    if parsed.scheme and parsed.netloc:
        match = _PATH_ID_RE.search(parsed.path)
        if match:
            return unquote(match.group(1))

        query_id = parse_qs(parsed.query).get("id")
        if query_id and query_id[0]:
            return query_id[0]

        raise ValueError(f"Could not find a Drive file or folder ID in URL: {value}")

    return raw
