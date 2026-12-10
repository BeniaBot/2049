# -*- coding: utf-8 -*-
"""2049 puzzles, like chess puzzles: a fixed board and a goal - "make 512 in
3 moves". A puzzle is kept only if EXACTLY ONE sequence of moves reaches the
goal within its moves (checked against every sequence), and none does it
sooner.

Two kinds, mixed:
  - quiet: no new tiles during the puzzle;
  - like the real game: a new tile after every move. Where it lands is
    decided by the board alone (drop() - the same in 2049.py and index.html),
    so the same moves bring the same tiles on a retry: no luck, and the one
    solution is checked with those tiles in.

Each puzzle comes from a different human-like game (diag_common policies), and
one that looks like a puzzle already kept - turned or mirrored too - is left
out. Then a pool bigger than needed is cut down to the best of each kind.
Writes puzzles2049.py (desktop) and puzzles2049.js (browser) from one list.

    python tools/make_puzzles.py [seed] [--workers 10] [--games 40] [--show]
    python tools/make_puzzles.py --merge tools/puzzle_pool/*.jsonl --show   (again, from what was found)
"""
import json
import os
import random
import sys

from diag_common import B, ROOT, policy_corner_human, policy_lazy_corner, spawn

# moves -> how many quiet puzzles, how many with new tiles
PLAN = [(2, 4, 3), (3, 7, 4), (4, 7, 4), (5, 5, 4), (6, 4, 4)]


def drop(b, seed):
    """The new tile of a 'like the real game' puzzle: FNV-1a over the ranks,
    from the puzzle's seed - a 4 one time in ten, else a 2, on one of the
    empty cells. = Game._puzzle_drop (2049.py) and puzzleDrop (index.html)."""
    h = (2166136261 ^ seed) & 0xFFFFFFFF
    for v in b:
        h = ((h ^ v) * 16777619) & 0xFFFFFFFF
    empty = [i for i, v in enumerate(b) if v == 0]
    if not empty:
        return b
    i = empty[h % len(empty)]
    return b[:i] + (2 if (h >> 24) % 10 == 0 else 1,) + b[i + 1:]


def puzzle_id(p):
    """A puzzle's id comes from what it is, so a new set never inherits the
    'solved' marks of the old one (the game drops ids it does not know)."""
    h = 2166136261
    key = [p["board"], p["target"], p["moves"], p["spawn"]] + (["sure"] if p.get("sure") else [])
    for ch in json.dumps(key).encode():
        h = ((h ^ ch) * 16777619) & 0xFFFFFFFF
    return h & 0x7FFFFFFF


def step(b, n, d, target, seed):
    """One move of a puzzle: None if it changes nothing; the new tile falls
    unless the goal is already made."""
    nb, _ = B.move(b, n, d)
    if nb is b:
        return None
    if seed and max(nb) < target:
        nb = drop(nb, seed)
    return nb


def solutions(b, n, target, moves, seed=0):
    """Every move sequence that first reaches a tile >= target within
    `moves` moves. Stops counting past a few - only 'exactly one' matters."""
    found = []

    def go(board, path):
        if len(found) > 4:
            return
        if max(board) >= target:
            found.append(tuple(path))
            return
        if len(path) == moves:
            return
        for d in B.DIRS:
            nb = step(board, n, d, target, seed)
            if nb is not None:
                go(nb, path + [d])
    go(b, [])
    # the last move merges into the goal tile; the opposite direction on the
    # same line makes the very same tile - one solution, not two (a mate that
    # can be given two equal ways). So the last move counts by its axis only.
    lines = {}
    for p in found:
        key = p[:-1] + (("h" if p[-1] in (B.LEFT, B.RIGHT) else "v"),)
        lines.setdefault(key, p)
    return list(lines.values())


def sure_moves(b, n, target, k):
    """A 'sure' puzzle: the tiles fall at random, as in the real game, and
    the answer must work against every one of them. -> the first moves that
    make `target` within k moves whatever falls after each move (a 2 or a 4,
    on any empty cell). = Game._pz_sure_moves and pzSure (index.html)."""
    out = []
    for d in B.DIRS:
        nb, _ = B.move(b, n, d)
        if nb is b:
            continue
        if max(nb) >= target:
            out.append(d); continue
        if k <= 1:
            continue
        empty = [i for i, v in enumerate(nb) if v == 0]
        if empty and all(sure_moves(nb[:i] + (r,) + nb[i + 1:], n, target, k - 1)
                         for i in empty for r in (1, 2)):
            out.append(d)
    return out


def lucky_moves(b, n, target, k):
    """First moves that CAN make the target within k with the right tiles."""
    def can(b, k):
        if k == 0:
            return False
        for d in B.DIRS:
            nb, _ = B.move(b, n, d)
            if nb is b:
                continue
            if max(nb) >= target:
                return True
            empty = [i for i, v in enumerate(nb) if v == 0]
            if any(can(nb[:i] + (r,) + nb[i + 1:], k - 1) for i in empty for r in (1, 2)):
                return True
        return False
    out = []
    for d in B.DIRS:
        nb, _ = B.move(b, n, d)
        if nb is b:
            continue
        empty = [i for i, v in enumerate(nb) if v == 0]
        if max(nb) >= target or any(can(nb[:i] + (r,) + nb[i + 1:], k - 1)
                                    for i in empty for r in (1, 2)):
            out.append(d)
    return out


def sure_puzzle(b, n, target, kmax=3):
    """(k, the one first move) if b is a 'sure' puzzle: exactly one first
    move is sure within k, nothing is sure sooner, and not even the luckiest
    tiles make it sooner ("in 3 moves" that a lucky 4 makes in 2 reads as a
    mistake). Else None."""
    for k in range(1, kmax + 1):
        ws = sure_moves(b, n, target, k)
        if ws:
            good = len(ws) == 1 and k >= 2 and not lucky_moves(b, n, target, k - 1)
            return (k, ws[0]) if good else None
    return None


def shortest(b, n, target, limit, seed=0):
    for k in range(1, limit + 1):
        if solutions(b, n, target, k, seed):
            return k
    return None


def _perms(n):
    """The 8 ways to turn or mirror a board, as index maps."""
    idx = [[r * n + c for c in range(n)] for r in range(n)]
    out = []
    g = idx
    for _ in range(4):
        g = [list(row) for row in zip(*g[::-1])]                 # a quarter turn
        out.append([v for row in g for v in row])
        out.append([v for row in g for v in row[::-1]])          # and its mirror
    return out


def looks_like(a, b, perms):
    """Would a player say "I have seen this one"? Most of the tiles the
    same and in the same places - turned or mirrored included. Only cells
    with a tile count: two sparse boards are not alike for their gaps."""
    for p in perms:
        s = [a[i] for i in p]
        occ = sum(1 for x, y in zip(s, b) if x or y)
        same = sum(1 for x, y in zip(s, b) if x and x == y)
        if occ and same >= 0.6 * occ:
            return True
    return False


def _turns(n, perms):
    """For each way to turn or mirror a board (perms), what each move
    becomes: found by trying, so the two always agree."""
    rng = random.Random(1)
    out = []
    for p in perms:
        t = {}
        for d in B.DIRS:
            for _ in range(200):
                a = tuple(rng.choice([0, 0, 1, 1, 2, 3]) for _ in range(n * n))
                moved, _ = B.move(a, n, d)
                if moved is a:
                    continue
                want = tuple(moved[i] for i in p)
                s = tuple(a[i] for i in p)
                hits = [e for e in B.DIRS if B.move(s, n, e)[0] == want]
                if len(hits) == 1:
                    t[d] = hits[0]
                    break
        out.append(t)
    return out


def _top3(b):
    """Where the three biggest tiles are (biggest first)."""
    return tuple(sorted(range(len(b)), key=lambda i: (-b[i], i))[:3])


def same_idea(p, o, perms, turns):
    """The same picture and the same answer: the three biggest tiles in the
    same places and the same moves - turned or mirrored included."""
    if p["k"] != o["k"]:
        return False
    top = _top3(o["b"])
    for perm, t in zip(perms, turns):
        if tuple(t[d] for d in p["sol"]) != tuple(o["sol"]):
            continue
        s = tuple(p["b"][i] for i in perm)
        if _top3(s) == top:
            return True
        # the same answer makes a weaker likeness enough
        occ = sum(1 for x, y in zip(s, o["b"]) if x or y)
        same = sum(1 for x, y in zip(s, o["b"]) if x and x == y)
        if occ and same >= 0.4 * occ:
            return True
    return False


def candidates(rng, n=4):
    """Positions from a human-like game, one after another."""
    pol = rng.choice((policy_corner_human, policy_lazy_corner))
    b = spawn(spawn(tuple([0] * n * n), n, rng), n, rng)
    for mv in range(1500):
        if not B.legal_moves(b, n):
            return
        if mv > 25:
            yield b
        d = pol(b, n, rng)
        b, _ = B.move(b, n, d)
        b = spawn(b, n, rng)


def quality(b, n, target, k, seed, sol):
    """Higher is a better puzzle: the obvious move (the biggest merge now)
    is not the first move; more moves are traps (lead nowhere within k);
    the solution turns (not one direction over and over); and with new
    tiles, the tiles must matter (without them it would play otherwise)."""
    q = 0.0
    legal = [d for d in B.DIRS if B.move(b, n, d)[0] is not b]
    greedy = max(legal, key=lambda d: B.move(b, n, d)[1])
    if sol[0] != greedy:
        q += 2
    q += len(set(sol)) * 0.5
    q += sum(1 for a, c in zip(sol, sol[1:]) if a != c) * 0.3
    if seed:
        quiet = solutions(b, n, target, k, 0)
        if quiet != [sol]:
            q += 2                    # the new tiles change the answer
    return q


def collect(seed, out, games):
    """One worker: `games` human-like games, at most one puzzle from each,
    written to `out` (a JSON line each) as they are found."""
    rng = random.Random(seed)
    n = 4
    perms = _perms(n)
    kept = []
    with open(out, "w", encoding="utf-8") as f:
        for _ in range(games):
            took = False
            for b in candidates(rng, n):
                if rng.random() > 0.15:          # spread over the game, not every board
                    continue
                mx = max(b)
                kinds = [0, rng.randrange(1, 1 << 31)]
                rng.shuffle(kinds)
                for target in (mx + 1, mx + 2):
                    if target - mx == 2 and mx < 5:
                        continue
                    for sd in kinds:
                        k = shortest(b, n, target, 6, sd)
                        if k is None or k < 2:
                            continue
                        sols = solutions(b, n, target, k, sd)
                        if len(sols) != 1 or any(looks_like(b, o, perms) for o in kept):
                            continue
                        kept.append(b)
                        f.write(json.dumps({"b": b, "target": target, "k": k, "seed": sd, "sol": sols[0],
                                            "q": quality(b, n, target, k, sd, sols[0])}) + "\n")
                        f.flush()
                        took = True
                        break
                    if took:
                        break
                if took:
                    break                     # one puzzle from a game: never two alike


def collect_sure(seed, out, games):
    """A worker for 'sure' puzzles: from human-like games, boards where one
    first move is sure against any tile - and kept only if another move is
    a trap: it could work, but only with lucky tiles (or it is the biggest
    merge on the board)."""
    rng = random.Random(seed)
    n = 4
    perms = _perms(n)
    kept = []
    with open(out, "w", encoding="utf-8") as f:
        for _ in range(games):
            for b in candidates(rng, n):
                if rng.random() > 0.15:
                    continue
                if not 1 <= b.count(0) <= 6:
                    continue
                mx = max(b)
                found = None
                for target in (mx + 1, mx + 2):
                    if target - mx == 2 and mx < 5:
                        continue
                    sp = sure_puzzle(b, n, target)
                    if sp:
                        found = (target,) + sp
                        break
                if not found or any(looks_like(b, o, perms) for o in kept):
                    continue
                target, k, first = found
                legal = [d for d in B.DIRS if B.move(b, n, d)[0] is not b]
                greedy = max(legal, key=lambda d: B.move(b, n, d)[1])
                traps = [d for d in lucky_moves(b, n, target, k) if d != first]
                q = (2 if first != greedy else 0) + len(traps)
                if q < 2:
                    continue
                kept.append(b)
                f.write(json.dumps({"b": b, "target": target, "k": k, "seed": 0, "sure": True,
                                    "sol": [first], "q": q}) + "\n")
                f.flush()
                break                         # one puzzle from a game


# made by hand (and checked here like the rest): a sure puzzle sent in by a player
HAND = [{"board": [1024, 512, 64, 32, 16, 0, 512, 256, 8, 32, 16, 256, 2, 4, 8, 4], "target": 2048}]
SURE_PLAN = {2: 4, 3: 4}            # moves -> how many sure puzzles (the hand-made ones on top)


def level_of(p):
    """easy / mid / hard: by the moves, and a sure puzzle (random tiles) one step up."""
    if p.get("sure"):
        return "easy" if p["moves"] <= 2 else "mid"
    return "easy" if p["moves"] <= 3 else "mid" if p["moves"] == 4 else "hard"


def merge(files, show=False, seed=2049):
    """The best of every worker's finds, no two alike, cut to PLAN."""
    n = 4
    perms = _perms(n)
    pool = []
    for fn in files:
        with open(fn, encoding="utf-8") as f:
            pool += [json.loads(l) for l in f if l.strip()]
    for p in pool:
        p["b"] = tuple(p["b"])
    spool = [p for p in pool if p.get("sure")       # (a find from before a rule was added is checked again)
             and sure_puzzle(p["b"], n, p["target"]) == (p["k"], p["sol"][0])]
    pool = [p for p in pool if not p.get("sure")]
    pool.sort(key=lambda p: -p["q"])
    want = {(k, s): c for k, c0, c1 in PLAN for s, c in ((0, c0), (1, c1))}
    got = {key: [] for key in want}
    kept = []
    turns = _turns(n, perms)
    ways = {}                                     # (moves, the answer's shape) -> how many
    for p in pool:
        key = (p["k"], 1 if p["seed"] else 0)
        if key not in got or len(got[key]) >= want[key]:
            continue
        if p["q"] < 2:                            # its first move is the obvious one: no puzzle
            continue
        if any(looks_like(p["b"], o["b"], perms) or same_idea(p, o, perms, turns) for o in kept):
            continue
        # one way of solving (mirrors included) only so often in a group of
        # the same length: "right, down, left" eight times is one puzzle
        way = (p["k"], min(tuple(t[d] for d in p["sol"]) for t in turns))
        cap = {2: 4, 3: 6}.get(p["k"], 2)        # short ones have few shapes at all
        if ways.get(way, 0) >= cap:
            continue
        ways[way] = ways.get(way, 0) + 1
        kept.append(p)
        got[key].append(p)
    # sure puzzles: the hand-made ones, then the best found, after all the rest
    # (so adding them leaves the other puzzles as they were)
    sure = []
    for h in HAND:
        b = tuple(v.bit_length() - 1 if v else 0 for v in h["board"])
        sp = sure_puzzle(b, n, h["target"].bit_length() - 1)
        assert sp, "a hand-made puzzle that is not a sure puzzle: %r" % h
        sure.append({"b": b, "target": h["target"].bit_length() - 1, "k": sp[0], "seed": 0,
                     "sure": True, "sol": [sp[1]], "q": 9})
    spool.sort(key=lambda p: -p["q"])
    count = {}
    for p in spool:
        if count.get(p["k"], 0) >= SURE_PLAN.get(p["k"], 0):
            continue
        if any(looks_like(p["b"], o["b"], perms) for o in kept + sure):
            continue
        count[p["k"]] = count.get(p["k"], 0) + 1
        sure.append(p)
    puzzles = []
    for k, c0, c1 in PLAN:
        quiet, tiles = list(got[(k, 0)]), list(got[(k, 1)])
        last = None
        while quiet or tiles:
            # quiet and with tiles in turn (quiet first), and never the same
            # shape of answer twice in a row when another one is there
            lst = quiet if (len(puzzles) % 2 == 0 and quiet) or not tiles else tiles
            way = lambda q: min(tuple(t[d] for d in q["sol"]) for t in turns)
            j = next((i for i, q in enumerate(lst) if way(q) != last), 0)
            p = lst.pop(j)
            last = way(p)
            puzzles.append({"n": n, "board": [1 << v if v else 0 for v in p["b"]],
                            "target": 1 << p["target"], "moves": p["k"],
                            "solution": [B.DIR_NAMES[d] for d in p["sol"]],
                            "spawn": p["seed"], "q": round(p["q"], 1)})
    for p in sure:
        puzzles.append({"n": n, "board": [1 << v if v else 0 for v in p["b"]],
                        "target": 1 << p["target"], "moves": p["k"],
                        "solution": [B.DIR_NAMES[d] for d in p["sol"]],
                        "spawn": 0, "sure": True, "q": round(p["q"], 1)})
    # three levels; in each, every kind mixed (quiet, falling tiles, sure),
    # never the same kind or the same shape of answer twice in a row if avoidable
    rng = random.Random(seed)
    names = {nm: d for d, nm in enumerate(B.DIR_NAMES)}
    shape = lambda q: min(tuple(t[names[d]] for d in q["solution"]) for t in turns)
    kind = lambda q: "sure" if q.get("sure") else "tiles" if q["spawn"] else "quiet"
    ordered = []
    for lv in ("easy", "mid", "hard"):
        # each kind spread over the whole level (its i-th of m near i/m), shuffled
        keyed = []
        for kd in ("quiet", "tiles", "sure"):
            same = [q for q in puzzles if level_of(q) == lv and kind(q) == kd]
            rng.shuffle(same)
            keyed += [((i + rng.uniform(0.15, 0.85)) / len(same), q) for i, q in enumerate(same)]
        group = [q for _, q in sorted(keyed, key=lambda kq: kq[0])]
        for i in range(1, len(group) - 1):     # the same answer twice in a row: swap the second on
            if shape(group[i]) == shape(group[i - 1]):
                group[i], group[i + 1] = group[i + 1], group[i]
        for q in group:
            q["level"] = lv
        ordered += group
    puzzles = ordered
    for p in puzzles:
        p["id"] = puzzle_id(p)
    print("pool:", len(pool), {"%d%s" % (k, "+" if s else ""): "%d/%d" % (len(v), want[(k, s)])
                               for (k, s), v in got.items()}, "-> puzzles", len(puzzles))
    if show:
        for i, p in enumerate(puzzles, 1):
            print("#%d  %s  %d moves -> %d  %s  %s  q=%s" % (i, p["level"], p["moves"], p["target"],
                                                        "sure" if p.get("sure") else
                                                        "with tiles" if p["spawn"] else "quiet",
                                                        p["solution"], p["q"]))
            for r in range(n):
                print("    " + " ".join("%5s" % (v or ".") for v in p["board"][r * n:(r + 1) * n]))
    for p in puzzles:
        del p["q"]
    data = json.dumps(puzzles, ensure_ascii=False)
    head = "2049 puzzles - generated by tools/make_puzzles.py (seed %d); do not edit by hand." % seed
    with open(os.path.join(ROOT, "puzzles2049.py"), "w", encoding="utf-8", newline="\n") as f:
        # the JSON as is is Python too - with true / false as Python names
        f.write('# -*- coding: utf-8 -*-\n"""%s"""\ntrue, false = True, False\nPUZZLES = %s\n' % (head, data))
    with open(os.path.join(ROOT, "puzzles2049.js"), "w", encoding="utf-8", newline="\n") as f:
        f.write("/* %s */\nwindow.PUZZLES = %s;\n" % (head, data))


def main():
    """python tools/make_puzzles.py [seed] [--workers 10] [--games 40] [--show]
    Workers run side by side (one per core), each from its own seed; their
    finds go to tools/puzzle_pool/ and are merged into the puzzle files."""
    import subprocess
    a = sys.argv[1:]
    if a and a[0] == "--worker":
        collect(int(a[1]), a[2], int(a[3]))
        return
    if a and a[0] == "--sure-worker":
        collect_sure(int(a[1]), a[2], int(a[3]))
        return
    if a and a[0] == "--merge":
        merge([x for x in a[1:] if not x.startswith("--")], "--show" in a)
        return
    def opt(name, d):
        return int(a[a.index(name) + 1]) if name in a else d
    seed = int(a[0]) if a and not a[0].startswith("--") else 2049
    workers, games = opt("--workers", 10), opt("--games", 40)
    pool_dir = os.path.join(ROOT, "tools", "puzzle_pool")
    os.makedirs(pool_dir, exist_ok=True)
    sure = "--sure" in a                  # look for sure puzzles only (the rest stay as found)
    files = [os.path.join(pool_dir, "%s%d_w%d.jsonl" % ("u" if sure else "s", seed, i)) for i in range(workers)]
    procs = [subprocess.Popen([sys.executable, os.path.abspath(__file__), "--sure-worker" if sure else "--worker",
                               str(seed * 1000 + i), files[i], str(games)]) for i in range(workers)]
    for p in procs:
        p.wait()
    # every run so far (another seed adds to the pool, it does not replace it)
    merge(sorted(os.path.join(pool_dir, f) for f in os.listdir(pool_dir) if f.endswith(".jsonl")),
          "--show" in a, seed)


if __name__ == "__main__":
    main()
