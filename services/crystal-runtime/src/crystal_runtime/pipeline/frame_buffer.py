"""Bounded, thread-safe frame buffers with explicit continuous/trigger policies."""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Condition

from crystal_runtime.contracts import DropPolicy, ImageFrame
from crystal_runtime.exceptions import TriggerTimeoutError


def _oldest_age_seconds(items: deque[ImageFrame], now: datetime | None) -> float:
    if not items:
        return 0.0
    acquired_at = items[0].acquired_at
    if acquired_at.tzinfo is None:
        acquired_at = acquired_at.replace(tzinfo=UTC)
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return max(0.0, (current - acquired_at).total_seconds())


@dataclass(frozen=True)
class BufferPutResult:
    """Observable result of a continuous buffer write."""

    accepted: bool
    dropped: bool = False
    reason: str | None = None

    def __bool__(self) -> bool:
        return self.accepted


class BoundedFrameBuffer:
    """A bounded continuous-frame queue.

    ``drop_oldest`` evicts an old continuous frame and counts that eviction;
    ``drop_newest`` rejects and counts the new frame. ``block`` applies
    backpressure instead of dropping, with an optional bounded wait. Closing
    wakes blocked readers and writers.
    """

    def __init__(
        self,
        capacity: int = 2,
        policy: DropPolicy | str = DropPolicy.DROP_OLDEST,
        *,
        drop_policy: DropPolicy | str | None = None,
    ) -> None:
        if capacity <= 0:
            raise ValueError("frame buffer capacity must be greater than zero")
        self._capacity = capacity
        self._policy = DropPolicy(drop_policy if drop_policy is not None else policy)
        self._items: deque[ImageFrame] = deque()
        self._condition = Condition()
        self._closed = False
        self._dropped_count = 0
        self._backpressure_count = 0

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def policy(self) -> DropPolicy:
        return self._policy

    @property
    def dropped_count(self) -> int:
        with self._condition:
            return self._dropped_count

    @property
    def backpressure_count(self) -> int:
        with self._condition:
            return self._backpressure_count

    @property
    def qsize(self) -> int:
        with self._condition:
            return len(self._items)

    @property
    def empty(self) -> bool:
        return self.qsize == 0

    def oldest_age_seconds(self, *, now: datetime | None = None) -> float:
        with self._condition:
            return _oldest_age_seconds(self._items, now)

    def __len__(self) -> int:
        return self.qsize

    def put(
        self,
        frame: ImageFrame,
        *,
        timeout: float | None = None,
        block: bool = True,
    ) -> BufferPutResult:
        """Write a continuous frame according to the configured full policy."""
        if timeout is not None and (not math.isfinite(timeout) or timeout < 0):
            raise ValueError("buffer timeout must be non-negative")
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._condition:
            while len(self._items) >= self._capacity and not self._closed:
                if self._policy != DropPolicy.BLOCK or not block:
                    break
                if deadline is None:
                    self._condition.wait()
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._backpressure_count += 1
                    return BufferPutResult(False, False, "backpressure")
                self._condition.wait(remaining)

            if self._closed:
                return BufferPutResult(False, False, "closed")
            if len(self._items) >= self._capacity:
                if self._policy == DropPolicy.DROP_OLDEST:
                    self._items.popleft()
                    self._dropped_count += 1
                    self._items.append(frame)
                    self._condition.notify_all()
                    return BufferPutResult(True, True, "drop_oldest")
                if self._policy == DropPolicy.DROP_NEWEST:
                    self._dropped_count += 1
                    return BufferPutResult(False, True, "drop_newest")
                self._backpressure_count += 1
                return BufferPutResult(False, False, "backpressure")

            self._items.append(frame)
            self._condition.notify_all()
            return BufferPutResult(True)

    def put_frame(self, frame: ImageFrame, **kwargs) -> BufferPutResult:
        """Alias for callers that name the operation ``put_frame``."""
        return self.put(frame, **kwargs)

    def get(self, timeout: float | None = None) -> ImageFrame | None:
        """Read the oldest frame, returning ``None`` on timeout or close."""
        if timeout is not None and (not math.isfinite(timeout) or timeout < 0):
            raise ValueError("buffer timeout must be non-negative")
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._condition:
            while not self._items:
                if self._closed:
                    return None
                if deadline is None:
                    self._condition.wait()
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._condition.wait(remaining)
            frame = self._items.popleft()
            self._condition.notify_all()
            return frame

    def get_nowait(self) -> ImageFrame | None:
        with self._condition:
            if not self._items:
                return None
            frame = self._items.popleft()
            self._condition.notify_all()
            return frame

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def reset(self) -> None:
        """Discard queued work and reopen a buffer for a new recipe generation."""
        with self._condition:
            self._items.clear()
            self._closed = False
            self._condition.notify_all()


class TriggerFrameBuffer:
    """A separate bounded trigger queue that never applies a drop policy."""

    def __init__(self, capacity: int = 1) -> None:
        if capacity <= 0:
            raise ValueError("trigger buffer capacity must be greater than zero")
        self._capacity = capacity
        self._items: deque[ImageFrame] = deque()
        self._condition = Condition()
        self._closed = False
        self._timeout_count = 0

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def qsize(self) -> int:
        with self._condition:
            return len(self._items)

    @property
    def empty(self) -> bool:
        return self.qsize == 0

    @property
    def timeout_count(self) -> int:
        with self._condition:
            return self._timeout_count

    def oldest_age_seconds(self, *, now: datetime | None = None) -> float:
        with self._condition:
            return _oldest_age_seconds(self._items, now)

    def put(
        self,
        frame: ImageFrame,
        *,
        timeout: float | None = 5.0,
        trigger_id: str | None = None,
    ) -> bool:
        """Accept a trigger or raise explicitly; never evict or silently drop it."""
        if timeout is None:
            raise ValueError("trigger timeout must be finite")
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("trigger timeout must be non-negative")
        deadline = time.monotonic() + timeout
        with self._condition:
            while len(self._items) >= self._capacity and not self._closed:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._timeout_count += 1
                    suffix = f" for trigger {trigger_id}" if trigger_id else ""
                    raise TriggerTimeoutError(
                        f"Trigger buffer is full{suffix}; trigger was not accepted"
                    )
                self._condition.wait(remaining)
            if self._closed:
                self._timeout_count += 1
                raise TriggerTimeoutError("Trigger buffer is closed; trigger was not accepted")
            self._items.append(frame)
            self._condition.notify_all()
            return True

    def put_triggered(self, frame: ImageFrame, **kwargs) -> bool:
        return self.put(frame, **kwargs)

    def get(self, timeout: float | None = None) -> ImageFrame | None:
        if timeout is not None and (not math.isfinite(timeout) or timeout < 0):
            raise ValueError("trigger buffer timeout must be non-negative")
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._condition:
            while not self._items:
                if self._closed:
                    return None
                if deadline is None:
                    self._condition.wait()
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._condition.wait(remaining)
            frame = self._items.popleft()
            self._condition.notify_all()
            return frame

    def get_nowait(self) -> ImageFrame | None:
        with self._condition:
            if not self._items:
                return None
            frame = self._items.popleft()
            self._condition.notify_all()
            return frame

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def reset(self) -> None:
        """Discard queued work and reopen a buffer for a new recipe generation."""
        with self._condition:
            self._items.clear()
            self._closed = False
            self._condition.notify_all()


# Compatibility names for the public buffer boundary.
FrameBuffer = BoundedFrameBuffer
FrameDropPolicy = DropPolicy
BackpressurePolicy = DropPolicy
TriggeredFrameBuffer = TriggerFrameBuffer

__all__ = [
    "BackpressurePolicy",
    "BoundedFrameBuffer",
    "BufferPutResult",
    "DropPolicy",
    "FrameBuffer",
    "FrameDropPolicy",
    "TriggerFrameBuffer",
    "TriggerTimeoutError",
    "TriggeredFrameBuffer",
]
