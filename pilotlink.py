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
    def __init__(self, exe, hwnd, font=None, env=None, wake=None, lang=None):
        args = [exe, "--attach", str(int(hwnd))]
        if lang:
            args += ["--lang", lang]      # its window speaks the game's language from the start
        if font and os.path.isfile(font):
            args += ["--font", font]
        self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, env=env, close_fds=True)
        self._job = _dies_with_us(self.proc)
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
        if self._job:                     # closing the job ends anything still in it
            _close_handle(self._job)
            self._job = None


def _close_handle(h):
    try:
        import ctypes
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(h))
    except Exception:
        pass


def _dies_with_us(proc):
    """Put the pilot in a Windows job that is killed when its last handle
    closes. Only the game holds that handle, so even if the game crashes the
    pilot goes with it: a packed game runs from a temporary folder that is
    removed on exit, and the pilot must never keep a file there locked.
    Returns the job's handle, or None (not Windows, or it failed - then the
    pilot still closes when its input ends)."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("Basic", Basic),
                        ("Io", ctypes.c_uint64 * 6),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32 = ctypes.windll.kernel32
        k32.CreateJobObjectW.restype = ctypes.c_void_p
        k32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = Extended()
        info.Basic.LimitFlags = 0x2000            # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if (k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))   # extended limits
                and k32.AssignProcessToJobObject(job, int(proc._handle))):
            return job
        _close_handle(job)
    except Exception:
        pass
    return None
