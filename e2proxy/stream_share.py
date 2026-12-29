"""Bounded one-to-many fan-out for live transport streams."""
import collections
import socket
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
# 2.5 s). A full client queue therefore pauses the upstream read (TCP slows the
# provider down): any discarded data is a hole that browsers playing Jellyfin's
# HLS remux cannot decode across. A lone client may pause for LONE_WAIT_SECONDS
# at a time; with several clients each one may hold up the others for at most
# SHARED_WAIT_SECONDS per window. Only then does it skip its backlog and resume
# at live, and one skipping more often than allowed per window is dropped.
LONE_WAIT_SECONDS = 30
SHARED_WAIT_SECONDS = 3
SKIP_WINDOW_SECONDS = 60
MAX_SKIPS_PER_WINDOW = 8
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
    """Per-client queue; a lagging client skips its backlog, a hopeless one is dropped."""

    def __init__(self):
        self.items = collections.deque()
        self.size = 0
        self.cond = threading.Condition()
        self.final = False
        self.waits = collections.deque()  # (time, seconds) spent holding up others
        self.skips = collections.deque()
        self.skipped_bytes = 0
        self.resync = False
        self.info = {}
        self.since = time.time()

    def _reserve(self, value):
        global _queued_bytes
        with _hubs_lock:
            fits = (self.size + len(value) <= SUBSCRIBER_MAX_BYTES and
                    _queued_bytes + len(value) <= MAX_QUEUED_BYTES)
            if fits:
                _queued_bytes += len(value)
        return fits

    def _skip_backlog(self):
        now = time.monotonic()
        while self.skips and now - self.skips[0] > SKIP_WINDOW_SECONDS:
            self.skips.popleft()
        if len(self.skips) >= MAX_SKIPS_PER_WINDOW:
            return False
        self.skips.append(now)
        self.skipped_bytes += self.size
        self._discard()
        self.resync = True
        return True

    def _wait_for_space(self, value, shared):
        """Pause the caller until ``value`` fits; False once the budget is used up."""
        started = last = time.monotonic()
        while self.waits and started - self.waits[0][0] > SKIP_WINDOW_SECONDS:
            self.waits.popleft()
        held = sum(seconds for _, seconds in self.waits)
        spent = 0.0
        fits = False
        while not self.final:
            fits = self._reserve(value)
            if fits:
                break
            others = shared()
            if last - started >= LONE_WAIT_SECONDS or (
                    others and held + spent >= SHARED_WAIT_SECONDS):
                break
            # Polling: the total limit is also freed by other clients' queues.
            self.cond.wait(0.05)
            now = time.monotonic()
            if others:
                spent += now - last
            last = now
        if spent:
            self.waits.append((started, spent))
        return fits

    def put(self, value, shared=lambda: False):
        """Queue ``value``; ``shared()`` tells whether waiting holds up other clients."""
        with self.cond:
            if self.final:
                return
            if value is _END:
                self.items.append(_END)
                self.final = True
            else:
                fits = self._reserve(value) or self._wait_for_space(value, shared)
                if self.final:  # closed or stopped while waiting
                    return
                if not fits and self._skip_backlog():
                    fits = self._reserve(value)
                if fits:
                    self.items.append(value)
                    self.size += len(value)
                else:
                    self._discard()
                    self.items.append(_DROP)
                    self.final = True
            self.cond.notify_all()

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
                self.cond.notify_all()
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


def shutdown_source(source):
    """Unblock a reader of ``source``: closing a connection whose response is
    still referenced leaves the socket open, so the reading thread never ends."""
    for path in (("_sock",), ("sock",), ("fp", "raw", "_sock"), ("_response", "fp", "raw", "_sock"),
                 ("_response", "_response", "fp", "raw", "_sock")):
        target = source
        for name in path:
            target = getattr(target, name, None)
        if isinstance(target, socket.socket):
            try:
                target.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            return


def _close_source(source):
    try:
        shutdown_source(source)
        source.close()
    except (OSError, ValueError):
        pass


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
        self.info = inbox.info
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
            log.info("Shared stream %s: slow client skipped %d KiB of backlog",
                     self.hub.key[:40], self.inbox.skipped_bytes // 1024,
                     extra={"component": self.hub.component})
        self.inbox.close()
        self.hub.unsubscribe(self.inbox)


class _Hub:
    def __init__(self, key, opener, label=""):
        self.key = key
        self.opener = opener
        self.label = label or key
        self.component = "iptv" if "iptv:" in key else "sat"
        self.started_at = time.time()
        self.bytes = 0
        self.subscribers = set()
        self.content_type = "video/mp2t"
        self.source = None
        self.error = None
        self.ready = threading.Event()
        self.started = False
        self.ended = False
        self.cancelled = False
        self.lock = threading.Lock()

    def subscribe(self, info=None):
        inbox = _Inbox()
        inbox.info = dict(info or {})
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
            _close_source(source)
        if empty:
            _remove_hub(self)

    def _broadcast(self, value):
        with self.lock:
            subscribers = list(self.subscribers)
        for inbox in subscribers:
            inbox.put(value, lambda: len(self.subscribers) > 1)

    def _run(self):
        try:
            source = self.opener()
            with self.lock:
                if self.cancelled or not self.subscribers:
                    _close_source(source)
                    self.ended = True
                    return
                self.source = source
            headers = getattr(self.source, "headers", None)
            if headers:
                self.content_type = headers.get("Content-Type", self.content_type)
            self.ready.set()
            while True:
                chunk = self.source.read(64 * 1024)
                if not chunk or self.cancelled:
                    break
                with self.lock:
                    orphaned = not self.subscribers
                if orphaned:
                    break  # last client left while the read blocked
                self.bytes += len(chunk)
                self._broadcast(chunk)
        except Exception as exc:
            self.error = exc
            with self.lock:
                orphaned = not self.subscribers
            if not orphaned and not self.cancelled:
                log.warning("Shared stream %s failed: %s", self.key,
                            type(exc).__name__, extra={"component": self.component})
        finally:
            self.ready.set()
            with self.lock:
                self.ended = True
                source, self.source = self.source, None
            self._broadcast(_END)
            if source is not None:
                _close_source(source)
            _remove_hub(self)

    def stop(self):
        """End the upstream connection and every client of this hub."""
        with self.lock:
            self.cancelled = True
            source = self.source
            subscribers = list(self.subscribers)
        if source is not None:
            _close_source(source)
        for inbox in subscribers:
            inbox.put(_END)
        _remove_hub(self)


def _remove_hub(hub):
    with _hubs_lock:
        if _hubs.get(hub.key) is hub:
            _hubs.pop(hub.key, None)


def subscribe(key, opener, info=None, label=""):
    """Open or join one bounded upstream connection (``info`` describes the client)."""
    while True:
        with _hubs_lock:
            hub = _hubs.get(key)
            if hub is None or hub.ended:
                if len(_hubs) >= MAX_HUBS:
                    raise SharedStreamError("Too many shared streams", status=503)
                hub = _Hub(key, opener, label)
                _hubs[key] = hub
        try:
            return hub.subscribe(info)
        except SharedStreamError:
            with _hubs_lock:
                if _hubs.get(key) is hub:
                    _hubs.pop(key, None)
            raise


def active(prefixes=("iptv:", "relay:iptv:")):
    """Running hubs whose key starts with one of ``prefixes`` (for the WebUI)."""
    now = time.time()
    with _hubs_lock:
        hubs = [hub for hub in _hubs.values()
                if not hub.ended and hub.key.startswith(tuple(prefixes))]
    rows = []
    for hub in hubs:
        with hub.lock:
            clients = [dict(inbox.info, since=int(inbox.since)) for inbox in hub.subscribers]
        rows.append({"key": hub.key, "label": hub.label, "started": int(hub.started_at),
                     "via": str(getattr(hub.source, "peer_id", "") or ""),
                     "duration": int(now - hub.started_at), "bytes": hub.bytes,
                     "clients": clients})
    return rows


def stop(key):
    """Stop the hub ``key``; True when one was running."""
    with _hubs_lock:
        hub = _hubs.get(key)
    if hub is None or hub.ended:
        return False
    hub.stop()
    return True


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
