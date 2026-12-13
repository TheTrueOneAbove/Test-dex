"""Logging that never slows the app down: a log call only puts the record on a queue; one background thread writes
the file (rotated, 3 x 1 MB) and keeps the last 1000 lines in memory for the Logs tab. Nothing is logged per frame."""
import collections
import logging
import logging.handlers
import queue
import threading

RING = collections.deque(maxlen=1000)  # (seq, line)
_lock, _seq = threading.Lock(), [0]
log = logging.getLogger("monolith")


class _Ring(logging.Handler):
    def emit(self, record):
        line = self.format(record)
        with _lock:
            _seq[0] += 1
            RING.append((_seq[0], line))


def setup(folder):
    folder.mkdir(parents=True, exist_ok=True)
    fh = logging.handlers.RotatingFileHandler(folder / "monolith.log", maxBytes=1_000_000, backupCount=3,
                                              encoding="utf-8", delay=True)
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    ring = _Ring()
    ring.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))
    q = queue.SimpleQueue()
    global _listener
    _listener = logging.handlers.QueueListener(q, fh, ring)
    _listener.start()
    log.setLevel(logging.INFO)
    log.addHandler(logging.handlers.QueueHandler(q))
    log.propagate = False
    # crashes in any thread end up in the log instead of vanishing (the windowed exe has no console)
    threading.excepthook = lambda a: log.error("crash in %s", a.thread.name if a.thread else "?",
                                               exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    return _listener


_listener = None


def stop():
    """Write out whatever is still queued (call once, on exit)."""
    if _listener:
        _listener.stop()


def since(n):
    """Lines newer than sequence number n, for the Logs tab's incremental refresh."""
    with _lock:
        return [[i, line] for i, line in RING if i > n]


_page_times = collections.deque(maxlen=30)


def from_page(text, now):
    """Errors reported by the app's own pages, at most 30 a minute so a looping error can't flood anything."""
    if len(_page_times) == _page_times.maxlen and now - _page_times[0] < 60:
        return
    _page_times.append(now)
    logging.getLogger("monolith.page").warning("%s", str(text)[:500])
