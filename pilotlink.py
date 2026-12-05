"""The standalone pilot ("2049 Pilot.exe") in a window of its own, driven by
the game: the game hands it each settled board, it answers with moves.
Lines of text both ways over its standard input and output:

  to the pilot:   board <seq> <v0,...,v15> <score> <state>
                  (state: play, won, over, small, big, away)
                  cfg mode=auto corner=bottom_right chain=any pace=normal
                  stop | fly | show | close
  from the pilot: ready | move <seq> <left|right|up|down> | flying 1
                  flying 0 <why> | cfg ... | task | newgame | bye

The two windows are independent: minimising one leaves the other as it is.
When the game closes, the pilot's input ends and it closes too."""
import os
import queue
import subprocess
import threading

EXE_NAME = "2049 Pilot.exe"


def find_exe(*folders):
    """The pilot next to the game (packed with it, or beside the script)."""
    for d in folders:
        if d:
            p = os.path.join(d, EXE_NAME)
            if os.path.isfile(p):
                return p
    return None


class PilotLink:
    def __init__(self, exe, hwnd, font=None, env=None, wake=None):
        args = [exe, "--attach", str(int(hwnd))]
        if font and os.path.isfile(font):
            args += ["--font", font]
        self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, env=env, close_fds=True)
        self._q = queue.Queue()
        self._wake = wake                 # called from the reader: a line came in
        self.closed = False
        self._lock = threading.Lock()
        threading.Thread(target=self._read, name="pilot-link", daemon=True).start()

    def _read(self):
        try:
            for raw in self.proc.stdout:
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    self._q.put(line.split())
                    if self._wake:
                        self._wake()
        except Exception:
            pass
        self._q.put(None)                 # its output ended: it is gone
        if self._wake:
            self._wake()

    def poll(self):
        """The lines that came in since the last call (lists of words)."""
        out = []
        while True:
            try:
                m = self._q.get_nowait()
            except queue.Empty:
                return out
            if m is None:
                self.closed = True
            else:
                out.append(m)

    @property
    def alive(self):
        return not self.closed and self.proc.poll() is None

    def send(self, line):
        if self.closed:
            return
        with self._lock:
            try:
                self.proc.stdin.write((line + "\n").encode("utf-8"))
                self.proc.stdin.flush()
            except Exception:
                self.closed = True

    def close(self, wait=2.0):
        """Close its window and wait a moment for it to go (a packed game
        removes its folder on exit - the pilot must not hold files there)."""
        self.send("close")
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        self.closed = True
        try:
            self.proc.wait(wait)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
