"""Tracking SDK: queue, filter, then upload.

Upload order is fixed and is the privacy guarantee this SDK exists for:

    enqueue(event) -> [queue] -> flush() -> filter_event() -> transport.send()

The transport only ever receives the dict returned by filter_event(), so no
raw props value can reach the network layer.  Contact scoped fields are not
props at all: the contact id travels in one dedicated envelope field, which the
deletion job can null out later, instead of inside free-form props.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Mapping, Protocol

from .events import require_known_event
from .filtering import EVENT_PROP_BLOCKLIST, filter_event

#: Stripped from the object handed to the transport (local bookkeeping only).
_PRIVATE_FIELDS = ("_mask_hits",)


class Transport(Protocol):
    """Anything with send(events); the network sink lives here."""

    def send(self, events: list[dict[str, Any]]) -> Any:
        """Upload one batch of already filtered events."""


def new_anon_track_id() -> str:
    """A random per-install anonymous id; never derived from a device.

    The value is a v4 UUID generated locally, so two installs cannot be
    correlated by hardware, and resetting the SDK store resets the id.
    """
    return str(uuid.uuid4())


class TrackSdk:
    """Client-side event buffer with mandatory pre-upload filtering."""

    def __init__(
        self,
        transport: Transport,
        anon_id: str | None = None,
        contact_id: str | None = None,
    ) -> None:
        self._transport = transport
        self._queue: list[dict[str, Any]] = []
        self.anon_id = anon_id or new_anon_track_id()
        self.contact_id = contact_id
        self.sent_batches: list[list[dict[str, Any]]] = []
        self.mask_hit_total = 0

    def track(self, event_code: str, props: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Queue one event and return the internal record.

        Unknown event names raise ValueError so the catalogue stays closed.
        Blocked props keys are dropped here, before the value filter runs.
        """
        meta = require_known_event(event_code)
        clean_props = {
            k: v
            for k, v in (props or {}).items()
            if str(k).strip().lower() not in EVENT_PROP_BLOCKLIST
        }
        record = {
            "event_id": str(uuid.uuid4()),
            "event": meta.client_event,
            "occurred_at": int(time.time() * 1000),
            "anon_track_id": self.anon_id,
            "contact_id": (
                str(self.contact_id) if (self.contact_id and meta.identity_bound) else None
            ),
            "props": clean_props,
        }
        self._queue.append(record)
        return record

    @property
    def pending(self) -> int:
        return len(self._queue)

    def flush(self) -> int:
        """Filter everything queued, hand it to the transport, return the count.

        The transport receives freshly built dicts: mutating what was uploaded
        cannot change the SDK buffer or a later batch.
        """
        if not self._queue:
            return 0
        batch: list[dict[str, Any]] = []
        for raw in self._queue:
            filtered = filter_event(raw)
            self.mask_hit_total += len(filtered.get("_mask_hits", []))
            for field in _PRIVATE_FIELDS:
                filtered.pop(field, None)
            batch.append(filtered)
        self._queue = []
        self._transport.send(batch)
        self.sent_batches.append(batch)
        return len(batch)
