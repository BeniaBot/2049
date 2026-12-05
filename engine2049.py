"""engine2049 - the pilot's search engine (C, engine2049.dll) for Python.

The same engine the "2049 Pilot" uses: expectimax, iterative deepening with
a node budget. The DLL is plain C with no dependencies (x64); ctypes releases
the GIL during the call, so a search never blocks the game's UI thread.

    import engine2049 as eng
    if eng.available() and eng.supported(grid):
        r = eng.best(grid, mode="auto", corner="bottom_right")
        if r:                       # None = no legal move (game over)
            d = r.dir               # 0 left, 1 right, 2 up, 3 down (like brain2049)

    # move one tile to a cell, then stop (the player continues):
    g = eng.Goal(grid, cell=0, target=15)
    while True:
        step = g.next(grid)         # call with the board as it is now
        if step.status != "move":   # "done" / "unsafe" / "stuck" / "over" / "lost"
            break
        play(step.dir)              # the game moves and spawns; then loop

grid = list of rows of tile values (0 = empty), like the game's board.
Cells are numbered 0..15 row by row: cell = 4*row + col (0 = top-left, 15 = bottom-right).
Only 4x4 boards, tiles up to 32768 (a 65536 tile does not fit the engine's
4-bit cells). For anything else supported() is False: use brain2049.
"""

import ctypes
import os
import sys
from collections import namedtuple

MODES = {"fast": 0, "balanced": 1, "thorough": 2, "auto": 3, "gentle": 4}
CORNERS = {"any": -1, "top_left": 0, "top_right": 1, "bottom_left": 2, "bottom_right": 3}
CHAINS = {"free": 0, "column": 1, "row": 2, "any": 3, "auto": 3}  # where the second-biggest tile sits next to the corner; "any" = keep the side the board already has
LEVELS = ("fast", "balanced", "thorough", "deep")

GOAL_MOVE, GOAL_DONE, GOAL_UNSAFE, GOAL_OVER, GOAL_LOST = 0, 1, 2, 3, 4
_GOAL_NAMES = {0: "move", 1: "done", 2: "unsafe", 3: "over", 4: "lost"}
FLAG_GUARD = 1
FLAG_RELOCATE = 2


class _Opts(ctypes.Structure):
    _fields_ = [("size", ctypes.c_int32), ("mode", ctypes.c_int32), ("corner", ctypes.c_int32),
                ("corner_bonus", ctypes.c_float), ("grad_scale", ctypes.c_float),
                ("threads", ctypes.c_int32), ("budget", ctypes.c_int64),
                ("chain", ctypes.c_int32), ("chain_bonus", ctypes.c_float),
                ("any_bonus", ctypes.c_float), ("pull", ctypes.c_float),
                ("guard", ctypes.c_int32), ("guard_horizon", ctypes.c_int32), ("guard_margin", ctypes.c_float),
                ("relocate", ctypes.c_int32), ("relocate_rank", ctypes.c_int32),
                ("reserved", ctypes.c_int32 * 7)]


class _Result(ctypes.Structure):
    _fields_ = [("size", ctypes.c_int32), ("dir", ctypes.c_int32), ("depth", ctypes.c_int32),
                ("flags", ctypes.c_int32), ("nodes", ctypes.c_int64),
                ("scores", ctypes.c_float * 4), ("level", ctypes.c_int32),
                ("survival", ctypes.c_float * 4), ("reserved", ctypes.c_int32 * 11)]


class _GoalOpts(ctypes.Structure):
    _fields_ = [("size", ctypes.c_int32), ("mode", ctypes.c_int32), ("cell", ctypes.c_int32),
                ("target", ctypes.c_int32), ("goal_bonus", ctypes.c_float), ("step_bonus", ctypes.c_float),
                ("threads", ctypes.c_int32), ("guard_horizon", ctypes.c_int32), ("guard_margin", ctypes.c_float),
                ("pos_weight", ctypes.c_float), ("death", ctypes.c_float), ("survival_floor", ctypes.c_float),
                ("reserved", ctypes.c_int32 * 13)]


class _GoalResult(ctypes.Structure):
    _fields_ = [("size", ctypes.c_int32), ("status", ctypes.c_int32), ("dir", ctypes.c_int32),
                ("new_cell", ctypes.c_int32), ("depth", ctypes.c_int32), ("level", ctypes.c_int32),
                ("nodes", ctypes.c_int64), ("survival_goal", ctypes.c_float), ("survival_best", ctypes.c_float),
                ("reserved", ctypes.c_int32 * 16)]


# dir: the move; level: "fast".."deep" actually used; gave_up_corner: this move left the chosen
# corner/chain on purpose, to survive (only when the guard is on).
Result = namedtuple("Result", "dir depth nodes scores level gave_up_corner relocating")
GoalStep = namedtuple("GoalStep", "status dir cell moves")

_dll = None
_error = None


def _load():
    global _dll, _error
    if _dll is not None or _error is not None:
        return _dll
    places = []
    if getattr(sys, "_MEIPASS", None):           # PyInstaller onefile
        places.append(sys._MEIPASS)
    places.append(os.path.dirname(os.path.abspath(__file__)))
    places.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "out"))   # the build folder
    if getattr(sys, "frozen", False):
        places.append(os.path.dirname(sys.executable))
    for p in places:
        f = os.path.join(p, "engine2049.dll")
        if os.path.isfile(f):
            try:
                d = ctypes.CDLL(f)
                d.e2049_version.restype = ctypes.c_int32
                d.e2049_default_opts.argtypes = [ctypes.POINTER(_Opts)]
                d.e2049_best.argtypes = [ctypes.c_uint64, ctypes.POINTER(_Opts), ctypes.POINTER(_Result)]
                d.e2049_best.restype = ctypes.c_int32
                d.e2049_move.argtypes = [ctypes.c_uint64, ctypes.c_int32]
                d.e2049_move.restype = ctypes.c_uint64
                d.e2049_gain.argtypes = [ctypes.c_uint64, ctypes.c_int32]
                d.e2049_gain.restype = ctypes.c_int64
                d.e2049_track.argtypes = [ctypes.c_uint64, ctypes.c_int32, ctypes.c_int32]
                d.e2049_track.restype = ctypes.c_int32
                d.e2049_goal_default_opts.argtypes = [ctypes.POINTER(_GoalOpts)]
                d.e2049_goal_step.argtypes = [ctypes.c_uint64, ctypes.POINTER(_GoalOpts), ctypes.POINTER(_GoalResult)]
                d.e2049_goal_step.restype = ctypes.c_int32
                d.e2049_can_move.argtypes = [ctypes.c_uint64]
                d.e2049_can_move.restype = ctypes.c_int32
                d.e2049_max_rank.argtypes = [ctypes.c_uint64]
                d.e2049_max_rank.restype = ctypes.c_int32
                d.e2049_tune.argtypes = [ctypes.c_char_p, ctypes.c_double]
                d.e2049_tune.restype = ctypes.c_int32
                if d.e2049_version() < 101:
                    _error = "engine2049.dll is too old"
                    return None
                _dll = d
                return _dll
            except (OSError, AttributeError) as e:
                _error = str(e)
                return None
    _error = "engine2049.dll not found"
    return None


def available():
    """True when the DLL loaded (Windows x64)."""
    return _load() is not None


def version():
    d = _load()
    return d.e2049_version() if d else 0


def supported(grid):
    """4x4 and every tile <= 32768."""
    if len(grid) != 4 or any(len(row) != 4 for row in grid):
        return False
    return all(v == 0 or (v & (v - 1) == 0 and 2 <= v <= 32768) for row in grid for v in row)


def encode(grid):
    """Grid of values -> 64-bit board (4 bits per cell = log2, cell (r,c) at bits 4*(4r+c))."""
    b = 0
    for r in range(4):
        for c in range(4):
            v = grid[r][c]
            if v:
                b |= (v.bit_length() - 1) << (4 * (4 * r + c))
    return b


def decode(b):
    return [[(1 << ((b >> (4 * (4 * r + c))) & 0xF)) if (b >> (4 * (4 * r + c))) & 0xF else 0
             for c in range(4)] for r in range(4)]


def _dll_or_raise():
    d = _load()
    if d is None:
        raise RuntimeError(_error or "engine2049 unavailable")
    return d


def _mode(mode):
    return MODES.get(mode, mode) if isinstance(mode, str) else int(mode)


def best(grid, mode="auto", corner="bottom_right", chain="any", guard=None, relocate=None, threads=0, **tune):
    """Best move for this grid, or None when no move is legal.

    mode:   "fast" / "balanced" / "thorough" / "auto" / "gentle" (or 0..4). "auto" picks the level per
            move: thorough at least, deep when the choice is close - the strongest. "gentle" (weak
            computers): fast up to thorough, only when needed.
    corner: where the biggest tile should live - a CORNERS name or 0..3; "any" (-1) = any corner.
            Keeping the biggest tile in *a* corner is always part of the play; a named corner is
            a preference on top of it.
    chain:  only with a named corner: "column" = the second-biggest tile above/below the corner tile,
            "row" = beside it, "any" = whichever the play prefers.
    guard:  True = give up the named corner/chain for a move only when keeping them clearly risks
            the game a few moves ahead (None = the engine's default).
    relocate: True = when the biggest tile is far from the named corner (2+ cells, e.g. the corner was
            just changed), bring it there on purpose - carefully, normal play when that is risky
            (None = the engine's default).
    threads: 0 = the four first moves in parallel (default), 1 = one thread.
    tune:   advanced numbers (corner_bonus, chain_bonus, any_bonus, pull, guard_horizon,
            guard_margin, relocate_rank, budget). Leave them out: the defaults are the measured ones."""
    d = _dll_or_raise()
    o = _Opts()
    d.e2049_default_opts(ctypes.byref(o))
    o.mode = _mode(mode)
    o.corner = CORNERS.get(corner, corner) if isinstance(corner, str) else int(corner)
    o.chain = CHAINS.get(chain, chain) if isinstance(chain, str) else int(chain)
    if guard is not None:
        o.guard = 1 if guard else 0
    if relocate is not None:
        o.relocate = 1 if relocate else 0
    o.threads = int(threads)
    for k, v in tune.items():
        if not hasattr(o, k) or k in ("size", "reserved"):
            raise TypeError("unknown option " + k)
        setattr(o, k, v)
    r = _Result()
    r.size = ctypes.sizeof(_Result)
    d.e2049_best(encode(grid), ctypes.byref(o), ctypes.byref(r))
    if r.dir < 0:
        return None
    return Result(r.dir, r.depth, r.nodes, tuple(r.scores), LEVELS[r.level & 3], bool(r.flags & FLAG_GUARD),
                  bool(r.flags & FLAG_RELOCATE))


def _plain_opts(mode):
    """The engine as a judge: its evaluation alone - no corner or chain preference, no guard."""
    d = _dll_or_raise()
    o = _Opts()
    d.e2049_default_opts(ctypes.byref(o))
    o.mode = _mode(mode)
    o.corner = -1
    o.corner_bonus = 0
    o.chain = 0
    o.chain_bonus = 0
    o.guard = 0
    o.relocate = 0
    return d, o


def _value(d, o, b):
    r = _Result()
    r.size = ctypes.sizeof(_Result)
    d.e2049_best(b, ctypes.byref(o), ctypes.byref(r))
    if r.dir < 0:
        return 0.0                  # no move: the game is over
    return max(r.scores[x] for x in range(4) if d.e2049_move(b, x) != b)


def value(grid, mode="balanced"):
    """How good this board is for the player to move: the deep search's expected value, with
    the plain evaluation (the same scale as brain2049's values). 0 = no legal move."""
    d, o = _plain_opts(mode)
    return _value(d, o, encode(grid))


def _empty(grid, cells):
    if cells is None:
        return [4 * r + c for r in range(4) for c in range(4) if not grid[r][c]]
    return list(cells)


def best_spawn(grid, cells=None, values=(2, 4), mode="balanced"):
    """The new tile that helps the player most - (cell, value) - searched deep: the 'exactly what you
    need' assist. cells: the empty cells allowed (default all). None when there is no empty cell.
    Measured (3.12.2026, 80 simulated games of the game's own human-like player): held all game,
    1024 in 80% of games and 2048 in 32% (the brain's best_spawn, 120 games: 50% / 17%; no assist, 300 games: 4% / 0%).
    ~10-20 ms on a strong PC."""
    d, o = _plain_opts(mode)
    b0 = encode(grid)
    best = None
    for c in _empty(grid, cells):
        for v in values:
            b = b0 | ((v.bit_length() - 1) << (4 * c))
            x = _value(d, o, b)
            if best is None or x > best[0]:
                best = (x, c, v)
    return None if best is None else (best[1], best[2])


def worst_cells(grid, value_, cells=None, mode="balanced"):
    """Where a new tile of value_ hurts the player most, searched deep (difficulty hard / evil):
    every cell that is equally bad (pick one at random - an evil tile must not look scripted).
    Measured (3.12.2026, 300 simulated games each): at 30% of the tiles a human-like player lost 27%
    of the score (brain2049.evil_cells: 20%), at 75% 41% (brain: 32%)."""
    d, o = _plain_opts(mode)
    b0 = encode(grid)
    rank = value_.bit_length() - 1
    worst, out = None, []
    for c in _empty(grid, cells):
        x = _value(d, o, b0 | (rank << (4 * c)))
        if worst is None or x < worst:
            worst, out = x, [c]
        elif x == worst:
            out.append(c)
    return out


def worst_spawns(grid, cells=None, values=(2, 4), mode="balanced"):
    """The difficulty 'impossible': the new tile - where AND which (2 or 4) - that hurts the player
    most, searched deep. Every (cell, value) that is equally bad (pick one at random).
    Like the online '2048 Hard' at 'Impossible'. Measured (4.12.2026, research\\evil_sim.py, 24 games):
    with every tile from here the engine itself as the player reaches 256 at best (64-256),
    a simple corner player 16-128; the game's 'evil' (75%, value random) lets the engine reach 1024, twice 2048.
    Choosing the value does most of it: every tile at the worst cell with a random value still leaves 512-1024."""
    d, o = _plain_opts(mode)
    b0 = encode(grid)
    worst, out = None, []
    for c in _empty(grid, cells):
        for v in values:
            x = _value(d, o, b0 | ((v.bit_length() - 1) << (4 * c)))
            if worst is None or x < worst:
                worst, out = x, [(c, v)]
            elif x == worst:
                out.append((c, v))
    return out


def track(grid, d, cell):
    """Where the tile at `cell` ends up after move d (the merged tile's cell, if it merges)."""
    return _dll_or_raise().e2049_track(encode(grid), int(d), int(cell))


class Goal:
    """Move one tile to a target cell, then stop. The engine keeps no memory between calls;
    this object follows the tile from move to move.

    next(grid) returns GoalStep(status, dir, cell, moves):
      "move"   - play dir; the tile will then be at `cell`
      "done"   - the tile (or what it merged into) is at the target: stop, the player continues
      "unsafe" - the way to the target clearly risks the game now: stop and say so
      "stuck"  - no progress for `patience` moves: stop and say so
      "over"   - no legal move
      "lost"   - the tile is not where it was (the board changed outside the goal)
    """

    def __init__(self, grid, cell, target, mode="balanced", patience=30, max_moves=80, **tune):
        self.tune = tune      # advanced numbers (goal_bonus, step_bonus, pos_weight, death, guard_margin); leave out
        self.cell = int(cell)
        self.target = int(target)
        self.mode = mode
        self.patience = patience
        self.max_moves = max_moves
        self.moves = 0
        self._best = self._dist(self.cell)
        self._since = 0
        self._last = None
        if not grid[self.cell // 4][self.cell % 4]:
            raise ValueError("no tile at cell %d" % cell)

    def _dist(self, c):
        return abs(c // 4 - self.target // 4) + abs(c % 4 - self.target % 4)

    def next(self, grid):
        d = _dll_or_raise()
        o = _GoalOpts()
        d.e2049_goal_default_opts(ctypes.byref(o))
        o.mode = _mode(self.mode)
        o.cell = self.cell
        o.target = self.target
        for k, v in self.tune.items():
            if not hasattr(o, k) or k in ("size", "reserved"):
                raise TypeError("unknown option " + k)
            setattr(o, k, v)
        r = _GoalResult()
        r.size = ctypes.sizeof(_GoalResult)
        d.e2049_goal_step(encode(grid), ctypes.byref(o), ctypes.byref(r))
        status = _GOAL_NAMES.get(r.status, "lost")
        if status == "move":
            if self.moves >= self.max_moves or self._since >= self.patience:
                return GoalStep("stuck", -1, self.cell, self.moves)
            self.moves += 1
            self.cell = r.new_cell
            dist = self._dist(self.cell)
            if dist < self._best:
                self._best, self._since = dist, 0
            else:
                self._since += 1
            return GoalStep("move", r.dir, self.cell, self.moves)
        return GoalStep(status, -1, self.cell, self.moves)
