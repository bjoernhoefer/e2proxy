"""Bounded one-to-many fan-out for live transport streams."""
import collections
import threading
import time

from e2proxy.logs import log


class SharedStreamError(Exception):
    def __init__(self, message, status=None, cause=None):
        super().__init__(message)
        self.status = status
        self.cause = cause


_END = object()
_DROP = object()
MAX_HUBS = 16
MAX_SUBSCRIBERS = 64
# Bounded by bytes, not chunks: socket reads return a few KB at a time, so a
# chunk-count limit dropped clients after a stall of a few hundred milliseconds.
SUBSCRIBER_MAX_BYTES = 8 * 1024 * 1024
MAX_QUEUED_BYTES = 32 * 1024 * 1024
STARTUP_TIMEOUT = 15
# IPTV providers often send their timeshift buffer at once (measured: ~26 MiB in
# 2.5 s). A client behind a slower link (WireGuard) skips that backlog during
# the first seconds instead of being dropped; later lag still drops it.
BURST_GRACE_SECONDS = 20
MAX_BURST_SKIPS = 8
TS_PACKET = 188
_hubs = {}
_hubs_lock = threading.Lock()
_queued_bytes = 0


def _release(size):
    global _queued_bytes
    if size:
        with _hubs_lock:
            _queued_bytes = max(0, _queued_bytes - size)


class _Inbox:
    """Per-client queue; a client that falls too far behind is dropped whole."""

    def __init__(self):
        self.items = collections.deque()
        self.size = 0
        self.cond = threading.Condition()
        self.final = False
        self.created = time.monotonic()
        self.skips = 0
        self.skipped_bytes = 0
        self.resync = False

    def _reserve(self, value):
        global _queued_bytes
        with _hubs_lock:
            fits = (self.size + len(value) <= SUBSCRIBER_MAX_BYTES and
                    _queued_bytes + len(value) <= MAX_QUEUED_BYTES)
            if fits:
                _queued_bytes += len(value)
        return fits

    def _skip_backlog(self):
        if (self.skips >= MAX_BURST_SKIPS or
                time.monotonic() - self.created > BURST_GRACE_SECONDS):
            return False
        self.skips += 1
        self.skipped_bytes += self.size
        self._discard()
        self.resync = True
        return True

    def put(self, value):
        with self.cond:
            if self.final:
                return
            if value is _END:
                self.items.append(_END)
                self.final = True
            else:
                fits = self._reserve(value)
                if not fits and self._skip_backlog():
                    fits = self._reserve(value)
                if fits:
                    self.items.append(value)
                    self.size += len(value)
                else:
                    self._discard()
                    self.items.append(_DROP)
                    self.final = True
            self.cond.notify()

    def get(self):
        with self.cond:
            while True:
                while not self.items:
                    self.cond.wait()
                item = self.items.popleft()
                if not isinstance(item, bytes):
                    return item
                self.size -= len(item)
                _release(len(item))
                if not self.resync:
                    return item
                start = _ts_sync(item)
                if start is None:
                    continue
                self.resync = False
                if start < len(item):
                    return item[start:]

    def close(self):
        with self.cond:
            self._discard()
            self.items.append(_END)  # wakes a reader blocked in get() (e.g. transcoder feed)
            self.final = True
            self.cond.notify_all()

    def _discard(self):
        self.items.clear()
        _release(self.size)
        self.size = 0


def _ts_sync(chunk):
    """Offset of the first packet start confirmed by the following sync bytes."""
    for start in range(min(TS_PACKET, len(chunk))):
        if all(chunk[pos] == 0x47
               for pos in range(start, min(len(chunk), start + 3 * TS_PACKET), TS_PACKET)):
            return start
    return None


class Subscription:
    def __init__(self, hub, inbox):
        self.hub = hub
        self.inbox = inbox
        self.content_type = hub.content_type
        self.closed = False

    def __iter__(self):
        return self

    def __next__(self):
        item = self.inbox.get()
        if item is _DROP:
            raise SharedStreamError("Stream client fell behind")
        if item is _END:
            raise StopIteration
        return item

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.inbox.skipped_bytes:
            log.info("Shared stream %s: slow client skipped %d KiB of the start burst",
                     self.hub.key[:40], self.inbox.skipped_bytes // 1024,
                     extra={"component": "iptv" if self.hub.key.startswith("iptv")
                                    else "sat"})
        self.inbox.close()
        self.hub.unsubscribe(self.inbox)


class _Hub:
    def __init__(self, key, opener):
        self.key = key
        self.opener = opener
        self.subscribers = set()
        self.content_type = "video/mp2t"
        self.source = None
        self.error = None
        self.ready = threading.Event()
        self.started = False
        self.ended = False
        self.cancelled = False
        self.lock = threading.Lock()

    def subscribe(self):
        inbox = _Inbox()
        with self.lock:
            if self.ended:
                raise SharedStreamError("Shared stream has ended")
            with _hubs_lock:
                subscribers = sum(len(hub.subscribers) for hub in _hubs.values())
                if subscribers >= MAX_SUBSCRIBERS:
                    raise SharedStreamError("Too many shared stream clients", status=503)
            self.subscribers.add(inbox)
            if not self.started:
                self.started = True
                threading.Thread(target=self._run, daemon=True,
                                 name=f"shared-stream-{self.key[:24]}").start()
        if not self.ready.wait(STARTUP_TIMEOUT):
            inbox.close()
            self.unsubscribe(inbox)
            raise SharedStreamError("Upstream stream timed out", status=503)
        if self.error:
            inbox.close()
            self.unsubscribe(inbox)
            status = getattr(self.error, "status", None)
            raise SharedStreamError(str(self.error), status=status, cause=self.error)
        return Subscription(self, inbox)

    def unsubscribe(self, inbox):
        with self.lock:
            self.subscribers.discard(inbox)
            empty = not self.subscribers
            if empty and self.source is None:
                self.cancelled = True
            source = self.source if empty and not self.ended else None
        if source is not None:
            try:
                source.close()
            except (OSError, ValueError):
                pass
        if empty:
            _remove_hub(self)

    def _broadcast(self, value):
        with self.lock:
            subscribers = list(self.subscribers)
        for inbox in subscribers:
            inbox.put(value)

    def _run(self):
        try:
            source = self.opener()
            with self.lock:
                if self.cancelled or not self.subscribers:
                    try:
                        source.close()
                    except (OSError, ValueError):
                        pass
                    self.ended = True
                    return
                self.source = source
            headers = getattr(self.source, "headers", None)
            if headers:
                self.content_type = headers.get("Content-Type", self.content_type)
            self.ready.set()
            while True:
                chunk = self.source.read(64 * 1024)
                if not chunk:
                    break
                self._broadcast(chunk)
        except Exception as exc:
            self.error = exc
            with self.lock:
                orphaned = not self.subscribers
            if not orphaned:
                log.warning("Shared stream %s failed: %s", self.key,
                            type(exc).__name__, extra={"component": "sat"})
        finally:
            self.ready.set()
            with self.lock:
                self.ended = True
                source, self.source = self.source, None
            self._broadcast(_END)
            if source is not None:
                try:
                    source.close()
                except (OSError, ValueError):
                    pass
            _remove_hub(self)


def _remove_hub(hub):
    with _hubs_lock:
        if _hubs.get(hub.key) is hub:
            _hubs.pop(hub.key, None)


def subscribe(key, opener):
    """Open or join one bounded upstream connection."""
    while True:
        with _hubs_lock:
            hub = _hubs.get(key)
            if hub is None or hub.ended:
                if len(_hubs) >= MAX_HUBS:
                    raise SharedStreamError("Too many shared streams", status=503)
                hub = _Hub(key, opener)
                _hubs[key] = hub
        try:
            return hub.subscribe()
        except SharedStreamError:
            with _hubs_lock:
                if _hubs.get(key) is hub:
                    _hubs.pop(key, None)
            raise


def copy_subscription(subscription, wfile, write_chunk=None):
    try:
        for chunk in subscription:
            if write_chunk:
                write_chunk(chunk)
            else:
                wfile.write(chunk)
                wfile.flush()
    finally:
        subscription.close()
