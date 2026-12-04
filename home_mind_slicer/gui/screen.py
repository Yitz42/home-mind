"""The size of the virtual screen OrcaSlicer's window lives on.

Xvfb starts with a 2560x2560 frame (the largest size allowed) and RandR sets the size in use: 1920x1080 for a
computer, or the phone's own shape when the phone page asks (serve.py). Each size is added as a mode the first time it
is asked for, then the frame and the screen's one output switch to it together, and openbox re-fits the maximized
window. x11vnc can't follow a size change (it crashes), so it is restarted at the new size (gui.sh keeps it running) and
the viewers reconnect on their own.

    python3 screen.py            prints the current size
    python3 screen.py 824 1700   switches to 824x1700"""
import fcntl
import os
import re
import signal
import socket
import subprocess
import sys
import time

MAX = 2560
MIN_W, MIN_H = 640, 480
LOCK = "/tmp/screen.lock"


def _xrandr(*args):
    return subprocess.run(["xrandr", *args], capture_output=True, text=True, timeout=10,
                          env=dict(os.environ, DISPLAY=os.environ.get("DISPLAY", ":1")))


def fit(w, h):
    """A size the screen can take: whole numbers, kept between the smallest and largest, rounded to even pixels."""
    w, h = int(w), int(h)
    w = min(MAX, max(MIN_W, w)) // 2 * 2
    h = min(MAX, max(MIN_H, h)) // 2 * 2
    return w, h


def current():
    out = _xrandr("-q").stdout
    m = re.search(r"current (\d+) x (\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else None


def resize(w, h):
    """Switch the screen to w x h (after fit()); returns the size in use afterwards."""
    w, h = fit(w, h)
    with open(LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        q = _xrandr("-q").stdout
        if (w, h) == current():
            return w, h
        out = re.search(r"^(\S+) connected", q, re.M)
        output = out.group(1) if out else "screen"
        name = f"{w}x{h}"
        if not re.search(rf"^\s+{name}\s", q, re.M):
            _xrandr("--newmode", name, "0", str(w), str(w), str(w), str(w), str(h), str(h), str(h), str(h))
            _xrandr("--addmode", output, name)
        r = _xrandr("--fb", name, "--output", output, "--mode", name)
        if r.returncode:
            sys.stderr.write(f"screen: couldn't switch to {name}: {r.stderr.strip()}\n")
        else:
            restart_vnc()
    return current()


def restart_vnc(port=5900, wait=8.0):
    """Stop x11vnc (gui.sh starts it again at the screen's new size) and wait until it listens again."""
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/comm") as f:
                if f.read().strip() == "x11vnc":
                    os.kill(int(pid), signal.SIGTERM)
        except (OSError, ValueError):
            pass
    time.sleep(0.5)
    end = time.time() + wait
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return True
        except OSError:
            time.sleep(0.25)
    return False


if __name__ == "__main__":
    if len(sys.argv) == 3:
        print("%dx%d" % resize(sys.argv[1], sys.argv[2]))
    else:
        print("%dx%d" % (current() or (0, 0)))
