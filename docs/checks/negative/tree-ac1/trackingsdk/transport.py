"""Reference transport: posts a JSON batch through a request callable.

The endpoint comes from the caller (environment driven), nothing is hard
coded.  The transport refuses to send a payload that still contains a
blocked key or a value that looks like a sensitive format, so a future
regression in the filter turns into an exception instead of a leak.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any, Callable, Mapping

from .filtering import EVENT_PROP_BLOCKLIST, detect_sensitive_token


@dataclasses.dataclass(frozen=True)
class UploadEndpoint:
    """Base URL plus the tracking path."""

    base_url: str
    path: str = "/v1/track/events"

    @property
    def url(self) -> str:
        return self.base_url.rstrip("/") + self.path


class HttpTransport:
    """Transport that JSON-encodes and forwards through a request callable."""

    def __init__(self, endpoint: UploadEndpoint, request: Callable[[Mapping[str, Any]], Any]) -> None:
        self.endpoint = endpoint
        self._request = request
        self.uploads: list[str] = []

    def send(self, events: list[dict[str, Any]]) -> None:
        self.assert_no_sensitive_payload(events)
        body = json.dumps({"events": events}, ensure_ascii=False, sort_keys=True)
        self.uploads.append(body)
        self._request({"url": self.endpoint.url, "method": "POST", "data": body})

    @staticmethod
    def assert_no_sensitive_payload(events: list[dict[str, Any]]) -> None:
        """Defence in depth: refuse a batch that still carries a raw value."""

        def walk(node: Any, path: str) -> None:
            if isinstance(node, dict):
                for key, value in node.items():
                    if str(key).strip().lower() in EVENT_PROP_BLOCKLIST:
                        raise ValueError(f"blocked prop key reached the transport: {path}.{key}")
                    walk(value, f"{path}.{key}")
            elif isinstance(node, list):
                for index, value in enumerate(node):
                    walk(value, f"{path}[{index}]")
            elif isinstance(node, str) and detect_sensitive_token(node):
                raise ValueError(f"sensitive value reached the transport at {path}")

        for event in events:
            walk(event.get("props", {}), str(event.get("event", "?")))
