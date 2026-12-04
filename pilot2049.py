"""The pilot: the game plays itself (autopilot), or carries out one task -
move a tile to a cell the player picked.

The pilot only DECIDES. The game makes each move itself, with its own
slide, sound and new tile, so a move by the pilot looks and behaves
exactly like the player's. Thinking runs on a worker thread: the engine
(engine2049, C) releases the GIL, so the window never freezes, and on a
board the engine does not cover (5x5, 6x6) the coach's brain thinks
instead - weaker, and slower, which the thread hides.

A slow computer is handled quietly: when a move takes clearly longer
than the slide that shows it, the pilot thinks one level lighter from
then on. Nothing is shown or measured for the player.
"""
import os
import threading
import time

import brain2049 as brain

try:
    import engine2049 as _eng
except Exception:            # the game runs without it - only weaker
    _eng = None

MODES = ("fast", "balanced", "thorough", "auto")
CORNERS = ("any", "top_left", "top_right", "bottom_left", "bottom_right")
CHAINS = ("any", "column", "row")
# seconds from the end of one slide to the next move
PACES = {"calm": 0.45, "normal": 0.18, "fast": 0.0}

# a move that takes longer than this, three times running, makes the
# pilot think one level lighter (the slide itself is 0.11 s)
SLOW_SECS = 0.25
# a frame this long while the pilot flies counts as the window stuttering
HITCH_SECS = 0.12
_LIGHTER = {"auto": "balanced", "thorough": "balanced", "balanced": "fast", "fast": "fast"}

# The engine searches the four first moves in parallel - four busy threads.
# On one or two cores they crowded the window out: measured on a one-core
# machine, a 400 ms freeze after every second move of the pilot (4.12.2026).
# There one search thread, and the pilot thinks below the window's priority.
THREADS = 1 if (os.cpu_count() or 1) <= 2 else 0


def _think_below_the_window():
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.GetCurrentThread.restype = ctypes.c_void_p
        k.SetThreadPriority.argtypes = (ctypes.c_void_p, ctypes.c_int)
        k.SetThreadPriority(k.GetCurrentThread(), -1)      # BELOW_NORMAL
    except Exception:
        pass


# the cell of each named corner on a 4x4 board
CORNER_CELLS = {"top_left": 0, "top_right": 3, "bottom_left": 12, "bottom_right": 15}


def engine_ok(grid):
    """Can the engine think about this board? (4x4, tiles up to 32768)"""
    try:
        return _eng is not None and _eng.available() and _eng.supported(grid)
    except Exception:
        return False


def corner_of(cell, n=4):
    """The corner name of a cell, or None."""
    for name, c in CORNER_CELLS.items():
        if c == cell and n == 4:
            return name
    return None


class Pilot:
    """kind: None (idle) | "auto" | "task". The game calls tick() every
    frame it may move; tick() answers ("move", dir), ("end", status) or
    None (still thinking / not yet time)."""

    def __init__(self):
        self.kind = None
        self.moves = 0               # moves made in this run
        self.value = 0               # the tile a task moves (for the messages)
        self.status = None           # how the last run ended
        self.opts = {}
        self.goal = None
        self.limit = None            # moves to make, None = until stopped
        self.lighter = None          # the level a slow computer brought it down to
        self._slow_runs = 0
        self._hitches = 0
        self._gen = 0                # a stop makes any late answer stale
        self._job = None             # (gen, work) - the board being thought about
        self._answer = None          # (gen, kind, payload, secs)
        self._lock = threading.Lock()
        # one worker for the whole game, not a thread per move: starting a
        # thread waits for it to take the interpreter lock, and on a weak
        # computer with the coach thinking that wait froze the window for
        # hundreds of ms (measured 4.12.2026)
        self._cv = threading.Condition(self._lock)
        self._todo = None
        self._worker = None

    # ---- control ----
    @property
    def running(self):
        return self.kind is not None

    def start_auto(self, opts, limit=None):
        """Play on its own - until stopped, or for `limit` moves (one move:
        the player asks for a single move and keeps the wheel)."""
        self.stop(None)
        self.kind, self.moves, self.status = "auto", 0, None
        self.limit = limit
        self.opts = dict(opts)
        self.goal = None

    def start_task(self, grid, cell, target, opts):
        """Move the tile at `cell` to `target` (cells = row*4 + col).
        False when the engine cannot do it on this board."""
        self.stop(None)
        if not engine_ok(grid) or cell == target or not grid[cell // 4][cell % 4]:
            return False
        try:
            self.goal = _eng.Goal(grid, cell, target, mode=self._mode(opts.get("mode", "auto")),
                                  threads=THREADS)
        except Exception:
            return False
        self.kind, self.moves, self.status = "task", 0, None
        self.value = grid[cell // 4][cell % 4]
        self.opts = dict(opts)
        return True

    def stop(self, status="stopped"):
        if self.kind is not None:
            self.status = status
        self.kind = None
        self.goal = None
        with self._lock:
            self._gen += 1
            self._job = None
            self._todo = None
            self._answer = None

    def thinking(self):
        return self._job is not None

    # ---- the move ----
    def tick(self, grid):
        """Called when the board is settled and it is time to move.
        Starts thinking on this board, or hands over the answer."""
        if self.kind is None:
            return None
        with self._lock:
            ans = self._answer
            if ans is not None and ans[0] == self._gen:
                self._answer = None
                self._job = None
            else:
                ans = None
            busy = self._job is not None
        if ans is not None:
            _, kind, payload, secs = ans
            self._note_time(secs)
            if kind == "move":
                self.moves += 1
                if self.limit and self.moves >= self.limit:
                    self.stop("done")          # this move is its last
                return ("move", payload)
            self.stop(payload)
            return ("end", payload)
        if not busy:
            self._think([row[:] for row in grid])
        return None

    def _mode(self, mode):
        return self.lighter if self.lighter and mode != "fast" else mode

    def note_hitch(self):
        """The window stuttered while the pilot flew (a frame over HITCH_SECS).
        On a weak computer the thinking can take the window's turn even when
        each answer itself is quick (measured on a capped one-core machine:
        a 350 ms freeze after every second move) - three such frames in one
        run, and the pilot thinks one level lighter, as with slow answers."""
        if self.kind is None:
            return
        self._hitches += 1
        if self._hitches >= 3:
            cur = self.lighter or self.opts.get("mode", "auto")
            self.lighter = _LIGHTER.get(cur, "fast")
            self._hitches = 0

    def _note_time(self, secs):
        if secs > SLOW_SECS:
            self._slow_runs += 1
            if self._slow_runs >= 3:
                cur = self.lighter or self.opts.get("mode", "auto")
                self.lighter = _LIGHTER.get(cur, "fast")
                self._slow_runs = 0
        else:
            self._slow_runs = 0

    def _think(self, grid):
        gen = self._gen
        kind, goal, opts = self.kind, self.goal, dict(self.opts)

        def work():
            t0 = time.perf_counter()
            try:
                if kind == "task":
                    step = goal.next(grid)
                    res = ("move", step.dir) if step.status == "move" else ("end", step.status)
                else:
                    res = self._auto_move(grid, opts)
            except Exception:
                res = ("end", "error")
            return res, time.perf_counter() - t0

        with self._cv:
            self._job = self._todo = (gen, work)
            if self._worker is None:
                self._worker = threading.Thread(target=self._serve, name="pilot", daemon=True)
                self._worker.start()
            self._cv.notify()

    def _serve(self):
        _think_below_the_window()
        while True:
            with self._cv:
                while self._todo is None:
                    self._cv.wait()
                gen, work = self._todo
                self._todo = None
            res, secs = work()
            with self._cv:
                if gen == self._gen:
                    self._answer = (gen, res[0], res[1], secs)

    def _auto_move(self, grid, opts):
        if engine_ok(grid):
            r = _eng.best(grid, mode=self._mode(opts.get("mode", "auto")),
                          corner=opts.get("corner", "bottom_right"),
                          chain=opts.get("chain", "any"),
                          guard=opts.get("guard", True),
                          relocate=opts.get("relocate", True), threads=THREADS)
            return ("move", r.dir) if r is not None else ("end", "over")
        a = brain.Analysis.of_grid(grid)          # 5x5, 6x6: the coach's brain
        return ("move", a.best) if a.best is not None else ("end", "over")
