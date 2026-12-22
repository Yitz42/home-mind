"""Says when the app stood still, and where. Everything Home Mind answers runs on one loop: a slow step on it (a database
check, a big file) stops voice, buttons and the connection to Home Assistant alike, and leaves nothing in the log but a gap.

A task on the loop leaves a mark twice a second; a thread looks at it. When the mark is older than LIMIT, the thread writes
down what the loop's thread is doing, and once the loop runs again how long it took. No cost otherwise.
"""
import asyncio
import logging
import os
import sys
import threading
import time
import traceback

log = logging.getLogger(__name__)
LIMIT = 2.0
RECENT = []             # [{"at", "seconds", "where"}], the last 20


def where(ident, depth=4):
    """The innermost calls of that thread that are in this app: "main.py:2263 _upkeep9 > upkeep.py:216 check"."""
    fr = sys._current_frames().get(ident)
    if fr is None:
        return "?"
    here = os.path.dirname(os.path.abspath(__file__))
    calls = [f for f in traceback.extract_stack(fr) if os.path.abspath(f.filename).startswith(here)]
    return " > ".join(f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in calls[-depth:]) or "outside the app"


async def watch(limit=LIMIT, every=0.5):
    """Runs for as long as the app does (cancel it to stop)."""
    mark, ident, stop = [time.monotonic()], threading.get_ident(), threading.Event()

    def look():
        seen = None                     # where it was first found standing still
        while not stop.wait(every / 2):
            late = time.monotonic() - mark[0] - every
            if late >= limit and seen is None:
                seen = (mark[0], where(ident))
            elif seen is not None and mark[0] != seen[0]:
                took = mark[0] - seen[0]
                RECENT.append({"at": time.time(), "seconds": round(took, 1), "where": seen[1]})
                del RECENT[:-20]
                log.warning("stood still for %.1f s in %s", took, seen[1])
                seen = None
    threading.Thread(target=look, name="freeze-watch", daemon=True).start()
    try:
        while True:
            await asyncio.sleep(every)
            mark[0] = time.monotonic()
    finally:
        stop.set()
