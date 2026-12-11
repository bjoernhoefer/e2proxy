"""Bounded one-to-many fan-out for live transport streams."""
import queue
import threading

from e2proxy.logs import log


class SharedStreamError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


_END = object()
_DROP = object()
_QUEUE_CHUNKS = 32
MAX_HUBS = 16
MAX_SUBSCRIBERS = 64
MAX_QUEUED_BYTES = 32 * 1024 * 1024
STARTUP_TIMEOUT = 15
_hubs = {}
_hubs_lock = threading.Lock()
_queued_bytes = 0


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
        if isinstance(item, bytes):
            global _queued_bytes
            with _hubs_lock:
                _queued_bytes = max(0, _queued_bytes - len(item))
        if item is _DROP:
            raise SharedStreamError("Stream client fell behind")
        if item is _END:
            raise StopIteration
        return item

    def close(self):
        if self.closed:
            return
        self.closed = True
        global _queued_bytes
        while True:
            try:
                item = self.inbox.get_nowait()
            except queue.Empty:
                break
            if isinstance(item, bytes):
                with _hubs_lock:
                    _queued_bytes = max(0, _queued_bytes - len(item))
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
        inbox = queue.Queue(maxsize=_QUEUE_CHUNKS)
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
            self.unsubscribe(inbox)
            raise SharedStreamError("Upstream stream timed out", status=503)
        if self.error:
            self.unsubscribe(inbox)
            status = getattr(self.error, "status", None)
            raise SharedStreamError(str(self.error), status=status)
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
        global _queued_bytes
        with self.lock:
            subscribers = list(self.subscribers)
            if isinstance(value, bytes):
                projected = len(value) * len(subscribers)
                with _hubs_lock:
                    if _queued_bytes + projected > MAX_QUEUED_BYTES:
                        return
                    _queued_bytes += projected
        for inbox in subscribers:
            try:
                inbox.put_nowait(value)
            except queue.Full:
                try:
                    dropped = inbox.get_nowait()
                    if isinstance(dropped, bytes):
                        with _hubs_lock:
                            _queued_bytes = max(0, _queued_bytes - len(dropped))
                except queue.Empty:
                    pass
                marker = _DROP if value is not _END else _END
                try:
                    inbox.put_nowait(marker)
                except queue.Full:
                    pass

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
