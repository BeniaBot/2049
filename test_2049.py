# -*- coding: utf-8 -*-
"""Tests for 2049 (game) and brain2049 (its thinking engine).

Run:  python test_2049.py
The game module is imported headless (SDL dummy drivers); no window opens
and the user's real config in %APPDATA%\\2049 is never touched (every test
that saves points the config and game files at a temp folder).
"""
import copy
import importlib.util
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

_HERE = os.path.dirname(os.path.abspath(__file__))
_GAME_PY = os.path.join(_HERE, "2049.py")
sys.path.insert(0, _HERE)

spec_ = importlib.util.spec_from_file_location("game2049", _GAME_PY)
g = importlib.util.module_from_spec(spec_)
spec_.loader.exec_module(g)
# no pilot window in the tests: the plane opens the panel in the game (a test
# that wants the window puts a stand-in for it)
g.pilotlink.find_exe = lambda *a: None
import brain2049 as B  # noqa: E402

_TMP = tempfile.mkdtemp(prefix="2049_tests_")
g.CONFIG_PATH = os.path.join(_TMP, "2049_config.json")
g.GAME_PATH = os.path.join(_TMP, "2049_game.json")
_REAL_UPDATE_CHECK = g.Game._start_update_check      # TestUpdates uses it
g.Game._start_update_check = lambda self: setattr(self, "update_status", "error")

import pygame  # noqa: E402


def board(rows):
    """Build a game Board directly from a list of rows."""
    b = g.Board(len(rows))
    b.grid = [list(r) for r in rows]
    return b


def ana(rows):
    return B.Analysis.of_grid(rows)


Z = [0, 0, 0, 0]


# ===========================================================================
#  Movement
# ===========================================================================
class TestMovement(unittest.TestCase):
    def test_left_merge_and_score(self):
        b = board([[2, 2, 4, 0], Z, Z, Z])
        changed, anims, merges = b.move("left")
        self.assertTrue(changed)
        self.assertEqual(b.grid[0], [4, 4, 0, 0])
        self.assertEqual(b.score, 4)
        self.assertIn((0, 0, 4), merges)

    def test_merge_once_rule(self):
        b = board([[2, 2, 2, 2], Z, Z, Z])
        changed, _, merges = b.move("left")
        self.assertTrue(changed)
        self.assertEqual(b.grid[0], [4, 4, 0, 0])   # NOT [8,0,0,0]
        self.assertEqual(b.score, 8)
        self.assertEqual(sorted(merges), [(0, 0, 4), (0, 1, 4)])

    def test_brain_moves_match_the_game(self):
        """The brain must see exactly the board the player gets."""
        rng = random.Random(7)
        for n in (4, 5, 6):
            for _ in range(150):
                rows = [[rng.choice([0, 0, 2, 4, 8, 16, 32]) for _ in range(n)]
                        for _ in range(n)]
                for d in B.DIR_NAMES:
                    gb = board(rows)
                    changed, _, _ = gb.move(d)
                    rb, gain = B.move(B.to_ranks(rows)[0], n, B.NAME_TO_DIR[d])
                    self.assertEqual(B.to_grid(rb, n), gb.grid)
                    self.assertEqual(gain, gb.score)


# ===========================================================================
#  The brain: what is stuck, what is dangerous
# ===========================================================================
class TestStuck(unittest.TestCase):
    """Positions judged by a human player first; the brain must agree."""

    def test_small_tile_stole_the_corner(self):
        # the 4 sits in the 1024's corner: the most common real stuck tile,
        # and the one the old detector always missed
        a = ana([[4, 2, 8, 2], [32, 4, 16, 0], [256, 64, 8, 8], [4, 1024, 4, 4]])
        self.assertEqual(a.problem, 12)
        self.assertIn(12, a.stuck)

    def test_two_in_the_512_corner(self):
        a = ana([[2, 512, 64, 4], [0, 32, 8, 16], [0, 8, 4, 4], [2, 0, 0, 0]])
        self.assertEqual(a.problem, 0)

    def test_blocker_between_equal_pair(self):
        a = ana([[128, 2, 0, 128], Z, Z, Z])
        self.assertEqual(a.problem, 1)

    def test_dip_in_the_top_row(self):
        a = ana([[256, 4, 64, 8], [16, 32, 8, 2], [2, 4, 2, 0], Z])
        self.assertEqual(a.problem, 1)
        self.assertIn(1, a.stuck)

    def test_calm_boards_have_nothing_stuck(self):
        for rows in ([[2, 0, 0, 0], Z, Z, [0, 0, 0, 4]],
                     [[2, 2, 4, 4], [8, 8, 16, 16], [32, 32, 64, 64],
                      [128, 128, 256, 256]],
                     [[256, 128, 64, 32], [2, 4, 8, 16], [0, 0, 0, 2], Z]):
            a = ana(rows)
            self.assertIsNone(a.problem, rows)
            self.assertEqual(a.stuck, set(), rows)

    def test_stuck_only_names_low_tiles(self):
        # removing the 256 helps too, but nobody calls a 256 "stuck" at 1024
        a = ana([[4, 2, 8, 2], [32, 4, 16, 0], [256, 64, 8, 8], [4, 1024, 4, 4]])
        self.assertNotIn(8, a.stuck)

    def test_game_assist_removes_the_right_tile(self):
        b = board([[2, 512, 64, 4], [0, 32, 8, 16], [0, 8, 4, 4], [2, 0, 0, 0]])
        self.assertEqual(b.remove_stuck_low(), (0, 0))
        self.assertEqual(b.grid[0][0], 0)

    def test_chain_breaker(self):
        b, n = B.to_ranks([[256, 4, 64, 8], Z, Z, Z])
        self.assertTrue(B.chain_breaker(b, n, 1))
        b, n = B.to_ranks([[256, 64, 4, 8], Z, Z, Z])   # 64 > 4 < 8: a dip
        self.assertTrue(B.chain_breaker(b, n, 2))
        b, n = B.to_ranks([[256, 64, 4, 2], Z, Z, Z])
        self.assertFalse(B.chain_breaker(b, n, 2))      # descending: fine


class TestSurvival(unittest.TestCase):
    def test_dead_board(self):
        b, n = B.to_ranks([[2, 4, 2, 4], [4, 2, 4, 2], [2, 4, 2, 4], [4, 2, 4, 2]])
        self.assertEqual(B.survival(b, n, 3), 0.0)

    def test_open_board_is_safe(self):
        b, n = B.to_ranks([[2, 0, 0, 0], Z, Z, [0, 0, 0, 4]])
        self.assertEqual(B.survival(b, n, 3), 1.0)

    def test_trap_is_seen(self):
        # 'right' kills you here, 'left' is safe: the classic way games die
        a = ana([[2, 8, 2, 8], [16, 32, 16, 4], [8, 64, 128, 2], [16, 32, 0, 4]])
        self.assertIn(B.RIGHT, a.deadly)
        self.assertNotIn(a.safest(), a.deadly)
        self.assertGreater(a.safety[a.safest()], 0.9)


class TestSearch(unittest.TestCase):
    def test_plays_a_real_game(self):
        """A short self-play: the engine must reach 256 quickly (a random
        player rarely does) - proof the search and evaluation make sense."""
        rng = random.Random(3)
        n = 4
        b = tuple([0] * 16)

        def spawn(b):
            cells = [i for i, x in enumerate(b) if x == 0]
            l = list(b)
            l[rng.choice(cells)] = 2 if rng.random() < 0.1 else 1
            return tuple(l)
        b = spawn(spawn(b))
        for _ in range(300):
            d = B.best_move(b, n, 1)
            if d is None:
                break
            b, _ = B.move(b, n, d)
            b = spawn(b)
        self.assertGreaterEqual(max(b), 8)               # 256+

    def test_best_spawn_respects_the_rules(self):
        b, n = B.to_ranks([[0, 0, 0, 0], Z, [0, 0, 0, 4], [64, 32, 16, 8]])
        i, r = B.best_spawn(b, n, ranks=(1,), cells=[0, 3, 8])
        self.assertIn(i, [0, 3, 8])
        self.assertEqual(r, 1)


# ===========================================================================
#  The coach
# ===========================================================================
def ident(rows):
    """moved map for a board where nothing moved (tests feed boards directly)."""
    n = len(rows)
    return {r * n + c: (r * n + c, False) for r in range(n) for c in range(n)
            if rows[r][c]}


class FitsOnly:
    """A board with just what general_fits looks at (no search: cheap)."""
    def __init__(self, b, n=4):
        self.b, self.n = tuple(b), n
        self.max_rank, self.empties = max(b), b.count(0)
        self.corner = B.max_in_corner(self.b, n)


class TestCoach(unittest.TestCase):
    STUCK = [[256, 4, 64, 8], [16, 32, 8, 2], [2, 4, 2, 0], Z]

    def fresh(self, rows):
        c = B.Coach()
        c.opened = True
        c.habit = 1.0              # a player who keeps the corner
        c.new_game(ana(rows))
        c.current = None           # mid-game: the opening tip is long gone
        c.open_shown = set(B.OPEN_TIPS)   # ...and the general ones said: these
        return c                          # tests are about the board itself

    def test_stuck_waits_one_move_then_names_the_tile(self):
        calm = [[256, 64, 8, 4], [16, 32, 8, 2], [2, 4, 2, 0], Z]
        c = self.fresh(calm)
        tip = c.on_move(B.LEFT, ident(self.STUCK), ana(self.STUCK))
        self.assertTrue(tip is None or tip.key != "tip_stuck")   # no flicker tips
        tip = c.on_move(B.LEFT, ident(self.STUCK), ana(self.STUCK))
        self.assertIsNotNone(tip)
        self.assertEqual(tip.key, "tip_stuck_chain")
        self.assertEqual(tip.params, {"value": 4, "big": 256, "place": "edge_top"})

    def test_messy_board_gets_no_stuck_tip(self):
        # a player's screenshot (19.11): the 64 sits in the middle, boxed in;
        # calling 'the 8 in the right column' stuck was nonsense
        board = [[4, 16, 2, 4], [8, 4, 64, 8], [4, 16, 4, 2], [2, 0, 0, 0]]
        self.assertEqual(ana(board).stuck, set())
        c = self.fresh(board)
        for _ in range(3):
            tip = c.on_move(B.LEFT, ident(board), ana(board))
            self.assertTrue(tip is None or not tip.key.startswith("tip_stuck"))

    def test_blocker_between_equal_pair_is_named_as_such(self):
        board = [[256, 2, 256, 128], [8, 4, 16, 32], [0, 4, 32, 4], [2, 0, 0, 2]]
        c = self.fresh(board)
        c.on_move(B.LEFT, ident(board), ana(board))
        tip = c.on_move(B.LEFT, ident(board), ana(board))
        self.assertEqual(tip.key, "tip_stuck_block")
        self.assertEqual((tip.params["value"], tip.params["big"]), (2, 256))

    def test_corner_goal_only_when_one_move_does_it(self):
        off = [[8, 16, 4, 4], [4, 32, 8, 32], [2, 16, 64, 4], [2, 8, 128, 0]]
        c = self.fresh(off)
        tip = None
        for _ in range(B.OFF_CORNER_MOVES + 1):
            tip = c.on_move(B.UP, ident(off), ana(off)) or tip
        self.assertIsNotNone(tip)
        self.assertEqual(tip.key, "tip_corner_goal")
        self.assertEqual(tip.params, {"value": 128})      # names no move
        self.assertEqual(B.Coach._ways_back(ana(off)), [B.RIGHT])

    def test_trap_tip_points_to_safety_and_expires(self):
        trap = [[2, 8, 2, 8], [16, 32, 16, 4], [8, 64, 128, 2], [16, 32, 0, 4]]
        c = self.fresh([[2, 0, 0, 0], Z, Z, Z])
        a = ana(trap)
        tip = c.on_move(B.UP, ident(trap), a)
        self.assertEqual(tip.key, "tip_trap")
        self.assertEqual(tip.params["dir"], a.safest())
        self.assertIn(B.RIGHT, tip.params["bad"])
        calm = [[2, 0, 0, 0], Z, Z, [0, 0, 0, 4]]
        tip = c.on_move(B.LEFT, ident(calm), ana(calm))
        self.assertIsNone(tip)                       # gone the moment it is stale

    def test_no_praise_for_what_a_cheat_did(self):
        c = self.fresh(self.STUCK)
        c.on_move(B.LEFT, ident(self.STUCK), ana(self.STUCK))
        c.on_move(B.LEFT, ident(self.STUCK), ana(self.STUCK))   # told
        freed = [[256, 0, 64, 8], [16, 32, 8, 2], [2, 4, 2, 0], Z]
        moved = ident(self.STUCK)
        moved[1] = (1, True)
        tip = c.on_move(B.LEFT, moved, ana(freed), cheated=True)
        self.assertTrue(tip is None or tip.key != "tip_good_freed")

    def real_move(self, rows, d, spawn_at):
        """Play a real move: (moved map, board after move + a 2 at spawn_at)."""
        gb = board(rows)
        _, anims, _ = gb.move(d)
        n = gb.size
        moved = {a["from"][0] * n + a["from"][1]:
                 (a["to"][0] * n + a["to"][1], a["merged"]) for a in anims}
        gb.grid[spawn_at[0]][spawn_at[1]] = 2
        return moved, gb.grid

    def test_corner_lost_when_it_clearly_mattered(self):
        # left keeps the 64 in its corner; the player swipes right anyway,
        # and that costs a lot here (0.6 units)
        before = [[2, 4, 8, 0], [4, 8, 16, 2], [8, 16, 32, 0], [64, 32, 8, 0]]
        c = self.fresh(before)
        moved, after = self.real_move(before, "right", (0, 0))
        tip = c.on_move(B.RIGHT, moved, ana(after))
        self.assertIsNotNone(tip)
        # one move (left) brings it straight back: the tip says so (3.12)
        self.assertEqual(tip.key, "tip_corner_back")
        self.assertEqual(tip.params, {"value": 64})       # names no move

    def test_new_top_tile_made_outside_the_corner_is_named_so(self):
        # the two 64s merge to the LEFT: the new 128 never was in a corner,
        # so the tip must not say it "left" one (seen in a review game)
        before = [[4, 4, 64, 64], [0, 2, 4, 2], [0, 2, 2, 16], [0, 0, 0, 2]]
        c = self.fresh(before)
        moved, after = self.real_move(before, "left", (3, 3))
        tip = c.on_move(B.LEFT, moved, ana(after))
        self.assertIsNotNone(tip)
        self.assertEqual(tip.key, "tip_corner_made")
        self.assertEqual(tip.params, {"value": 128})
        # the same with two 128s: a first 256 - the milestone is said first
        # (the way back comes up a move or two later: tip_corner_goal)
        before = [[4, 4, 128, 128], [0, 2, 4, 2], [0, 2, 2, 16], [0, 0, 0, 2]]
        c = self.fresh(before)
        moved, after = self.real_move(before, "left", (3, 3))
        self.assertEqual(c.on_move(B.LEFT, moved, ana(after)).key, "tip_good_record")

    def test_general_order_tip_when_big_tiles_spread_out(self):
        spread = [[0, 0, 0, 64], [0, 0, 2, 4], [0, 2, 4, 8], [256, 4, 8, 2]]
        tidy = [[0, 0, 0, 2], [0, 0, 2, 4], [64, 2, 4, 8], [256, 128, 8, 2]]
        self.assertTrue(B.big_tiles_scattered(*B.to_ranks(spread)))
        self.assertFalse(B.big_tiles_scattered(*B.to_ranks(tidy)))
        c = self.fresh(spread)
        tips = [c.on_move(B.LEFT, ident(spread), ana(spread)) for _ in range(B.SCATTER_MOVES)]
        self.assertEqual([t.key if t else None for t in tips][-1], "tip_hint_order")
        self.assertTrue(all(t is None for t in tips[:-1]))      # not a passing moment
        self.assertIsNone(c.on_move(B.LEFT, ident(tidy), ana(tidy)))   # gone once tidy

    def test_way_back_is_the_same_tile_not_a_new_one(self):
        # only two 32s merging could put "a 64" into a corner - the 64 itself
        # cannot get there, so no "you can get your 64 back" (review game)
        rows = [[0, 0, 2, 0], [2, 2, 4, 0], [2, 4, 8, 32], [4, 32, 64, 32]]
        a = ana(rows)
        self.assertTrue(a.keeps_corner(B.UP))
        self.assertFalse(a.brings_max_to_corner(B.UP))
        self.assertEqual(B.Coach._ways_back(a), [])

    def test_two_top_tiles_get_no_corner_talk(self):
        # review round 4, both judged wrong by the referee: with two 128s
        # "the 2 took the 128's corner" means nothing...
        now = [[2, 32, 2, 64], [4, 16, 8, 128], [2, 0, 2, 4], [0, 2, 128, 2]]
        b, n = B.to_ranks(now)
        self.assertIsNone(B.stuck_kind(b, n, 15))
        # ...and leaving the corner to bring the two 128s together was right
        before = [[2, 16, 64, 128], [16, 8, 32, 8], [4, 16, 128, 2], [4, 8, 4, 2]]
        c = self.fresh(before)
        moved, after = self.real_move(before, "down", (0, 3))
        tip = c.on_move(B.DOWN, moved, ana(after))
        self.assertTrue(tip is None or not tip.key.startswith("tip_corner"))

    def test_warning_after_a_burst_of_fast_moves(self):
        # moves too fast to analyse one by one end in a resync; if the board
        # it lands on is a trap, the pause is exactly when to say so
        trap = [[2, 8, 2, 8], [16, 32, 16, 4], [8, 64, 128, 2], [16, 32, 0, 4]]
        c = self.fresh([[2, 0, 0, 0], Z, Z, Z])
        a = ana(trap)
        c.resync(a)
        self.assertIsNotNone(c.current)
        self.assertEqual(c.current.key, "tip_trap")
        self.assertEqual(c.current.params["dir"], a.safest())
        calm = [[2, 0, 0, 0], Z, Z, [0, 0, 0, 4]]
        c.resync(ana(calm))
        self.assertTrue(c.current is None or c.current.key != "tip_trap")
        # and the JS port says exactly the same
        js = ("const B=require(%r);const c=new B.Coach();c.newGame(B.Analysis.ofGrid(%s,true));"
              "const a=B.Analysis.ofGrid(%s,true);c.resync(a);"
              "console.log(JSON.stringify([c.current.key,c.current.params]))"
              % (os.path.join(_HERE, "brain2049.js").replace("\\", "/"),
                 json.dumps([[2, 0, 0, 0], Z, Z, Z]), json.dumps(trap)))
        try:
            out = subprocess.run(["node", "-e", js], capture_output=True, text=True,
                                 timeout=60).stdout.strip()
        except FileNotFoundError:
            self.skipTest("node not installed")
        key, params = json.loads(out)
        self.assertEqual(key, "tip_trap")
        self.assertEqual(params["dir"], a.safest())
        self.assertEqual(params["bad"], a.deadly)

    def test_no_tip_once_the_game_is_over(self):
        start = [[2, 4, 2, 4], [4, 2, 4, 2], [2, 4, 2, 4], [4, 2, 4, 0]]
        dead = [[2, 4, 2, 4], [4, 2, 4, 2], [2, 4, 2, 4], [4, 2, 4, 2]]
        c = self.fresh(start)
        self.assertIsNone(c.on_move(B.LEFT, ident(dead), ana(dead)))
        self.assertIsNone(c.current)

    def test_corner_exit_that_hardly_matters_is_not_blamed(self):
        # an early, open board: leaving the corner costs only 0.15 units -
        # in the calibration that is where the referee once found the exit
        # to have been the better move
        before = [[2, 4, 0, 0], [4, 8, 0, 2], [8, 16, 0, 0], [64, 32, 0, 0]]
        c = self.fresh(before)
        moved, after = self.real_move(before, "right", (0, 0))
        tip = c.on_move(B.RIGHT, moved, ana(after))
        self.assertTrue(tip is None or tip.key != "tip_corner_lost")

    def test_forced_corner_loss_is_not_blamed(self):
        # every column and row is packed left: right is the ONLY move
        before = [[2, 4, 0, 0], [4, 8, 0, 0], [8, 16, 0, 0], [64, 32, 0, 0]]
        c = self.fresh(before)
        moved, after = self.real_move(before, "right", (0, 0))
        tip = c.on_move(B.RIGHT, moved, ana(after))
        self.assertTrue(tip is None or tip.key != "tip_corner_lost")

    def test_a_general_tip_opens_every_game_and_each_game_differently(self):
        start = ana([[2, 0, 0, 0], Z, Z, Z])
        c = B.Coach()
        c.new_game(start)
        self.assertEqual(c.current.key, "tip_open")        # the very first: a corner
        c.shown(c.current)                                 # (the screen showed it)
        opens = []
        for _ in range(4):                                 # the corner not kept
            c.counted_moves, c.corner_moves = 40, 8
            c.new_game(start)
            opens.append(c.current.key)
            self.assertTrue(B.general_fits(c.current.key, start))
            c.shown(c.current)
        self.assertEqual(len(set(opens)), 4)               # the round goes on
        for _ in range(len(B.OPEN_TIPS)):                  # the corner kept: never it
            c.counted_moves, c.corner_moves = 40, 36
            c.new_game(start)
            self.assertNotEqual(c.current.key, "tip_open")
            c.shown(c.current)

    def test_a_tip_never_shown_is_not_taken_as_said(self):
        # fast play (20.11): the coach chose 'keep your corner's row full',
        # it never reached the screen, and 'like a snake' (which builds on
        # it) came anyway. Only what the screen showed counts as said
        start = ana([[2, 0, 0, 0], Z, Z, Z])
        c = B.Coach()
        c.new_game(start)                                  # chosen, never shown...
        self.assertEqual(c.taught, set())
        c.new_game(start)
        self.assertEqual(c.current.key, "tip_open")        # ...so it is chosen again
        c.shown(c.current)
        self.assertEqual(c.taught, {"tip_open"})
        c.new_game(start)
        self.assertEqual(c.current.key, "tip_g_merge")     # and now the course goes on
        # a habit tip that reached the screen teaches its general twin
        c.shown(B.Tip("tip_hint_dirs", B.PRIO_HINT, 0, kind="info"))
        self.assertIn("tip_open_dirs", c.taught)
        self.assertIn("tip_open_dirs", c.open_shown)

    def test_general_tips_often_early_never_twice_in_a_game(self):
        calm = [[2, 4, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]]
        full = [[2, 4, 8, 2], [4, 8, 2, 4], [8, 64, 4, 0], [128, 32, 16, 0]]
        c = B.Coach()
        c.new_game(ana(calm))                      # opening tip at move 0
        c.shown(c.current)                         # (a screen that shows every tip)
        at, keys = [0], [c.current.key]
        for m in range(1, 300):
            rows = calm if m < 40 else full        # a board that fills up later
            a = ana(rows)
            tip = c.on_move(B.LEFT, ident(rows), a)
            if tip is not None and tip.born == m:
                c.shown(tip)
            if tip is not None and tip.key in B.OPEN_TIPS and tip.born == m:
                for need in B.PREREQ.get(tip.key, ()):          # after what it builds on
                    self.assertIn(need, keys)
                at.append(m)
                keys.append(tip.key)
                self.assertTrue(B.general_fits(tip.key, a))      # fits the board it is said on
            c.dismiss()                            # as the screen does after a while
        self.assertEqual(len(keys), len(set(keys)))             # never twice in a game
        self.assertEqual(keys[:4], ["tip_open", "tip_g_merge", "tip_open_dirs", "tip_g_look"])
        self.assertGreaterEqual(len([m for m in at if m <= B.EARLY_MOVES]), 4)
        self.assertIn("tip_g_fill", keys)          # said once the board filled up
        self.assertNotIn("tip_g_fill", keys[:4])   # ...and not while it was empty

    def test_habit_tips_at_most_twice_a_game(self):
        rows = [[2, 4, 0, 0], [4, 16, 2, 0], [8, 2, 0, 0], [2, 0, 0, 0]]
        c = self.fresh(rows)
        told = 0
        for m in range(1, 300):
            d = (B.LEFT, B.UP, B.RIGHT, B.DOWN)[m % 4]       # all four, all game
            tip = c.on_move(d, ident(rows), ana(rows))
            if tip is not None and tip.key == "tip_hint_dirs" and tip.born == m:
                told += 1
            c.dismiss()
        self.assertEqual(told, B.HINT_MAX)

    def test_a_general_tip_never_holds_back_a_tip_about_a_move(self):
        calm = [[2, 4, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]]
        c = B.Coach()
        c.new_game(ana(calm))
        general = None
        for m in range(1, 40):
            tip = c.on_move(B.LEFT, ident(calm), ana(calm))
            if tip is not None and tip.key in B.OPEN_TIPS and tip.born == m:
                general = tip
                break
        self.assertIsNotNone(general)
        self.assertIsNone(c.last_any)              # it left GAP alone: the next move,
        self.assertTrue(c._ready("tip_corner_lost"))   # a tip about it may speak

    def test_tips_come_after_the_ones_they_build_on(self):
        # the player (20.11): the game opened with tips that made no sense
        # before the basic ones were said. Over many games and all kinds of
        # boards: the basics first, and a tip only after all it builds on
        rng = random.Random(11)

        def some_board(step):
            top = min(11, 1 + step // 4 + rng.randint(0, 2))
            b = [0] * 16
            for i, cell in enumerate(rng.sample(range(16), rng.randint(2, 15))):
                b[cell] = top if i == 0 else rng.randint(1, max(1, top - 1))
            return FitsOnly(b)
        c = B.Coach()
        heard = set()
        for game in range(12):
            keeps = game % 4 == 3                        # some games the corner held
            c.counted_moves, c.corner_moves = 40, (36 if keeps else 8)
            c.new_game(some_board(0))
            said = []
            if c.current is not None:
                c.shown(c.current)
                said.append(c.current.key)
            for step in range(1, 60):
                k = c._next_general(some_board(step))
                if k is not None:
                    c.shown(B.Tip(k, B.PRIO_OPEN, step, kind="info"))
                    said.append(k)
            if game == 0:
                self.assertEqual(said[:4], ["tip_open", "tip_g_merge", "tip_open_dirs", "tip_g_look"])
            for k in said:
                for need in B.PREREQ.get(k, ()):
                    self.assertTrue(need in heard or (need == "tip_open" and c.habit >= B.OPEN_KEEP),
                                    (game, k, need))
                heard.add(k)
        self.assertEqual(heard, set(B.OPEN_TIPS))       # and the whole course gets said

    def test_same_words_as_a_habit_tip_count_once(self):
        # "pick one direction and avoid it" is a general tip and also the
        # tip for a player who uses all four: either one teaches it...
        rows = [[2, 4, 0, 0], [4, 16, 2, 0], [8, 2, 0, 0], [2, 0, 0, 0]]
        c = self.fresh(rows)
        c.taught = set()
        tip = None
        for d in [B.LEFT, B.UP, B.RIGHT, B.DOWN] * 3:
            tip = c.on_move(d, ident(rows), ana(rows)) or tip
        self.assertEqual(tip.key, "tip_hint_dirs")
        c.shown(tip)
        self.assertIn("tip_open_dirs", c.taught)     # "the direction you chose to avoid" may follow
        # ...and once the general one was said, the same words do not come
        # back as the other a few moves later
        c = self.fresh(rows)
        c.shown(B.Tip("tip_open_dirs", B.PRIO_OPEN, 0, kind="info"))
        first = None
        for m in range(1, 40):
            tip = c.on_move((B.LEFT, B.UP, B.RIGHT, B.DOWN)[m % 4], ident(rows), ana(rows))
            if tip is not None and tip.key == "tip_hint_dirs" and first is None:
                first = m
            c.dismiss()
        self.assertIsNotNone(first)
        self.assertGreaterEqual(first, B.COOLDOWN["tip_hint_dirs"])

    def test_corner_tips_end_once_it_is_back_in_its_corner(self):
        # 'it left its corner' ends the move the tile is back - in BOTH
        # engines (the browser's lost this line once and kept the tip up,
        # hiding the praise for bringing it back; found 20.11 by parity_check)
        back = [[0, 0, 0, 64], [0, 0, 2, 4], [0, 2, 4, 8], [256, 4, 8, 2]]
        c = B.Coach()
        keys = ["tip_corner_lost", "tip_corner_made"]
        self.assertEqual([c.is_valid(B.Tip(k, 3, 0, {"value": 256}, max_moves=6), ana(back))
                          for k in keys], [False, False])
        js = ("const B=require(%r);const c=new B.Coach();const a=B.Analysis.ofGrid(%s,true);"
              "console.log(JSON.stringify(%s.map(k=>c.isValid(new B.Tip(k,3,0,{value:256},{maxMoves:6}),a))))"
              % (os.path.join(_HERE, "brain2049.js").replace("\\", "/"), json.dumps(back), json.dumps(keys)))
        try:
            out = subprocess.run(["node", "-e", js], capture_output=True, text=True,
                                 timeout=60).stdout.strip()
        except FileNotFoundError:
            self.skipTest("node not installed")
        self.assertEqual(json.loads(out), [False, False])

    def test_a_tip_is_kept_while_still_true(self):
        # what the screen may keep showing for a few seconds of fast play
        c = B.Coach()
        spread = ana([[0, 0, 0, 64], [0, 0, 2, 4], [0, 2, 4, 8], [256, 4, 8, 2]])
        self.assertTrue(c.still_true(B.Tip("tip_hint_order", 2, 0), spread))
        self.assertFalse(c.still_true(B.Tip("tip_trap", 5, 0, {"dir": 0, "bad": [1]}), spread))
        lost = B.Tip("tip_corner_lost", 3, 0, {"value": 256})
        self.assertTrue(c.still_true(lost, spread))        # what happened: a lesson
        goal = B.Tip("tip_corner_goal", 3, 0, {"value": 256})
        self.assertFalse(c.still_true(goal, spread))       # the 256 IS in its corner

    def test_beginner_directions_tip(self):
        # all four directions in turn, each at least twice in the last 12
        rows = [[2, 4, 0, 0], [4, 16, 2, 0], [8, 2, 0, 0], [2, 0, 0, 0]]
        c = self.fresh(rows)
        tip = None
        for d in [B.LEFT, B.UP, B.RIGHT, B.DOWN] * 3:
            tip = c.on_move(d, ident(rows), ana(rows)) or tip
        self.assertIsNotNone(tip)
        self.assertEqual(tip.key, "tip_hint_dirs")
        # a player who sticks to three directions never hears it
        c = self.fresh(rows)
        tips = [c.on_move(d, ident(rows), ana(rows)) for d in [B.LEFT, B.DOWN, B.RIGHT] * 4]
        self.assertTrue(all(t is None or t.key != "tip_hint_dirs" for t in tips))
        # nor one whose top tile held its corner all along (the tip would
        # promise what already is)
        held = [[16, 4, 0, 0], [4, 2, 2, 0], [8, 2, 0, 0], [2, 0, 0, 0]]
        c = self.fresh(held)
        tips = [c.on_move(d, ident(held), ana(held)) for d in [B.LEFT, B.UP, B.RIGHT, B.DOWN] * 3]
        self.assertTrue(all(t is None or t.key != "tip_hint_dirs" for t in tips))

    def test_a_burst_of_moves_is_followed_tile_by_tile(self):
        # three moves too fast to analyse one by one: the coach gets them as
        # one step - tiles followed through all three (compose_moves)
        m1 = {0: (1, False), 5: (5, False)}
        m2 = {1: (2, False), 5: (6, True)}
        m3 = {2: (3, False), 6: (6, False)}
        both = B.compose_moves(B.compose_moves(m1, m2), m3)
        self.assertEqual(both[0], (3, False))
        self.assertEqual(both[5], (6, True))
        # and the counters advance by the whole burst
        rows = [[0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0], [8, 4, 2, 128]]
        c = self.fresh(rows)
        c.on_move(B.LEFT, ident(rows), ana(rows), steps=5, dirs=[B.LEFT, B.UP] * 2 + [B.LEFT])
        self.assertEqual(c.move_no, 5)
        self.assertEqual(c.off_corner, 0)
        self.assertEqual(len(c.recent_dirs), 5)

    # ---- situations added 3.12.2026: each board was found in simulated
    #      games, the move is the one played there ---------------------------
    def played(self, before, d, spawn_at, best_ever=0):
        c = self.fresh(before)
        c.best_ever = best_ever
        moved, after = self.real_move(before, B.DIR_NAMES[d], spawn_at)
        return c, c.on_move(d, moved, ana(after))

    def test_review_names_the_merge_the_move_missed(self):
        # left leaves the two 128s apart; up joins them
        _, tip = self.played([[2, 4, 128, 256], [0, 4, 128, 16], [4, 8, 16, 8],
                              [4, 2, 4, 2]], B.LEFT, (1, 3))
        self.assertEqual(tip.key, "tip_review_merge")
        self.assertEqual((tip.params["dir"], tip.params["value"]), (B.UP, 128))
        self.assertEqual(tip.kind, "info")          # gold: a lesson, not a scolding

    def test_review_names_the_corner_row_the_move_opened(self):
        _, tip = self.played([[2, 8, 64, 128], [4, 32, 2, 2], [128, 16, 8, 2],
                              [2, 0, 4, 0]], B.LEFT, (1, 3))
        self.assertEqual(tip.key, "tip_review_row")
        self.assertEqual(tip.params["big"], 128)

    def test_review_names_the_space_the_move_wasted(self):
        _, tip = self.played([[2, 0, 2, 0], [64, 4, 32, 2], [2, 16, 4, 4],
                              [4, 4, 16, 64]], B.UP, (3, 1))
        self.assertEqual(tip.key, "tip_review_space")

    def test_review_without_a_simple_reason_still_names_the_move(self):
        _, tip = self.played([[0, 64, 32, 4], [0, 8, 2, 8], [2, 0, 4, 2],
                              [0, 0, 0, 0]], B.UP, (1, 0))
        self.assertEqual(tip.key, "tip_review_move")
        self.assertIn("dir", tip.params)

    def test_the_one_right_move_among_many_is_praised(self):
        _, tip = self.played([[0, 2, 0, 8], [128, 16, 64, 64], [4, 8, 16, 16],
                              [2, 2, 8, 128]], B.UP, (3, 0))
        self.assertEqual(tip.key, "tip_good_precise")
        self.assertEqual(tip.kind, "praise")

    def test_forced_out_of_the_corner_is_no_blame(self):
        # left and up do nothing; right and down both move the 128 out
        _, tip = self.played([[128, 16, 8, 0], [16, 4, 2, 0], [4, 2, 0, 0],
                              [0, 0, 0, 0]], B.DOWN, (0, 1))
        self.assertEqual(tip.key, "tip_corner_forced")
        self.assertEqual(tip.params["value"], 128)
        self.assertEqual(tip.kind, "info")

    def test_two_top_tiles_that_can_join_are_named(self):
        before = [[2, 0, 2, 128], [0, 0, 4, 128], [0, 0, 16, 16], [0, 4, 4, 8]]
        c = self.fresh(before)
        c.on_move(B.RIGHT, ident(before), ana(before))  # a pair, for a move already
        moved, after = self.real_move(before, "right", (0, 0))
        tip = c.on_move(B.RIGHT, moved, ana(after))
        self.assertEqual(tip.key, "tip_two_join")
        self.assertEqual(tip.params["value"], 128)

    def test_two_top_tiles_far_apart_are_named(self):
        rows = [[256, 4, 32, 8], [8, 16, 4, 2], [4, 256, 0, 0], [2, 4, 0, 0]]
        c = self.fresh(rows)
        a = ana(rows)
        tips = [c.on_move(B.LEFT, ident(rows), a) for _ in range(6)]
        self.assertIn(("tip_two_apart", 256),
                      [(t.key, t.params.get("value")) for t in tips if t])

    def test_record_praise_knows_the_players_own_best(self):
        before = [[0, 0, 4, 128], [2, 0, 4, 128], [0, 0, 0, 32], [0, 0, 8, 8]]
        # never made more than a 128: a first 256
        c, tip = self.played(before, B.UP, (0, 1), best_ever=7)
        self.assertEqual(tip.key, "tip_good_record")
        self.assertEqual((tip.params["value"], tip.params["prev"]), (256, 128))
        self.assertEqual(c.best_ever, 8)
        # a milestone goes before every lesson, never before a danger
        self.assertEqual(tip.prio, B.PRIO_MILESTONE)
        self.assertTrue(B.PRIO_STUCK < B.PRIO_MILESTONE < B.PRIO_DANGER)
        # made 256 before: the old best again; 2048 before: one more of many
        self.assertEqual(self.played(before, B.UP, (0, 1), best_ever=8)[1].params["prev"], 256)
        self.assertEqual(self.played(before, B.UP, (0, 1), best_ever=11)[1].params["prev"], 2048)
        # a brand-new player: prev 0; a game that does not count: no prev at all
        self.assertEqual(self.played(before, B.UP, (0, 1), best_ever=0)[1].params["prev"], 0)
        self.assertNotIn("prev", self.played(before, B.UP, (0, 1), best_ever=None)[1].params)

    def test_record_wordings_turn_per_tile(self):
        # the same 256 praised twice gets its next wording (n), whatever came between
        before = [[0, 0, 4, 128], [2, 0, 4, 128], [0, 0, 0, 32], [0, 0, 8, 8]]
        c, tip = self.played(before, B.UP, (0, 1), best_ever=11)
        self.assertEqual(tip.params["n"], 0)
        c.said["tip_good_record:512"] = 5
        c.new_game(ana(before))
        c.current = None
        moved, after = self.real_move(before, "up", (0, 1))
        self.assertEqual(c.on_move(B.UP, moved, ana(after)).params["n"], 1)

    def test_a_long_stay_in_the_corner_is_praised(self):
        rows = [[0, 0, 0, 0], [0, 0, 0, 2], [0, 2, 4, 8], [2, 8, 32, 128]]
        c = self.fresh(rows)
        a = ana(rows)
        tips = [c.on_move(B.LEFT, ident(rows), a) for _ in range(B.STREAK_EVERY)]
        self.assertEqual(tips[-1].key, "tip_good_streak")
        self.assertEqual(tips[-1].params["moves"], B.STREAK_EVERY)
        self.assertEqual(tips[-1].params["value"], 128)

    def test_a_new_best_score_is_praised_once(self):
        rows = [[0, 0, 0, 0], [0, 0, 0, 2], [0, 2, 4, 8], [2, 8, 32, 128]]
        c = self.fresh(rows)
        tip = c.on_move(B.LEFT, ident(rows), ana(rows), record_score=True)
        self.assertEqual(tip.key, "tip_good_best")
        self.assertEqual(tip.kind, "praise")

    def test_a_milestone_a_warning_pushed_aside_is_said_on_a_calm_board(self):
        # found at a human tempo: 'a new best score' on screen 0.3 s, then a
        # trap warning - and the praise was never said
        trap = [[2, 8, 2, 8], [16, 32, 16, 4], [8, 64, 128, 2], [16, 32, 0, 4]]
        calm = [[0, 0, 0, 0], [0, 0, 0, 2], [0, 2, 4, 8], [2, 8, 32, 128]]
        tight = [[2, 4, 8, 16], [32, 64, 128, 2], [0, 0, 0, 0], [4, 8, 16, 32]]

        def step(c, rows, rs=False):
            return c.on_move(B.LEFT, ident(rows), ana(rows), record_score=rs)
        # the same move: the warning first, the praise owed - said once the
        # board is open (on a tight one the next move may warn again: a flash)
        c = self.fresh(calm)
        self.assertIn(step(c, trap, True).key, B.URGENT_BOARD)
        tip = step(c, tight)
        self.assertTrue(tip is None or tip.key != "tip_good_best")
        self.assertEqual(step(c, calm).key, "tip_good_best")
        # on screen one move, then a warning took it down: said again - once
        c = self.fresh(calm)
        self.assertEqual(step(c, calm, True).key, "tip_good_best")
        self.assertIn(step(c, trap).key, B.URGENT_BOARD)
        self.assertEqual(step(c, calm).key, "tip_good_best")
        self.assertIn(step(c, trap).key, B.URGENT_BOARD)
        tip = step(c, calm)
        self.assertTrue(tip is None or tip.key != "tip_good_best")
        # too late: the board stayed dangerous past OWED_MOVES
        c = self.fresh(calm)
        step(c, trap, True)
        for _ in range(B.OWED_MOVES):
            step(c, trap)
        tip = step(c, calm)
        self.assertTrue(tip is None or tip.key != "tip_good_best")
        # an undo / assist in between: nothing owed from before it
        c = self.fresh(calm)
        step(c, trap, True)
        c.resync(ana(trap))
        tip = step(c, calm)
        self.assertTrue(tip is None or tip.key != "tip_good_best")
        # and the JS port says the same
        js = ("const B=require(%r);const q=B.Analysis.ofGrid(%s,true),t=B.Analysis.ofGrid(%s,true),out=[];"
              "const g=B.Analysis.ofGrid(%s,true);"
              "for(const seq of [[[t,true],[g,false],[q,false]],[[q,true],[t,false],[q,false],[t,false],[q,false]]]){"
              "const c=new B.Coach();c.newGame(q);"
              "for(const [a,rs] of seq){const tip=c.onMove(B.LEFT,new Map(),a,false,1,null,rs);"
              "out.push(tip?tip.key:null);}}"
              "console.log(JSON.stringify(out))"
              % (os.path.join(_HERE, "brain2049.js").replace("\\", "/"),
                 json.dumps(calm), json.dumps(trap), json.dumps(tight)))
        try:
            out = subprocess.run(["node", "-e", js], capture_output=True, text=True,
                                 timeout=60).stdout.strip()
        except FileNotFoundError:
            self.skipTest("node not installed")
        keys = json.loads(out)
        warn = [k in B.URGENT_BOARD for k in keys]
        self.assertEqual(warn, [True, False, False, False, True, False, True, False])
        self.assertNotEqual(keys[1], "tip_good_best")
        self.assertEqual([keys[2], keys[3], keys[5]], ["tip_good_best"] * 3)
        self.assertNotEqual(keys[7], "tip_good_best")

    def test_evil_and_far_cells(self):
        b = B.to_ranks([[4, 0, 0, 8], [16, 0, 32, 64], [128, 256, 0, 2], [2, 4, 8, 16]])[0]
        self.assertEqual(B.far_cells(b, 4), [2])          # (0,2): farthest from the 256
        worst = B.evil_cells(b, 4, 1)
        self.assertTrue(worst and all(b[i] == 0 for i in worst))
        self.assertEqual(B.evil_cells(b, 4, 1, cells=[5]), [5])

    def test_impossible_picks_the_cell_and_the_value(self):
        """Difficulty 'impossible' (brain.evil_spawns): the worst (cell, rank) of all, 2s and 4s;
        with one rank it is evil_cells; the JS port says the same; 5x5 too."""
        boards = [(B.to_ranks([[4, 0, 0, 8], [16, 0, 32, 64], [128, 256, 0, 2], [2, 4, 8, 16]])[0], 4),
                  (B.to_ranks([[2, 0, 0, 0], [4, 0, 0, 0], [2, 0, 0, 0], [4, 0, 0, 0]])[0], 4),
                  (B.to_ranks([[0, 2, 0, 0, 4], [0, 0, 8, 0, 0], [0, 0, 0, 0, 0], [16, 0, 0, 2, 0], [32, 64, 0, 0, 0]])[0], 5)]
        py = []
        for b, n in boards:
            pairs = B.evil_spawns(b, n)
            self.assertTrue(pairs and all(b[i] == 0 and r in (1, 2) for i, r in pairs))
            for r in (1, 2):
                self.assertEqual([i for i, _ in B.evil_spawns(b, n, (r,))], B.evil_cells(b, n, r))
            py.append(sorted([i, r] for i, r in pairs))
        js = ("const B=require(%r);const bs=%s;"
              "console.log(JSON.stringify(bs.map(([b,n])=>B.evilSpawns(b,n).sort((x,y)=>x[0]-y[0]||x[1]-y[1]))))"
              % (os.path.join(_HERE, "brain2049.js").replace("\\", "/"), json.dumps([[list(b), n] for b, n in boards])))
        try:
            out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout.strip()
        except FileNotFoundError:
            self.skipTest("node not installed")
        self.assertEqual(json.loads(out), py)


class TestTipPhrases(unittest.TestCase):
    """The wording of a tip (2049.tip_phrase): records by the player's best,
    several wordings in turn."""
    def phrase(self, lang, key, **params):
        return g.tip_phrase(g.STRINGS[lang], key, params)

    def test_record_first_tie_again_or_plain(self):
        for lang in ("he", "en"):
            S = g.STRINGS[lang]
            self.assertEqual(self.phrase(lang, "tip_good_record", value=2048, prev=1024),
                             S["record_first"]["2048"])
            self.assertIn(self.phrase(lang, "tip_good_record", value=2048, prev=2048),
                          S["record_tie"])
            self.assertIn(self.phrase(lang, "tip_good_record", value=2048, prev=8192),
                          S["record_again"]["2048"])
            self.assertIn(self.phrase(lang, "tip_good_record", value=2048),
                          S["tip_good_record"])
            # past the table: the general lines
            self.assertEqual(self.phrase(lang, "tip_good_record", value=1 << 17, prev=0),
                             S["record_first_any"])
            self.assertIn(self.phrase(lang, "tip_good_record", value=1 << 17, prev=1 << 18),
                          S["record_again_any"])

    def test_each_tile_has_its_own_lines(self):
        for lang in ("he", "en"):
            S = g.STRINGS[lang]
            firsts = [S["record_first"][str(1 << r)] for r in range(8, 17)]
            self.assertEqual(len(set(firsts)), len(firsts))
            again = [x for v in S["record_again"].values() for x in v]
            self.assertEqual(len(set(again)), len(again))

    def test_a_wording_never_comes_twice_running(self):
        for lang in ("he", "en"):
            for key, v in g.STRINGS[lang].items():
                if key.startswith("tip_") and isinstance(v, list):
                    self.assertGreaterEqual(len(v), 2, key)
                    said = [self.phrase(lang, key, n=n) for n in range(2 * len(v))]
                    self.assertTrue(all(a != b for a, b in zip(said, said[1:])), key)

    def test_every_varied_tip_has_wordings_in_both_languages(self):
        for lang in ("he", "en"):
            S = g.STRINGS[lang]
            for key in B.VARIED:
                self.assertIsInstance(S[key], list, (lang, key))
            for key in B.COOLDOWN:
                if key.startswith("tip_") and key != "tip_open_rule":
                    self.assertIn(key, S, (lang, key))


# ===========================================================================
#  Evil difficulty (unchanged behavior)
# ===========================================================================
class TestEvilSpawn(unittest.TestCase):
    def test_impossible_in_the_game_picks_cell_and_value_every_time(self):
        # every new tile is evil, and its value is the computer's choice;
        # the 'next tile is 2/4' assist still wins over the value
        rows = [[64, 2, 8, 2], [128, 4, 4, 8], [256, 64, 0, 0], [512, 0, 0, 0]]
        real = g._engine
        self.assertEqual(g.DIFFICULTY_EVIL_P["impossible"], 1.0)
        try:
            for eng in (real, None):                  # with the engine, then the brain
                g._engine = eng
                b0 = board(rows)
                n = 4
                idx = [r * n + c for r, c in b0.empty_cells()]
                if eng is not None:
                    allowed = set(eng.worst_spawns(b0.grid, idx))
                else:
                    allowed = {(i, 1 << k) for i, k in g.brain.evil_spawns(b0.ranks(), n, (1, 2), idx)}
                for _ in range(8):
                    b = board(rows)
                    r, c, v = b.spawn(evil=True, pick_value=True)
                    self.assertIn((r * n + c, v), allowed)
                b = board(rows)
                r, c, v = b.spawn(force_value=2, evil=True, pick_value=True)
                self.assertEqual(v, 2)                           # the assist wins
                b = board([[2, 4, 2, 4], [4, 2, 4, 2], [2, 4, 2, 4], [4, 2, 4, 0]])
                r, c, v = b.spawn(evil=True, pick_value=True)  # the last cell: value still chosen
                self.assertEqual((r, c), (3, 3))
                self.assertIn(v, (2, 4))
        finally:
            g._engine = real

    def test_evil_cell_picks_worst_for_player(self):
        # a board with a really bad cell: a 2 next to the 512 in the corner
        # blocks the chain - the engine (4% worse than any other cell) and
        # the brain both pick it. On near-equal boards they may differ, and
        # either is fine (measured in the engine session, 4.12).
        rows = [[64, 2, 8, 2], [128, 4, 4, 8], [256, 64, 0, 0], [512, 0, 0, 0]]
        real = g._engine
        try:
            for eng in (real, None):              # with the engine, then the brain
                g._engine = eng
                for _ in range(10):
                    b = board(rows)
                    self.assertEqual(b._evil_cell([(3, 1), (3, 2)], 2), (3, 1))
                    self.assertEqual(b._evil_cell(b.empty_cells(), 2), (3, 1))
        finally:
            g._engine = real

    def test_engine_is_packed_with_the_game(self):
        # engine2049.py + engine2049.dll sit next to 2049.py and load
        self.assertIsNotNone(g._engine)
        self.assertTrue(g._engine.available())
        self.assertIsNotNone(g.engine_for([[2, 0, 0, 0], Z, Z, Z]))
        self.assertIsNone(g.engine_for([[2] + [0] * 4] + [[0] * 5] * 4))   # 5x5: the brain

    def test_evil_spawn_single_empty(self):
        b = board([[2, 4, 8, 16], [32, 64, 128, 256], [512, 1024, 0, 4],
                   [2, 4, 8, 16]])
        self.assertEqual(b.spawn(force_value=2, evil=True), (2, 2, 2))

    def test_evil_spawn_respects_prefer_far(self):
        # 'new tile far away' (3.12, was 'at the edge'): of the empty cells,
        # (0,2) is the farthest from the 256 - the evil tile may only go there
        rows = [[4, 0, 0, 8], [16, 0, 32, 64], [128, 256, 0, 2], [2, 4, 8, 16]]
        for _ in range(10):
            b = board(rows)
            r, c, v = b.spawn(force_value=2, prefer_far=True, evil=True)
            self.assertEqual((r, c), (0, 2))

    def test_explicit_spawn(self):
        b = board([[0, 0, 0, 0], Z, Z, Z])
        self.assertEqual(b.spawn(force_value=4, at=(2, 3)), (2, 3, 4))


# ===========================================================================
#  Config: survives junk, never half-written
# ===========================================================================
class TestConfig(unittest.TestCase):
    def setUp(self):
        for p in (g.CONFIG_PATH, g.CONFIG_PATH + ".bak", g.GAME_PATH):
            if os.path.exists(p):
                os.remove(p)

    def test_saves_during_play_go_to_disk_in_the_background_and_newest_wins(self):
        # the write waits for the disk; on the window's thread that froze
        # the game on a weak computer - so play saves go to a thread, and a
        # direct save made later must never be overwritten by an older one
        w = g._WRITER
        real = g._write_text_atomic
        gate = threading.Event()
        def slow(path, text, backup=False):
            gate.wait(5)
            real(path, text, backup)
        g._write_text_atomic = slow
        try:
            g.save_game_state({"score": 1}, background=True)     # held at the disk
            g.save_game_state({"score": 2}, background=True)     # supersedes, waits
            t0 = time.perf_counter()
            g.save_config(g.default_config(), background=True)
            self.assertLess(time.perf_counter() - t0, 0.05)       # the caller never waits
            gate.set()
            g._write_text_atomic = real
            g.save_game_state({"score": 3})                        # direct, later
            w.wait()
        finally:
            gate.set()
            g._write_text_atomic = real
        self.assertEqual(g.load_game_state()["score"], 3)
        self.assertTrue(os.path.exists(g.CONFIG_PATH))
        g.save_game_state({"score": 4}, background=True)
        w.wait()
        self.assertEqual(g.load_game_state()["score"], 4)

    def test_new_players_get_tips_and_their_game_back(self):
        cfg = g.default_config()
        self.assertTrue(cfg["show_tips"])          # it used to be off: no tips at all
        self.assertTrue(cfg["resume_game"])

    def test_resume_off_starts_a_new_game(self):
        game = g.Game()
        game.board.grid = [[2, 4, 8, 16], [0] * 4, [0] * 4, [0] * 4]
        game.board.score = 1234
        game._save_game(force=True)
        game.cfg["resume_game"] = False
        g.save_config(game.cfg)
        game.shutdown()
        game = g.Game()                            # resume off: a fresh board
        self.assertEqual(game.board.score, 0)
        game.cfg["resume_game"] = True
        game.board.grid = [[2, 4, 8, 16], [0] * 4, [0] * 4, [0] * 4]
        game.board.score = 1234
        game._save_game(force=True)
        g.save_config(game.cfg)
        game.shutdown()
        game = g.Game()                            # resume on: the same game
        self.assertEqual(game.board.score, 1234)
        game.shutdown()

    def test_quit_restores_builtin_modes(self):
        cfg = g.default_config()
        cfg["persist_cheats"] = False
        cfg["active_profile"] = 2
        for p in cfg["profiles"]:
            p["map"] = {}
        out = g.finalize_config_for_quit(cfg)
        self.assertEqual(out["profiles"], g.default_config()["profiles"])
        self.assertEqual(out["active_profile"], 0)

    def test_quit_keeps_cheats_when_persisted(self):
        cfg = g.default_config()
        cfg["persist_cheats"] = True
        cfg["active_profile"] = 3
        custom = {"undo": 122, "force_4": 99}
        cfg["profiles"][1]["map"] = dict(custom)
        out = g.finalize_config_for_quit(cfg)
        self.assertEqual(out["profiles"][1]["map"], custom)

    def test_load_config_reseeds_damaged_v2_profiles(self):
        with open(g.CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump({"config_version": 2, "grid_size": 5, "language": "en",
                       "highscore": 4321, "active_profile": 3,
                       "profiles": [{"map": {}}] * 4}, f)
        cfg = g.load_config()
        self.assertEqual(cfg["profiles"], g.default_config()["profiles"])
        self.assertEqual((cfg["highscores"], cfg["grid_size"], cfg["language"]),
                         ({"4": 0, "5": 4321, "6": 0}, 5, "en"))

    def test_junk_values_are_sanitized(self):
        with open(g.CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump({"config_version": 3, "grid_size": 9, "language": "xx",
                       "difficulty": "nightmare", "highscore": -5,
                       "sound": "yes", "active_profile": 17,
                       "profiles": [{"map": {"undo": "z", "bogus": 5}}]}, f)
        cfg = g.load_config()
        self.assertEqual(cfg["grid_size"], 4)
        self.assertEqual(cfg["language"], "he")
        self.assertEqual(cfg["difficulty"], "normal")
        self.assertEqual(cfg["highscores"], {"4": 0, "5": 0, "6": 0})
        self.assertIs(cfg["sound"], True)
        self.assertEqual(cfg["active_profile"], 0)
        self.assertEqual(cfg["profiles"][0]["map"], {})

    def test_pilot_two_modes_and_old_settings(self):
        """Two thinking modes now: an old setting lands on the nearest one
        ("deep" -> auto, which is never weaker; light/balanced -> gentle)."""
        self.assertEqual(g.pilotmod.MODES, ("auto", "gentle"))
        for old, new in (("thorough", "auto"), ("balanced", "gentle"), ("fast", "gentle"),
                         ("auto", "auto"), ("gentle", "gentle"), ("junk", "auto"), (3, "auto")):
            with open(g.CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump({"config_version": 4, "pilot_mode": old}, f)
            self.assertEqual(g.load_config()["pilot_mode"], new, old)
        # a slow computer: auto steps down to thorough, never lower first
        self.assertEqual(g.pilotmod._LIGHTER["auto"], "thorough")
        self.assertEqual(g.pilotmod._LIGHTER["gentle"], "fast")

    def test_best_tiles_saved_per_size_and_guessed_for_old_configs(self):
        self.assertEqual(g.default_config()["best_tiles"], {"4": 0, "5": 0, "6": 0})
        # a config from before 1.4: the best tile is guessed from the best
        # score, from above - a 20000 game could not have held a 4096
        with open(g.CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump({"config_version": 4, "highscores": {"4": 20000, "5": 3000, "6": 0}}, f)
        cfg = g.load_config()
        self.assertEqual(cfg["best_tiles"], {"4": 2048, "5": 512, "6": 0})
        # junk never survives
        with open(g.CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump({"config_version": 4, "best_tiles": {"4": 3, "5": "x", "6": 1024}}, f)
        self.assertEqual(g.load_config()["best_tiles"], {"4": 0, "5": 0, "6": 1024})

    def test_kept_cheats_get_the_live_record_keys(self):
        # a config from before 1.3, cheats kept: Mode 4 gets 4/8/1 - but a key
        # the player already uses stays theirs
        prof = g.default_config()["profiles"]
        prof[3]["map"] = {"undo": pygame.K_8, "clean_stuck": pygame.K_c}
        with open(g.CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump({"config_version": 3, "persist_cheats": True,
                       "active_profile": 3, "profiles": prof}, f)
        m = g.load_config()["profiles"][3]["map"]
        self.assertEqual(m["undo"], pygame.K_8)
        self.assertEqual((m.get("live_4096"), m.get("live_8192"), m.get("live_16384")),
                         (pygame.K_4, None, pygame.K_1))
        self.assertEqual(g.default_config()["profiles"][3]["map"]["live_8192"], pygame.K_8)

    def test_first_run_language_follows_the_computer(self):
        self.assertIn(g._system_language(), ("he", "en"))
        real = g._system_language
        try:
            for lang in ("he", "en"):
                g._system_language = lambda lang=lang: lang
                self.assertEqual(g.default_config()["language"], lang)
        finally:
            g._system_language = real

    def test_a_crash_leaves_a_report(self):
        path = g._crash_report("Traceback: boom 1", show=False)
        self.assertTrue(path.endswith("crash.log"))
        g._crash_report("Traceback: boom 2", show=False)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("boom 1", text); self.assertIn("boom 2", text)
        self.assertIn(g.APP_VERSION, text)
        self.assertLess(text.index("boom 1"), text.index("boom 2"))   # newest at the end
        os.remove(path)

    def test_config_saved_with_a_bom_still_loads(self):
        # Notepad and PowerShell 5 write UTF-8 with a BOM
        with open(g.CONFIG_PATH, "w", encoding="utf-8-sig") as f:
            json.dump({"config_version": 3, "highscore": 4242, "language": "en"}, f)
        cfg = g.load_config()
        self.assertEqual(cfg["highscores"]["4"], 4242)
        self.assertEqual(cfg["language"], "en")

    def test_the_one_old_best_moves_to_the_selected_size(self):
        # up to 1.0.0 there was one best for all board sizes
        for size, want in ((4, "4"), (5, "5"), (6, "6"), (9, "4"), (None, "4")):
            old = {"config_version": 3, "highscore": 6308, "language": "en"}
            if size is not None:
                old["grid_size"] = size
            with open(g.CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(old, f)
            cfg = g.load_config()
            self.assertEqual(cfg["highscores"], {**{"4": 0, "5": 0, "6": 0}, want: 6308})
            # once moved it is not moved again: not onto another size, and
            # not back after a reset
            cfg["grid_size"] = 6
            cfg["highscores"] = {"4": 0, "5": 12, "6": 0}
            g.save_config(cfg)
            self.assertEqual(g.load_config()["highscores"], {"4": 0, "5": 12, "6": 0})

    def test_junk_bests_are_sanitized(self):
        for junk, want in (({"4": -1, "5": "7", "6": 5, "7": 9}, {"4": 0, "5": 0, "6": 5}),
                           ({"4": True}, {"4": 0, "5": 0, "6": 0}),
                           ([1, 2], {"4": 0, "5": 0, "6": 0})):
            with open(g.CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump({"config_version": 3, "highscores": junk}, f)
            self.assertEqual(g.load_config()["highscores"], want)

    def test_corrupt_file_falls_back_to_backup(self):
        cfg = g.default_config()
        cfg["highscores"]["4"] = 777
        g.save_config(cfg)
        cfg["highscores"]["4"] = 888
        g.save_config(cfg)                    # 777 is now the .bak
        with open(g.CONFIG_PATH, "w", encoding="utf-8") as f:
            f.write('{"highscore": ')         # power cut mid-write
        self.assertEqual(g.load_config()["highscores"]["4"], 777)
        self.assertFalse(os.path.exists(g.CONFIG_PATH + ".tmp"))

    def test_version_gt(self):
        self.assertTrue(g.Game._version_gt("1.2.0", "1.1.9"))
        self.assertFalse(g.Game._version_gt("0.18.0", "0.18.0"))
        self.assertFalse(g.Game._version_gt("0.9", "0.10"))

    def test_difficulty_table(self):
        self.assertEqual(set(g.DIFFICULTY_EVIL_P), {"normal", "hard", "evil", "impossible"})
        self.assertEqual(g.DIFFICULTY_EVIL_P["normal"], 0.0)


# ===========================================================================
#  The real Game object, headless
# ===========================================================================
class _Held:
    def __init__(self, keys):
        self.keys = set(keys)

    def __getitem__(self, k):
        return k in self.keys


class TestGameFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for p in (g.CONFIG_PATH, g.CONFIG_PATH + ".bak", g.GAME_PATH):
            if os.path.exists(p):
                os.remove(p)
        cls.game = g.Game()
        cls.game.cfg["active_profile"] = 3      # Mode 4: C clean, Z undo, X smart

    @classmethod
    def tearDownClass(cls):
        cls.game.shutdown()

    def key(self, k):
        self.game.handle_event(pygame.event.Event(
            pygame.KEYDOWN, {"key": k, "mod": 0, "unicode": "", "scancode": 0}))

    def settle(self):
        gm = self.game
        end = time.time() + 2.0
        while time.time() < end:
            gm.frame(1 / 60)
            if not gm.animating and gm.analyst.idle() and not gm._pending_coach:
                return
            time.sleep(0.003)

    def set_board(self, rows):
        gm = self.game
        gm._finish_now()
        gm.board = board(rows)
        gm.history = []
        gm._armed_clean = None
        gm._live_target = None
        gm.won = False
        gm._board_changed("resync")
        self.settle()

    def test_one_score_float_at_a_time(self):
        """Fast moves (the pilot) piled their "+N" floats over the score's
        label: a gain right after the last joins it, a later one replaces it."""
        gm = self.game
        self.set_board([[2, 2, 2, 2], [2, 2, 2, 2], [0, 0, 0, 0], [0, 0, 0, 0]])
        gm._score_pops = []
        gm.handle_move("left"); gm._finish_now()
        gm.handle_move("left"); gm._finish_now()
        self.assertEqual(len(gm._score_pops), 1)
        self.assertEqual(gm._score_pops[0][0], 16 + 16)          # both moves, one number
        gm._score_pops = [(5, time.monotonic() - 1.0)]            # an old one, still fading
        gm.handle_move("up"); gm._finish_now()
        self.assertEqual(len(gm._score_pops), 1)
        self.assertGreaterEqual(gm._score_pops[0][0], 16)        # the new gain alone
        self.assertNotEqual(gm._score_pops[0][0], 5)
        self.settle()

    def test_settings_screen_layout_and_rows(self):
        gm = self.game
        saved = gm.cfg["language"], gm.state, getattr(gm, "update_status", None)
        try:
            for lang in ("he", "en"):
                gm.cfg["language"] = lang
                gm.state = "settings"
                gm.update_status, gm.update_available = "update", "9.9.9"
                gm.frame(1 / 60)
                # 'Update now' stays exactly where the clean-machine update
                # test clicks it (tools/vm/guest_update_test.ps1: 280, 659)
                self.assertTrue(gm.s_github.hit((280, 659)))
                # the reset buttons in reading order: 'reset settings' first
                a, b = gm.s_reset_settings.rect, gm.s_reset_score.rect
                self.assertTrue(a.x > b.x if lang == "he" else a.x < b.x)
                # nothing overlaps: the preferences row, the resets, the about card
                self.assertLess(gm.s_prefs.rect.bottom, min(a.top, b.top))
                self.assertLess(max(a.bottom, b.bottom), 582)
                # the whole preferences row opens the preferences
                x, y = gm.s_prefs.rect.x + 30, gm.s_prefs.rect.centery
                vs = gm.view_scale
                gm.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN,
                                                   {"pos": (x * vs, y * vs), "button": 1}))
                self.assertEqual(gm.state, "preferences")
                gm.state = "settings"
        finally:
            gm.cfg["language"], gm.state, gm.update_status = saved
            gm.frame(1 / 60)

    def test_no_lone_word_on_a_tips_last_line(self):
        # '...נסה לבנות לידו' / '2' on the 6x6 board looked broken
        gm = self.game
        txt = "ה-2 בשורה התחתונה שובר את השרשרת של ה-1024 – נסה לבנות לידו 2"
        for w in range(200, 520, 20):
            lines = gm._wrap(txt, gm.f_tiny, w)
            self.assertEqual(" ".join(lines), txt)            # every word, in order
            if len(lines) > 1:
                self.assertIn(" ", lines[-1], (w, lines))

    def test_each_board_size_has_its_own_best(self):
        gm = self.game
        saved = (copy.deepcopy(gm.cfg), gm.state, gm._confirm)
        try:
            gm.cfg["active_profile"] = 0             # honest mode: bests count
            gm.cfg["highscores"] = {"4": 500, "5": 90, "6": 7000}
            for size, best in ((4, 500), (5, 90), (6, 7000)):
                gm.cfg["grid_size"] = size
                gm.new_game(); self.settle()
                self.assertEqual(gm.best_score(), best)
                gm.board.score = best + 10           # a new best, on this board only
                gm.update_highscore()
                self.assertEqual(gm.best_score(), best + 10)
            self.assertEqual(gm.cfg["highscores"], {"4": 510, "5": 100, "6": 7010})
            gm.cfg["grid_size"] = 5                  # a 4x4-sized score on 5x5
            gm.new_game(); self.settle()
            gm.board.score = 99
            gm.update_highscore()                    # below the 5x5 best: nothing
            self.assertEqual(gm.cfg["highscores"]["5"], 100)
            # reset: the question names the board, and only its best goes
            gm.state = "settings"; gm.frame(1 / 60)
            vs = gm.view_scale
            x, y = gm.s_reset_score.rect.center
            gm.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN,
                                               {"pos": (x * vs, y * vs), "button": 1}))
            self.assertIn("5×5", gm._confirm[0])
            gm._do_confirmed_action()
            self.assertEqual(gm.cfg["highscores"], {"4": 510, "5": 0, "6": 7010})
            gm._confirm = ("?", "reset_settings")    # the settings reset keeps them
            gm._do_confirmed_action()
            self.assertEqual(gm.cfg["highscores"], {"4": 510, "5": 0, "6": 7010})
        finally:
            gm.cfg, gm.state, gm._confirm = saved
            gm.toast = None
            gm.new_game(); self.settle()

    def test_the_browser_keeps_the_bests_the_same_way(self):
        # the migration is the risky part: run the page's own code in node
        with open(os.path.join(_HERE, "index.html"), encoding="utf-8") as f:
            h = f.read()
        a = h.index("const isScore"); b = h.index("function sanitize(c){")
        js = h[a:b] + ("console.log(JSON.stringify([{highscore:6308,grid_size:5},{highscore:6308},"
                       "{highscore:-2,grid_size:4},{highscore:'x'},{}].map(bestsFromOne)))")
        try:
            out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout
        except FileNotFoundError:
            self.skipTest("node not installed")
        z = {"4": 0, "5": 0, "6": 0}
        self.assertEqual(json.loads(out), [{**z, "5": 6308}, {**z, "4": 6308}, z, z, z])

    def drag(self, start, end, touch=False):
        """A press, then a release elsewhere, in logical units (the window
        is scaled); touch=True: what Windows makes of a finger on the screen."""
        gm, vs = self.game, self.game.view_scale
        for typ, p in ((pygame.MOUSEBUTTONDOWN, start), (pygame.MOUSEBUTTONUP, end)):
            gm.handle_event(pygame.event.Event(typ, {"pos": (p[0] * vs, p[1] * vs),
                                                     "button": 1, "touch": touch}))

    def test_a_mouse_drag_or_a_swipe_plays_a_move(self):
        gm = self.game
        self.assertEqual(g.drag_direction((100, 100), (160, 110)), "right")
        self.assertEqual(g.drag_direction((100, 100), (95, 40)), "up")
        self.assertIsNone(g.drag_direction((100, 100), (110, 108)))    # a click
        self.assertIsNone(g.drag_direction(None, (300, 300)))
        bx, by, bp, _, _ = gm.board_geometry()
        mid = (bx + bp / 2, by + bp / 2)
        rows = [[2, 0, 0, 0], [0, 4, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]]
        for touch in (False, True):
            self.set_board(rows)
            moves = gm._move_no
            self.drag(mid, (mid[0] + 80, mid[1] + 10), touch)          # to the right
            self.settle()
            self.assertEqual(gm._move_no, moves + 1, touch)
            self.assertEqual(gm.board.grid[0][3], 2)
            self.drag(mid, (mid[0] + 6, mid[1] - 5), touch)             # only a click
            self.settle()
            self.assertEqual(gm._move_no, moves + 1)
        # a press on a button is the button, not the start of a drag
        self.set_board(rows)
        moves = gm._move_no
        s = gm.game_buttons["settings"].rect.center
        self.drag(s, (s[0], s[1] + 200))
        self.assertEqual(gm.state, "settings")
        gm.state = "game"
        self.drag((mid[0], mid[1]), (mid[0], mid[1]))                  # (no stale start)
        self.assertEqual(gm._move_no, moves)

    def test_a_slow_computer_draws_at_a_lower_quality(self):
        gm = self.game
        saved = (gm.cfg.get("render_quality"), gm._quality)
        drops = gm.cfg.get("quality_drops", 0)
        try:
            gm._set_quality(2.0)
            for _ in range(60):
                gm._note_frame_time(0.009)              # this computer: ~9 ms
            self.assertEqual(gm._quality, 2.0)          # fast: stays sharp
            for _ in range(30):
                gm._note_frame_time(0.030)              # a slow one
            self.assertEqual(gm._quality, 1.0)
            self.assertEqual(gm.cfg["render_quality"], 1.0)    # and next time too
            self.assertEqual(gm.cfg["quality_drops"], drops + 1)
            self.assertEqual(gm._render_surf.get_size(), (gm.win_w, gm.win_h))
            gm._force_draw = True; gm.frame(1 / 60)     # draws at it
        finally:
            gm._set_quality(saved[1]); gm.cfg["render_quality"] = saved[0]
            gm.cfg["quality_drops"] = drops

    def test_a_lower_quality_is_tried_again_on_a_new_start(self):
        """Stepped down once (a busy moment): the next start is sharp again;
        stepped down on QUALITY_TRIES starts: it stays lower."""
        for drops, want in ((1, 2.0), (g.QUALITY_TRIES - 1, 2.0), (g.QUALITY_TRIES, 1.0)):
            with open(g.CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump({"config_version": 4, "render_quality": 1.0, "quality_drops": drops}, f)
            self.assertEqual(g.start_quality(g.load_config()), want, drops)
        self.assertEqual(g.start_quality({}), 2.0)

    def test_stalls_in_two_windows_running_lower_the_quality_one_does_not(self):
        # fast frames, but a 300 ms stall now and then: the drawing takes more
        # than this computer's share (a capped one-core machine, measured)
        gm = self.game
        saved = (gm.cfg.get("render_quality"), gm._quality)
        def window(stalls):
            for i in range(30):
                gm._note_stall_window(0.3 if i < stalls else 0.005)
        try:
            gm._set_quality(2.0); gm._stall_times.clear(); gm._hitchy_runs = 0
            window(2); window(0); window(2); window(0)
            self.assertEqual(gm._quality, 2.0)          # a hiccup here and there: stays sharp
            window(1); window(1); window(1)
            self.assertEqual(gm._quality, 2.0)          # one stall a window: still sharp
            window(2); window(3)
            self.assertEqual(gm._quality, 1.0)          # stalls that keep coming: lighter
        finally:
            gm._set_quality(saved[1]); gm.cfg["render_quality"] = saved[0]

    def test_nothing_redrawn_at_rest_and_no_brain_with_tips_off(self):
        gm = self.game
        self.set_board([[2, 0, 0, 0], Z, Z, [0, 0, 0, 4]])
        end = time.time() + 3                           # let the brain and any tip settle
        while time.time() < end and (gm._busy() or not gm.analyst.idle() or gm._pending_coach):
            gm.frame(1 / 60); time.sleep(0.01)
        gm.frame(1 / 60)
        drawn = gm._last_draw
        gm.frame(1 / 60)                                # nothing changed
        self.assertEqual(gm._last_draw, drawn)
        saved = gm.cfg.get("show_tips", True)
        try:
            gm.cfg["show_tips"] = False
            busy_before = len(gm._pending_coach)
            gm._board_changed("resync")
            self.assertEqual(len(gm._pending_coach), 0)
            self.assertIsNotNone(gm._analysis_now())    # assists still get one
        finally:
            gm.cfg["show_tips"] = saved
            gm._board_changed("resync"); self.settle()

    def test_puzzles(self):
        gm = self.game
        keymap = {"left": pygame.K_LEFT, "right": pygame.K_RIGHT, "up": pygame.K_UP, "down": pygame.K_DOWN}
        saved_cfg = (list(gm.cfg["puzzles_solved"]), gm.cfg["puzzle_at"])
        self.set_board([[2, 0, 0, 0], [0, 4, 0, 0], Z, [0, 0, 0, 8]])
        game_grid = [r[:] for r in gm.board.grid]
        try:
            gm.cfg["puzzles_solved"], gm.cfg["puzzle_at"] = [], 0
            gm.frame(1 / 60)
            x, y = gm.game_buttons["puzzles"].rect.center          # the button on the main screen
            vs = gm.view_scale
            gm.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (x * vs, y * vs), "button": 1}))
            self.assertEqual(gm.state, "puzzle")
            p = g.PUZZLES[0]
            # while in a puzzle, the saved game is still the real one
            self.assertEqual(gm._game_state()["grid"], game_grid)
            # a hint on the way, then the one solution
            gm._puzzle_hint()
            self.assertIn(g.DIR_ARROWS[p["solution"][0]], gm.puzzle["hint"])
            for d in p["solution"]:
                self.key(keymap[d]); self.settle()
            self.assertEqual(gm.puzzle["done"], "won")
            self.assertIn(p["id"], gm.cfg["puzzles_solved"])
            self.assertGreaterEqual(gm.board.max_tile(), p["target"])
            # no new tiles: every move only merged (k moves, each at least one merge
            # on the way to the goal is not required - but nothing was ever added)
            self.assertLess(sum(1 for r in gm.board.grid for v in r if v),
                            sum(1 for v in p["board"] if v))
            gm.frame(1 / 60)
            self.key(pygame.K_RETURN)                                # Enter = next
            self.assertEqual(gm.puzzle["i"], 1)
            # a wrong way: out of moves = 'not this time', and the hint says start over
            q = g.PUZZLES[1]
            tiles = sum(1 for v in q["board"] if v)
            for _ in range(q["moves"]):
                for d in ("left", "right", "up", "down"):
                    if d != q["solution"][len(gm.puzzle["path"])] if len(gm.puzzle["path"]) < len(q["solution"]) else True:
                        before = [r[:] for r in gm.board.grid]
                        self.key(keymap[d]); self.settle()
                        if gm.board.grid != before or gm.puzzle["done"]:
                            break
                if gm.puzzle["done"]:
                    break
            if not q.get("spawn"):                                       # a quiet puzzle: never a new tile
                self.assertLessEqual(sum(1 for r in gm.board.grid for v in r if v), tiles)
            if gm.puzzle["done"] != "won":
                gm._puzzle_hint()
                self.assertEqual(gm.puzzle["hint"], gm.L("hint_restart"))
            gm.frame(1 / 60)
            self.key(pygame.K_ESCAPE)                                # back to the real game
            self.assertEqual(gm.state, "game")
            self.assertEqual(gm.board.grid, game_grid)
        finally:
            if gm.state == "puzzle":
                gm.leave_puzzles()
            gm.cfg["puzzles_solved"], gm.cfg["puzzle_at"] = saved_cfg

    def test_no_puzzle_can_be_made_in_fewer_moves(self):
        """ "In 3 moves" means 3: by no moves, and by no luck with the tiles,
        is a puzzle's goal made sooner."""
        sys.path.insert(0, os.path.join(_HERE, "tools"))
        import make_puzzles as M
        for i, p in enumerate(g.PUZZLES):
            b = tuple(v.bit_length() - 1 if v else 0 for v in p["board"])
            t, k = p["target"].bit_length() - 1, p["moves"]
            name = "puzzle %d (%s)" % (i + 1, p["level"])
            if p.get("sure"):
                self.assertEqual(M.lucky_moves(b, 4, t, k - 1), [], name)
            else:
                self.assertEqual(M.shortest(b, 4, t, k, p["spawn"]), k, name)
                self.assertEqual(len(M.solutions(b, 4, t, k, p["spawn"])), 1, name)

    def test_every_puzzle_solves_in_the_game(self):
        """Each puzzle's one solution makes its goal in the game itself; in a
        puzzle 'like the real game' the new tiles fall where the generator
        put them (its drop()), the same on a retry, and the site's
        puzzleDrop gives the very same tile."""
        import json, re, shutil, subprocess
        sys.path.insert(0, os.path.join(_HERE, "tools"))
        import make_puzzles as M
        gm = self.game
        saved_cfg = (list(gm.cfg["puzzles_solved"]), gm.cfg["puzzle_at"])
        try:
            gm.enter_puzzles()
            self.assertTrue(any(p["spawn"] for p in g.PUZZLES) and not all(p["spawn"] for p in g.PUZZLES))
            self.assertEqual(len({p["id"] for p in g.PUZZLES}), len(g.PUZZLES))
            self.assertTrue(any(p.get("sure") for p in g.PUZZLES))
            for i, p in enumerate(g.PUZZLES):
                self.assertEqual(p["level"], M.level_of(p))
                self.assertEqual(gm._pz_level(p), p["level"])
                if p.get("sure"):
                    # one first move, sure against any tile, and nothing sure sooner;
                    # then played with random tiles, by the live hint, it always wins
                    r0 = tuple(v.bit_length() - 1 if v else 0 for v in p["board"])
                    self.assertEqual(M.sure_puzzle(r0, 4, p["target"].bit_length() - 1),
                                     (p["moves"], M.B.DIR_NAMES.index(p["solution"][0])))
                    random.seed(1000 + i)
                    for t in range(10):
                        gm._load_puzzle(i)
                        while not gm.puzzle["done"]:
                            ds = gm._pz_sure_moves(gm.board.grid, p["target"], gm.puzzle["left"])
                            self.assertTrue(ds, "puzzle %d: no sure move on the way" % (i + 1))
                            if not gm.puzzle["path"]:
                                self.assertEqual(ds, p["solution"][:1])
                            gm._puzzle_hint()
                            self.assertIn(g.DIR_ARROWS[ds[0]], gm.puzzle["hint"])
                            gm.handle_move(ds[0]); gm._finish_now()
                        self.assertEqual(gm.puzzle["done"], "won", "puzzle %d" % (i + 1))
                    continue
                runs = []
                for _ in range(2 if p["spawn"] else 1):             # the second time: the same tiles
                    gm._load_puzzle(i)
                    seen = []
                    for d in p["solution"]:
                        gm.handle_move(d); gm._finish_now()
                        seen.append([r[:] for r in gm.board.grid])
                    self.assertEqual(gm.puzzle["done"], "won", "puzzle %d" % (i + 1))
                    runs.append(seen)
                if p["spawn"]:
                    self.assertEqual(runs[0], runs[1])
                    # the first move as the generator plays it, its new tile included
                    r0 = tuple(v.bit_length() - 1 if v else 0 for v in p["board"])
                    d0 = M.B.DIR_NAMES.index(p["solution"][0])
                    nb = M.step(r0, 4, d0, p["target"].bit_length() - 1, p["spawn"])
                    self.assertEqual([1 << v if v else 0 for v in nb],
                                     [v for row in runs[0][0] for v in row])
            # the game's tile = the generator's tile, on all kinds of boards
            rng = random.Random(7)
            cases = []
            for _ in range(400):
                ranks = tuple(rng.choice([0, 0, 0, 1, 2, 3, 5, 9, 11]) for _ in range(16))
                seed = rng.randrange(1, 1 << 31)
                grid = [[(1 << v if v else 0) for v in ranks[r * 4:r * 4 + 4]] for r in range(4)]
                cases.append([grid, seed])
                d = gm._puzzle_drop(grid, seed)
                nb = M.drop(ranks, seed)
                if d is None:
                    self.assertEqual(nb, ranks); continue
                (r, c), v = d
                want = list(ranks); want[r * 4 + c] = v.bit_length() - 1
                self.assertEqual(tuple(want), nb)
            # the game's sure moves = the generator's, on all kinds of boards
            for grid, _ in cases[:150]:
                ranks = tuple(v.bit_length() - 1 if v else 0 for row in grid for v in row)
                t = max(ranks) + 1
                for k in (1, 2):
                    self.assertEqual(gm._pz_sure_moves(grid, 1 << t, k),
                                     [M.B.DIR_NAMES[d] for d in M.sure_moves(ranks, 4, t, k)])
            # ... and = the site's
            node = shutil.which("node")
            if node:
                with open(os.path.join(_HERE, "index.html"), encoding="utf-8") as f:
                    src = f.read()
                m = re.search(r"\n  puzzleDrop\(grid, seed\)\{\n(.*?)\n  \}\n", src, re.S)
                self.assertIsNotNone(m)
                js = ("function puzzleDrop(grid, seed){\n" + m.group(1) + "\n}\n"
                      "const cs=JSON.parse(require('fs').readFileSync(0,'utf8'));"
                      "console.log(JSON.stringify(cs.map(c=>puzzleDrop(c[0],c[1]))));")
                out = subprocess.run([node, "-e", js], input=json.dumps(cases),
                                     capture_output=True, text=True, timeout=60)
                got = json.loads(out.stdout)
                for (grid, seed), w in zip(cases, got):
                    d = gm._puzzle_drop(grid, seed)
                    self.assertEqual(w, None if d is None else [list(d[0]), d[1]])
        finally:
            if gm.state == "puzzle":
                gm.leave_puzzles()
            gm.cfg["puzzles_solved"], gm.cfg["puzzle_at"] = saved_cfg

    def test_dialog_buttons_in_reading_order(self):
        # 'yes' first: on the right in Hebrew, on the left in English (the
        # desktop kept the English order in Hebrew; the browser did not)
        gm = self.game
        saved = gm.cfg["language"], gm.state, gm._confirm
        try:
            for lang in ("he", "en"):
                gm.cfg["language"] = lang
                gm.state = "settings"
                gm._confirm = (gm.L("reset_settings_q"), "reset_settings")
                gm.frame(1 / 60)
                yes, no = gm.cfm_yes.rect.x, gm.cfm_no.rect.x
                self.assertTrue(yes > no if lang == "he" else yes < no, lang)
        finally:
            gm.cfg["language"], gm.state, gm._confirm = saved
            gm.frame(1 / 60)

    def test_hebrew_is_shown_right_in_the_english_ui(self):
        # 'עברית' in the language switch came out reversed in the English UI
        saved = g._CURRENT_LANG
        try:
            g._CURRENT_LANG = "en"
            self.assertEqual(g.shape_text("עברית"), g._bidi_display("עברית"))
            self.assertNotEqual(g.shape_text("עברית"), "עברית")
            self.assertEqual(g.shape_text("English"), "English")
        finally:
            g._CURRENT_LANG = saved

    def test_the_coach_hears_only_what_the_screen_showed(self):
        gm = self.game
        saved = gm.cfg.get("show_tips"), gm.coach
        try:
            for on in (False, True):
                gm.cfg["show_tips"] = on
                gm.coach = B.Coach()
                gm._tip_told = None
                gm.new_game()
                self.settle()
                gm._force_draw = True; gm.frame(1 / 60)    # drawn (when on)
                if on:                             # the opening tip is up, drawn, said
                    self.assertIsNotNone(gm._tip)
                    self.assertEqual(gm.coach.taught, {"tip_open"})
                else:                              # tips off: the brain does not even
                    self.assertIsNone(gm._tip)     # run, so nothing is said
                    self.assertEqual(gm.coach.taught, set())
        finally:
            gm.cfg["show_tips"], gm.coach = saved

    def test_fast_keys_are_never_swallowed(self):
        self.set_board([[2, 0, 0, 2], [0, 4, 0, 4], [0, 0, 8, 0], [2, 0, 0, 0]])
        random.seed(4)      # spawns decide whether all four moves CAN move
        before = self.game._move_no
        for k in (pygame.K_LEFT, pygame.K_DOWN, pygame.K_RIGHT, pygame.K_UP):
            self.key(k)                     # all inside one slide
        self.settle()
        self.assertEqual(self.game._move_no - before, 4)

    def test_every_tip_wording_fits_the_card(self):
        # each wording of each tip, in both languages, with the longest
        # numbers it can carry: no placeholder left, two lines at most
        gm = self.game
        lang0 = gm.cfg["language"]
        P = {"dir": 0, "bad": [0, 1], "value": 16384, "big": 16384,
             "place": "corner_tl", "moves": 1200, "prev": 32768}
        try:
            for lang in ("he", "en"):
                gm.cfg["language"] = lang
                S = g.STRINGS[lang]
                cases = [(k, {}) for k in S if k.startswith("tip_")]
                for r in range(8, 18):
                    v = 1 << r
                    for prev in (0, v, v * 4):
                        cases.append(("tip_good_record", {"value": v, "prev": prev}))
                for k, extra in cases:
                    for n in range(4):
                        params = dict(P, n=n)
                        if k == "tip_good_record":
                            params.pop("prev")
                        params.update(extra)
                        txt = gm.tip_text(B.Tip(k, 0, 0, params))
                        self.assertTrue(txt, (lang, k, n))
                        self.assertNotIn("{", txt, (lang, k, n))
                        lines = gm._wrap(txt, gm.f_tiny, gm.W - 48 - 60)
                        self.assertLessEqual(len(lines), 2, (lang, k, txt))
        finally:
            gm.cfg["language"] = lang0

    def test_a_milestone_never_waits_behind_a_tip_held_for_reading(self):
        # a stuck tile's tip just went up; a new record tile comes now: it
        # shows at once (it used to wait 3.5 s - and was gone by then)
        gm = self.game
        a = gm._analysis_now()
        gm._tip = B.Tip("tip_stuck_chain", B.PRIO_STUCK, 0, {"value": 4, "big": 256})
        gm._tip_since = time.monotonic()
        rec = B.Tip("tip_good_record", B.PRIO_MILESTONE, 0, {"value": 256}, kind="praise")
        self.assertFalse(gm._keep_tip(rec, a))
        danger = B.Tip("tip_danger", B.PRIO_DANGER, 0, {"dir": 0})
        gm._tip = rec
        self.assertFalse(gm._keep_tip(danger, a))
        gm._tip = None

    def test_the_coach_gets_the_players_best_tile(self):
        gm = self.game
        bt0 = dict(gm.cfg["best_tiles"])
        gm.cfg["active_profile"] = 0          # cheat keys set = cheating (as for the best score)
        try:
            gm.cfg["best_tiles"]["4"] = 1024
            gm.new_game()
            self.settle()
            self.assertEqual(gm.coach.best_ever, 10)
            gm.cfg["best_tiles"]["4"] = 0                 # a new player
            gm.new_game()
            self.settle()
            self.assertEqual(gm.coach.best_ever, 0)
            # a record tile is saved under the best score's rule
            gm.cheat_used_this_game = False
            gm.board.grid[0][0] = 2048
            gm.update_highscore()
            self.assertEqual(gm.cfg["best_tiles"]["4"], 2048)
            gm.cfg["best_tiles"]["4"] = 0
            gm.cheat_used_this_game = True
            gm.update_highscore()
            self.assertEqual(gm.cfg["best_tiles"]["4"], 0)
        finally:
            gm.cfg["best_tiles"] = bt0
            gm.cfg["active_profile"] = 3
            gm.cheat_used_this_game = False
            gm.new_game()
            self.settle()

    def test_clean_hides_inside_the_next_move(self):
        self.set_board([[2, 512, 64, 4], [0, 32, 8, 16], [0, 8, 4, 4], [2, 0, 0, 0]])
        self.key(pygame.K_c)
        self.assertIsNotNone(self.game._armed_clean)
        self.assertEqual(self.game.board.grid[0][0], 2)      # not yet
        self.assertIsNone(self.game.toast)                   # no tell
        self.key(pygame.K_RIGHT)
        ghosts = [a for a in self.game.anim_tiles if a.get("ghost")]
        self.assertEqual(len(ghosts), 1)
        self.assertEqual(ghosts[0]["from"], (0, 0))
        self.settle()
        self.assertTrue(self.game.cheat_used_this_game)

    def test_clean_with_nothing_to_clean_is_silent(self):
        self.set_board([[2, 0, 0, 0], Z, Z, [0, 0, 0, 4]])
        self.key(pygame.K_c)
        self.assertIsNone(self.game._armed_clean)
        self.assertIsNone(self.game.toast)

    def test_clean_rescues_a_dead_board_at_once(self):
        self.set_board([[2, 4, 2, 4], [4, 2, 4, 2], [2, 4, 2, 4], [4, 2, 4, 1024]])
        self.key(pygame.K_c)
        self.assertTrue(self.game.board.can_move())

    def test_undo(self):
        self.set_board([[2, 2, 0, 0], Z, Z, Z])
        self.key(pygame.K_LEFT)
        self.settle()
        self.key(pygame.K_z)
        self.settle()
        self.assertEqual(self.game.board.grid[0][:2], [2, 2])

    def test_smart_spawn_is_chosen_by_the_brain(self):
        self.set_board([Z, Z, [0, 0, 0, 4], [64, 32, 16, 8]])
        orig = pygame.key.get_pressed
        pygame.key.get_pressed = lambda: _Held({pygame.K_x})
        try:
            self.key(pygame.K_LEFT)
        finally:
            pygame.key.get_pressed = orig
        self.assertIsNotNone(self.game.pending_spawn[2])
        self.settle()

    def test_escape_answers_dialogs_safely(self):
        gm = self.game
        esc = pygame.event.Event(pygame.KEYDOWN, {"key": pygame.K_ESCAPE, "mod": 0,
                                                 "unicode": "", "scancode": 0})
        try:
            gm.state = "settings"
            gm._confirm = ("?", "reset_score")
            best = dict(gm.cfg["highscores"])
            gm.handle_event(esc)
            self.assertIsNone(gm._confirm)              # closed, nothing reset
            self.assertEqual(gm.cfg["highscores"], best)
            gm.cfg["active_profile"] = 0                # honest...
            gm.enter_preferences()
            gm.cfg["active_profile"] = 1                # ...then a cheat mode
            gm.leave_preferences()
            self.assertTrue(gm.confessing)
            gm.handle_event(esc)                        # Esc = "never!"
            self.assertFalse(gm.confessing)
            self.assertEqual(gm.cfg["active_profile"], 0)
            gm.state = "settings"
            gm.handle_event(esc)
            self.assertEqual(gm.state, "game")
        finally:                                        # leave the game as found
            gm.confessing = gm.praising = False
            gm._confirm = None
            gm.state = "game"
            gm.toast = None
            gm.cfg["active_profile"] = 3

    def test_live_record_board_is_a_real_run_to_the_target(self):
        # every size and target: the big tiles in a snake, a few small ones,
        # room to move, a score that tiles like these really make - and a run
        # of plain moves (no luck needed) that makes the target
        from collections import deque
        rng = random.Random(2)
        for n in g.BOARD_SIZES:
            for T in g.LIVE_CHOICES:                 # up to 131072, every size
                for _ in range(3):
                    grid, score, moves = g.live_record_board(n, T, rng)
                    flat = [v for r in grid for v in r]
                    self.assertEqual(max(flat), T // 2)
                    self.assertGreaterEqual(flat.count(0), 2)
                    self.assertTrue(all(v == 0 or v & (v - 1) == 0 for v in flat))
                    self.assertEqual(score % 4, 0)
                    t = T.bit_length() - 1
                    self.assertTrue(0.85 * (t - 1) * T / 2 < score < (t - 1) * T, score)
                    self.assertTrue(sum(flat) / 3 < moves < sum(flat) / 1.8)
                    b, _ = B.to_ranks(grid)
                    seen, q, found = {b}, deque([(b, 0)]), None
                    while q and found is None:
                        x, dep = q.popleft()
                        for d in B.DIRS:
                            y, _ = B.move(x, n, d)
                            if y is x or y in seen:
                                continue
                            if max(y) >= t:
                                found = dep + 1
                                break
                            seen.add(y)
                            if dep < 13 and len(seen) < 80000:
                                q.append((y, dep + 1))
                    self.assertIsNotNone(found, (n, T, grid))
                    self.assertLessEqual(found, 13)

    def test_live_record_key_jumps_to_a_ready_board(self):
        gm = self.game
        self.set_board([[2, 4, 0, 0], Z, Z, [0, 0, 0, 2]])
        best = dict(gm.cfg["highscores"])
        try:
            random.seed(6)
            self.key(pygame.K_4)                   # Mode 4: 4 = 4096
            self.assertEqual(gm.board.max_tile(), 2048)
            self.assertTrue(gm.won and gm.keep_going)        # no "you made 2048" now
            self.assertTrue(gm.cheat_used_this_game)
            self.assertEqual(gm.history, [])
            self.assertGreater(gm.board.score, 30000)
            self.assertGreater(gm._move_no, 1000)
            self.assertIsNone(gm.toast)                      # no tell on screen
            self.settle()
            gm._flush_saves(force=True)
            self.assertEqual(g.load_config()["highscores"], best)   # a cheat: best not saved
            # on the way, new tiles land far from the big tile
            g_ = gm.board.grid; n = gm.board.size
            br, bc = max(((r, c) for r in range(n) for c in range(n)), key=lambda rc: g_[rc[0]][rc[1]])
            for d in (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_UP, pygame.K_DOWN):
                before = [r[:] for r in gm.board.grid]
                self.key(d)
                if gm.board.grid != before or gm.animating:
                    break
            at = gm.pending_spawn[2]
            self.assertIsNotNone(at)
            empt = gm.board.empty_cells()
            far = max(abs(r - br) + abs(c - bc) for r, c in empt + [at])
            self.assertEqual(abs(at[0] - br) + abs(at[1] - bc), far)
            self.settle()
            # 8 and 1 = 8192 and 16384
            self.key(pygame.K_8); self.assertEqual(gm.board.max_tile(), 4096)
            self.key(pygame.K_1); self.assertEqual(gm.board.max_tile(), 8192)
            # a slot makes the number picked for it - up to 131072
            gm.cfg["live_targets"] = [4096, 8192, 131072]
            self.key(pygame.K_1); self.assertEqual(gm.board.max_tile(), 65536)
            self.assertEqual(gm._live_target, 131072)
            # a new game ends the help
            gm.new_game(); self.assertIsNone(gm._live_target)
        finally:
            gm._live_target = None
            gm.cfg["live_targets"] = list(g.LIVE_TARGETS)
            self.set_board([[2, 0, 0, 0], Z, Z, Z])

    def press(self, kind, pos):
        """A mouse event at a logical point (the window may be scaled)."""
        vs = self.game.view_scale
        self.game.handle_event(pygame.event.Event(kind, button=1, pos=(pos[0] * vs, pos[1] * vs),
                                                  rel=(0, 0), buttons=(1, 0, 0)))

    def fly(self, until, secs=10.0):
        gm = self.game
        end = time.time() + secs
        while time.time() < end and not until():
            gm.frame(1 / 60)
            time.sleep(0.002)
        self.settle()

    def test_the_autopilot_plays_stops_and_does_not_count(self):
        gm = self.game
        saved = {k: gm.cfg.get(k) for k in ("pilot_pace", "pilot_in_best", "active_profile", "sound", "pilot_on")}
        hs, bt = dict(gm.cfg["highscores"]), dict(gm.cfg.get("best_tiles", {}))
        try:
            gm.cfg.update(pilot_pace="fast", active_profile=0, sound=False, pilot_on=True)
            gm.new_game()
            self.assertFalse(gm.pilot.running)
            gm.frame(1 / 60)
            self.assertTrue(gm.pilot_box.w > 0)               # the icon is on the screen
            # the icon opens the panel; its big button starts the autopilot
            click = lambda p: self.press(pygame.MOUSEBUTTONDOWN, p)
            click(gm.pilot_box.center)
            self.assertEqual(gm.state, "pilot")
            gm._force_draw = True; gm.frame(1 / 60)
            click(gm.pp_actions["auto"][0].center)
            self.assertEqual(gm.state, "game")
            self.assertTrue(gm.pilot.running)
            start = gm._move_no
            self.fly(lambda: gm._move_no >= start + 8)
            self.assertGreaterEqual(gm._move_no, start + 8)    # it plays, by itself
            self.assertTrue(gm.pilot_used_this_game)
            self.assertFalse(gm._counts_for_best())            # its game is not a record...
            gm.cfg["pilot_in_best"] = True
            self.assertTrue(gm._counts_for_best())             # ...unless the player says so
            gm.cfg["pilot_in_best"] = False
            self.assertIsNone(gm._tip_drawn)                   # no tips while it flies
            self.key(pygame.K_LEFT)                            # the player takes the wheel
            self.assertFalse(gm.pilot.running)
            self.settle()                                      # the slide under way ends...
            n = gm._move_no
            self.fly(lambda: False, secs=0.6)
            self.assertEqual(gm._move_no, n)                   # ...and no move after it
            self.assertTrue(gm._game_state()["pilot_used"])    # and a restart remembers
            gm.new_game()
            self.assertFalse(gm.pilot_used_this_game)
            # a 5x5 board: the coach's brain flies it
            gm.board = g.Board(5); gm.board.spawn(); gm.board.spawn()
            gm._board_changed("resync"); self.settle()
            gm.pilot_auto()
            self.fly(lambda: gm._move_no >= 3)
            self.assertGreaterEqual(gm._move_no, 3)
            gm.pilot_stop()
            self.assertFalse(gm.task_possible())               # tasks: 4x4 only
        finally:
            gm.pilot.stop(None)
            gm.cfg.update(saved)
            gm.cfg["highscores"], gm.cfg["best_tiles"] = hs, bt
            gm._cfg_dirty = True; gm._flush_saves(force=True)
            gm.toast = None; gm.new_game(); self.settle()

    def test_the_article_game_is_legal_up_to_131072(self):
        """The game the article plays (packed in it: LZ, a byte a move) is a
        real one: every move by the game's own rules, up to 131072 - and the
        staircase demo too. The packed text is not a script: nothing runs
        before the reader presses the button."""
        import base64, re
        from brain2049 import move
        with open(os.path.join(_HERE, "article.html"), encoding="utf-8") as f:
            html = f.read()
        z = base64.b64decode(re.search(r'<script type="text/plain" id="game131072">([^<]+)<', html).group(1))
        out, p = bytearray(), 0

        def rd():
            nonlocal p
            n = s = 0
            while True:
                c = z[p]; p += 1
                n |= (c & 127) << s; s += 7
                if c < 128:
                    return n
        while p < len(z):
            n = rd(); out += z[p:p + n]; p += n
            if p >= len(z):
                break
            n, back = rd(), rd()
            for _ in range(n):
                out.append(out[-back])
        self.assertEqual(len(out), 32925)                  # the number the article gives
        b = (1, 1) + (0,) * 14
        for i, x in enumerate(out):
            self.assertLess(max(b), 17)
            nb, _ = move(b, 4, x & 3)
            self.assertNotEqual(tuple(nb), tuple(b), "move %d" % i)
            c = x >> 2 & 15
            self.assertEqual(nb[c], 0, "move %d" % i)
            b = tuple(nb[:c]) + (2 if x >> 6 else 1,) + tuple(nb[c + 1:])
        self.assertEqual(max(b), 17)
        plan = re.search(r"hole = 12;\s+var PLAN = (\[\[.*?\]\]);", html).group(1)
        b = tuple(v.bit_length() - 1 for v in (65536, 32768, 16384, 8192, 512, 1024, 2048, 4096,
                                               256, 128, 64, 32, 4, 4, 8, 16))
        import json
        for st in json.loads(plan):
            nb, _ = move(b, 4, st[0])
            self.assertNotEqual(tuple(nb), tuple(b))
            if len(st) > 1:
                self.assertEqual(nb[st[1]], 0)
                nb = nb[:st[1]] + (1,) + nb[st[1] + 1:]
            b = tuple(nb)
        self.assertEqual(max(b), 17)

    def test_the_english_article_is_the_hebrew_one_translated(self):
        """article_en.html is made from article.html (tools/article_en.py):
        every line has its English, and the page is not out of date."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("article_en", os.path.join(_HERE, "tools", "article_en.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        page, missing = m.build()
        self.assertEqual(missing, [], "no English yet in tools/article_en.txt")
        self.assertIsNone(m.HEBREW.search(page))
        with open(os.path.join(_HERE, "article_en.html"), encoding="utf-8") as f:
            self.assertEqual(f.read(), page, "run tools/article_en.py")

    def test_the_article_opens_from_settings_and_needs_nothing_outside(self):
        # one HTML file, the font inside it - it reads offline anywhere; it is
        # copied out of the exe (the unpacked folder goes when the game closes)
        src = os.path.join(os.path.dirname(os.path.abspath(g.__file__)), "article.html")
        def read(p):
            with open(p, encoding="utf-8") as f:
                return f.read()
        html = read(src)
        self.assertIn('dir="rtl"', html)
        self.assertNotRegex(html, r'<(link|img)[^>]+(href|src)="(?!data:|#)')   # no outside files
        self.assertNotRegex(html, r'src="http')
        gm = self.game
        opened, tmp = [], tempfile.mkdtemp()
        real_dir, real_start = g.user_data_dir, getattr(os, "startfile", None)
        g.user_data_dir = lambda: tmp
        os.startfile = lambda p: opened.append(p)
        real_find, real_popen, real_job = g.pilotlink.find_exe, subprocess.Popen, g.pilotlink._dies_with_us
        g.pilotlink.find_exe = lambda *a: None                   # no pilot's exe: the browser
        try:
            gm.state = "settings"; gm.update_status = "error"
            gm._force_draw = True; gm.frame(1 / 60)
            self.assertIsNotNone(gm.s_article)
            self.press(pygame.MOUSEBUTTONDOWN, gm.s_article.rect.center)
            self.assertEqual(opened, [os.path.join(tmp, "article.html")])
            self.assertEqual(read(opened[0]), html)
            # with the pilot's exe: the article's own window (a blocked browser does not matter)
            launched = []
            g.pilotlink.find_exe = lambda *a: "pilot.exe"
            subprocess.Popen = lambda args, **k: launched.append(args) or object()
            g.pilotlink._dies_with_us = lambda proc: None
            gm._force_draw = True; gm.frame(1 / 60)
            self.press(pygame.MOUSEBUTTONDOWN, gm.s_article.rect.center)
            self.assertEqual(launched[0][:3], ["pilot.exe", "--article", os.path.join(tmp, "article.html")])
            self.assertEqual(len(opened), 1)                     # not the browser as well
            # in English: the English article
            was = gm.cfg["language"]
            gm.cfg["language"] = "en"
            gm._force_draw = True; gm.frame(1 / 60)
            self.press(pygame.MOUSEBUTTONDOWN, gm.s_article.rect.center)
            gm.cfg["language"] = was
            self.assertEqual(launched[-1][:3], ["pilot.exe", "--article", os.path.join(tmp, "article_en.html")])
            subprocess.Popen = real_popen
            gm.update_status = "update"; gm.update_available = "9.9.9"
            gm._force_draw = True; gm.frame(1 / 60)
            self.assertIsNone(gm.s_article)                      # the update button keeps its place
            self.assertEqual(gm.s_github.rect.center, (280, 659))
        finally:
            g.user_data_dir = real_dir
            g.pilotlink.find_exe, subprocess.Popen, g.pilotlink._dies_with_us = real_find, real_popen, real_job
            if real_start is not None:
                os.startfile = real_start
            gm.update_status = "error"; gm.update_available = None
            gm.state = "game"; gm._force_draw = True; gm.frame(1 / 60)

    def test_one_move_by_the_pilot_then_the_wheel_is_back(self):
        gm = self.game
        saved = {k: gm.cfg.get(k) for k in ("pilot_pace", "sound", "pilot_on")}
        try:
            gm.cfg.update(pilot_pace="normal", sound=False, pilot_on=True)
            gm.new_game(); self.settle()
            click = lambda p: self.press(pygame.MOUSEBUTTONDOWN, p)
            click(gm.pilot_box.center)
            gm._force_draw = True; gm.frame(1 / 60)
            self.assertEqual(list(gm.pp_actions), ["auto", "one", "task"])
            click(gm.pp_actions["one"][0].center)
            start = gm._move_no
            self.fly(lambda: gm._move_no >= start + 1)
            self.assertFalse(gm.pilot.running)                 # one move, and it lands
            self.fly(lambda: False, secs=0.8)
            self.assertEqual(gm._move_no, start + 1)           # exactly one
            self.assertTrue(gm.pilot_used_this_game)           # still the pilot's move
            gm.pilot_one(); self.fly(lambda: gm._move_no >= start + 2)
            self.fly(lambda: False, secs=0.5)
            self.assertEqual(gm._move_no, start + 2)           # again: one more
        finally:
            gm.pilot.stop(None)
            gm.cfg.update(saved)
            gm.toast = None; gm.new_game(); self.settle()

    def test_a_task_moves_the_tile_where_it_was_dragged(self):
        gm = self.game
        saved = {k: gm.cfg.get(k) for k in ("pilot_pace", "pilot_corner", "sound")}
        try:
            gm.cfg.update(pilot_pace="fast", sound=False, pilot_corner="top_left")
            random.seed(3)
            self.set_board([[2, 4, 0, 0], [8, 0, 0, 0], [16, 0, 0, 0], [512, 2, 0, 0]])
            self.assertTrue(gm.task_possible())
            gm.enter_task(); gm._force_draw = True; gm.frame(1 / 60)
            self.assertEqual(gm.state, "pilot_task")
            ev = self.press
            ev(pygame.MOUSEBUTTONDOWN, gm._task_cell_rect(12).center)   # the 512...
            ev(pygame.MOUSEMOTION, gm._task_cell_rect(13).center)
            ev(pygame.MOUSEBUTTONUP, gm._task_cell_rect(15).center)     # ...to the other corner
            self.assertEqual((gm._task_src, gm._task_dst), (12, 15))
            gm._force_draw = True; gm.frame(1 / 60)
            self.assertIsNotNone(gm.task_corner_box)                    # a corner: "make it mine?"
            ev(pygame.MOUSEBUTTONDOWN, gm.task_corner_box.center)
            self.assertTrue(gm._task_corner)
            gm._force_draw = True; gm.frame(1 / 60)
            ev(pygame.MOUSEBUTTONDOWN, gm.task_go.rect.center)
            self.assertEqual(gm.state, "game")
            self.assertEqual(gm.cfg["pilot_corner"], "bottom_right")
            self.assertEqual(gm.pilot.kind, "task")
            self.fly(lambda: not gm.pilot.running, secs=20)
            self.assertEqual(gm.pilot.status, "done")
            self.assertGreaterEqual(gm.board.grid[3][3], 512)           # it is there
            self.assertIsNotNone(gm.toast)
            # Esc closes the window, a tap on an empty cell first picks nothing
            gm.enter_task(); gm._force_draw = True; gm.frame(1 / 60)
            empty = next(i for i in range(16) if not gm.board.grid[i // 4][i % 4])
            ev(pygame.MOUSEBUTTONDOWN, gm._task_cell_rect(empty).center)
            self.assertIsNone(gm._task_src)
            self.key(pygame.K_ESCAPE)
            self.assertEqual(gm.state, "game")
        finally:
            gm.pilot.stop(None)
            gm.cfg.update(saved)
            gm._cfg_dirty = True; gm._flush_saves(force=True)
            gm.state = "game"; gm.toast = None; gm.new_game(); self.settle()

    def test_the_pilot_panel(self):
        """One panel: start, one move, a task; speed, pace, the corner on a
        little board, counted in the best. From the game and from settings."""
        gm = self.game
        keys = ("pilot_mode", "pilot_pace", "pilot_corner", "pilot_chain", "pilot_in_best", "pilot_on")
        saved = {k: gm.cfg.get(k) for k in keys}
        press = lambda p: self.press(pygame.MOUSEBUTTONDOWN, p)
        draw = lambda: (setattr(gm, "_force_draw", True), gm.frame(1 / 60))
        try:
            for lang in ("he", "en"):
                gm.cfg["language"] = lang
                gm.cfg.update(pilot_corner="bottom_right", pilot_chain="any", pilot_on=True)
                gm.state = "game"; gm.enter_pilot_panel("game"); draw()     # (no pilot window: the panel)
                self.assertEqual(gm.state, "pilot"); draw()
                self.assertIs(gm.cfg["pilot_in_best"], False)            # off unless asked
                press(dict(gm.pp_modes)["gentle"].center); draw()
                self.assertEqual(gm.cfg["pilot_mode"], "gentle")
                press(dict(gm.pp_paces)["calm"].center); draw()
                self.assertEqual(gm.cfg["pilot_pace"], "calm")
                press(gm.pp_in_best.center); draw()
                self.assertIs(gm.cfg["pilot_in_best"], True)
                # the little board: a corner, its neighbours (the chain), the centre
                press(gm.pp_cells[12].center); draw()
                self.assertEqual((gm.cfg["pilot_corner"], gm.cfg["pilot_chain"]), ("bottom_left", "any"))
                press(gm.pp_cells[8].center); draw()                      # above it: a column
                self.assertEqual(gm.cfg["pilot_chain"], "column")
                press(gm.pp_cells[13].center); draw()                     # beside it: a row
                self.assertEqual(gm.cfg["pilot_chain"], "row")
                press(gm.pp_cells[13].center); draw()                     # again: back to the board's
                self.assertEqual(gm.cfg["pilot_chain"], "any")
                press(gm.pp_cells[7].center); draw()                      # not a choice: nothing
                self.assertEqual((gm.cfg["pilot_corner"], gm.cfg["pilot_chain"]), ("bottom_left", "any"))
                press(gm.pp_cells[8].center); press(gm.pp_cells[3].center); draw()
                self.assertEqual((gm.cfg["pilot_corner"], gm.cfg["pilot_chain"]), ("top_right", "any"))
                press(gm.pp_cells[6].center); draw()                      # the centre: any corner
                self.assertEqual(gm.cfg["pilot_corner"], "any")
                rects = ([r for r, _ in gm.pp_actions.values()] + [r for _, r in gm.pp_modes]
                         + [r for _, r in gm.pp_paces] + gm.pp_cells + [gm.pp_in_best, gm.pp_close])
                card = gm._pilot_panel_rect()
                for r in rects:                                           # all of it in the card
                    self.assertTrue(card.contains(r), (lang, r))
                self.assertTrue(0 <= card.x and card.right <= gm.W and 0 <= card.y and card.bottom <= gm.H)
                gm.cfg.update(saved); gm.cfg["pilot_on"] = True
                self.key(pygame.K_ESCAPE)
                self.assertEqual(gm.state, "game")                       # back where it came from
                draw()
                press(gm.pilot_box.center)
                self.assertEqual(gm.state, "pilot"); draw()
                press((5, 5))                                             # a click outside closes it
                self.assertEqual(gm.state, "game")
                self.assertFalse(gm.pilot.running)
        finally:
            gm.cfg.update(saved); gm.cfg["language"] = "he"
            gm._cfg_dirty = True; gm._flush_saves(force=True)
            gm.state = "game"

    def test_the_pilot_panel_fits_the_board_and_the_moment(self):
        """The big button stays where the weak-PC probe clicks it; a bigger
        board shows no choices it does not use; a lost game flies a new one;
        the pace changes while it flies, without stopping it."""
        gm = self.game
        saved = {k: gm.cfg.get(k) for k in ("pilot_pace", "sound", "grid_size")}
        press = lambda p: self.press(pygame.MOUSEBUTTONDOWN, p)
        draw = lambda: (setattr(gm, "_force_draw", True), gm.frame(1 / 60))
        try:
            gm.cfg.update(sound=False, pilot_pace="normal")
            for lang in ("he", "en"):                                     # every hint whole, no "..."
                for m in gm.PP_MODES:
                    t = g.STRINGS[lang]["pp_hint_" + m]
                    self.assertLessEqual(gm.f_tiny.size(t)[0] / gm.SS, 440 - 44, (lang, m))
            for n in (4, 5, 6):
                gm.cfg["grid_size"] = n; gm.new_game(); self.settle()
                gm.enter_pilot_panel("game"); draw()
                self.assertTrue(gm.pp_actions["auto"][0].collidepoint((280, 202)), n)
                card = gm._pilot_panel_rect()
                rects = [r for r, _ in gm.pp_actions.values()] + [r for _, r in gm.pp_paces] + [gm.pp_in_best]
                for r in rects:
                    self.assertTrue(card.contains(r), (n, r))
                self.assertEqual(bool(gm.pp_modes), n == 4)               # 5x5, 6x6: no thinking...
                self.assertEqual(bool(gm.pp_cells), n == 4)               # ...and no corner to pick
                self.key(pygame.K_ESCAPE)
            gm.cfg["grid_size"] = 4; gm.new_game(); self.settle()
            # a lost game: the big button flies a new one
            self.set_board([[2, 4, 2, 4], [4, 2, 4, 2], [2, 4, 2, 4], [4, 2, 4, 8]])
            self.assertFalse(gm.board.can_move())
            gm.enter_pilot_panel("game"); draw()
            self.assertFalse(gm.pp_actions["one"][1])
            press(gm.pp_actions["auto"][0].center)
            self.assertTrue(gm.board.can_move())
            self.assertTrue(gm.pilot.running)
            # while it flies: the chip's pace button goes round; + and - stop at the ends
            draw()
            press(gm.pilot_pace_btn.center)
            self.assertEqual(gm.cfg["pilot_pace"], "fast")
            self.assertTrue(gm.pilot.running)
            press(gm.pilot_pace_btn.center)
            self.assertEqual(gm.cfg["pilot_pace"], "calm")
            self.key(pygame.K_MINUS)
            self.assertEqual(gm.cfg["pilot_pace"], "calm")
            self.key(pygame.K_PLUS); self.key(pygame.K_PLUS); self.key(pygame.K_PLUS)
            self.assertEqual(gm.cfg["pilot_pace"], "fast")
            self.assertTrue(gm.pilot.running)
            press(gm.pilot_stop_btn.center)
            self.assertFalse(gm.pilot.running)
        finally:
            gm.pilot.stop(None)
            gm.cfg.update(saved)
            gm._cfg_dirty = True; gm._flush_saves(force=True)
            gm.state = "game"; gm.toast = None; gm.new_game(); self.settle()

    def test_a_player_who_never_tried_the_pilot_is_invited(self):
        """After a while at play, a player whose pilot was never on gets a
        window at a quiet moment (a new board) that nothing gets past; "not
        now" and it comes once more an hour of play later, then never; "to
        settings" opens them with the pilot's row lit up; a player who has
        turned it on never sees it."""
        gm = self.game
        saved = {k: gm.cfg.get(k) for k in ("pilot_on", "pilot_warned", "pilot_invites",
                                            "play_secs", "sound")}
        press = lambda p: self.press(pygame.MOUSEBUTTONDOWN, p)
        draw = lambda: (setattr(gm, "_force_draw", True), gm.frame(1 / 60))
        try:
            self.assertEqual((g.default_config()["play_secs"], g.default_config()["pilot_invites"]), (0, 0))
            gm.cfg.update(pilot_on=False, pilot_warned=False, pilot_invites=0, play_secs=0, sound=False)
            gm._play_t = None                                  # from move to move, 20 s at most
            gm._count_play(); gm._play_t -= 600; gm._count_play()
            self.assertAlmostEqual(gm.cfg["play_secs"], 20.0, delta=0.5)
            gm.new_game(); self.settle()
            self.assertIsNone(gm._confirm)                     # too early
            gm.cfg["play_secs"] = gm.INVITE_AFTER[0]
            gm.new_game(); self.settle(); draw()
            self.assertEqual(gm._confirm[1], "pilot_invite")
            self.assertEqual(gm.cfg["pilot_invites"], 1)
            grid = [r[:] for r in gm.board.grid]
            self.key(pygame.K_LEFT); self.key(pygame.K_DOWN)   # no move under it
            press(gm.refresh_box.center)                       # nor a new game
            self.assertEqual(gm.board.grid, grid)
            self.assertEqual(gm._confirm[1], "pilot_invite")
            press(gm.cfm_no.rect.center)                       # not now
            self.assertIsNone(gm._confirm)
            self.assertEqual(gm.state, "game")
            gm.new_game(); self.settle()
            self.assertIsNone(gm._confirm)                     # not again so soon
            gm.cfg["play_secs"] = gm.INVITE_AFTER[1]
            gm.new_game(); self.settle(); draw()
            self.assertEqual(gm._confirm[1], "pilot_invite")
            press(gm.cfm_yes.rect.center)                      # to the settings, its row lit
            self.assertIsNone(gm._confirm)
            self.assertEqual(gm.state, "settings")
            self.assertGreater(gm._glow_pilot_until, time.monotonic())
            self.assertTrue(gm._moving())                      # the ring pulses
            draw()
            gm.state = "game"; gm._glow_pilot_until = 0.0
            gm.cfg["play_secs"] = 10 ** 6
            gm.new_game(); self.settle()
            self.assertIsNone(gm._confirm)                     # twice at most
            gm.cfg.update(pilot_invites=0, pilot_warned=True)  # turned on once: never
            gm.new_game(); self.settle()
            self.assertIsNone(gm._confirm)
            gm.cfg.update(pilot_warned=False, pilot_on=True)
            gm.new_game(); self.settle()
            self.assertIsNone(gm._confirm)
        finally:
            gm._confirm = None; gm._glow_pilot_until = 0.0
            gm.cfg.update(saved)
            gm._cfg_dirty = True; gm._flush_saves(force=True)
            gm.state = "game"; gm.new_game(); self.settle()

    def test_the_pilot_window_flies_the_game_over_its_link(self):
        """The plane opens the pilot's own window (here a stand-in that
        records what the game tells it): the game hands it each settled
        board, makes its move at the pace, takes the wheel back on an arrow,
        keeps its settings, and the settings' switch takes it all away."""
        gm = self.game
        saved = {k: gm.cfg.get(k) for k in ("pilot_pace", "pilot_mode", "pilot_corner", "pilot_chain",
                                            "sound", "grid_size", "pilot_on", "pilot_warned")}
        press = lambda p: self.press(pygame.MOUSEBUTTONDOWN, p)
        draw = lambda: (setattr(gm, "_force_draw", True), gm.frame(1 / 60))

        class Fake:
            def __init__(self):
                self.sent, self.inbox, self.closed = [], [], False
            def poll(self):
                out, self.inbox = self.inbox, []
                return out
            @property
            def alive(self):
                return not self.closed
            def send(self, line):
                self.sent.append(line)
            def close(self, wait=0):
                self.closed = True
        fake = Fake()
        find, make = g.pilotlink.find_exe, g.pilotlink.PilotLink
        g.pilotlink.find_exe = lambda *a: "2049 Pilot.exe"
        g.pilotlink.PilotLink = lambda *a, **k: fake
        try:
            gm.cfg.update(sound=False, pilot_pace="fast", grid_size=4, pilot_on=True,
                          pilot_mode="auto", pilot_corner="bottom_right", pilot_chain="any")
            gm.new_game(); self.settle(); draw()
            press(gm.pilot_box.center)                         # the plane: its window, no panel
            self.assertIs(gm.plink, fake)
            self.assertEqual(gm.state, "game")
            gm.frame(1 / 60)
            self.assertTrue(any(m.startswith("cfg mode=auto corner=bottom_right chain=any pace=fast lang=") for m in fake.sent), fake.sent)
            was = gm.cfg["language"]                           # the player switches language: its window follows
            for lang in ("en", "he", was):
                gm.cfg["language"] = lang; gm.frame(1 / 60)
                self.assertTrue([m for m in fake.sent if m.startswith("cfg ")][-1].endswith(" lang=" + lang))
            last = [l.split() for l in fake.sent if l.startswith("board ")][-1]
            self.assertEqual((last[1], last[-1]), (str(gm._link_seq), "play"))
            self.assertEqual(len(last[2].split(",")), 16)
            press(gm.pilot_box.center)                         # again: its window comes back
            self.assertEqual(fake.sent[-1], "show")
            # it flies: its move for this board is made; one for an old board is not
            self.set_board([[0, 0, 0, 2], [0, 0, 0, 0], [0, 0, 0, 4], [0, 0, 0, 0]])
            gm.frame(1 / 60)
            seq, moves = gm._link_seq, gm._move_no
            fake.inbox += [["flying", "1"], ["move", str(seq), "left"]]
            self.fly(lambda: gm._move_no > moves, secs=3)
            self.assertEqual(gm._move_no, moves + 1)
            self.assertTrue(gm.pilot_used_this_game)
            self.assertGreater(gm._link_seq, seq)              # the new board went to it
            moves = gm._move_no
            fake.inbox.append(["move", str(seq), "right"])
            for _ in range(15):
                gm.frame(1 / 60)
            self.assertEqual(gm._move_no, moves)
            # "one move": its three lines come together - the move is still made, then it lands
            fake.inbox += [["flying", "0", "stopped"]]; gm.frame(1 / 60)
            self.assertFalse(gm._link_flying)
            moves, seq = gm._move_no, gm._link_seq
            fake.inbox += [["flying", "1"], ["move", str(seq), "up"], ["flying", "0", "done"]]
            self.fly(lambda: gm._move_no > moves, secs=3)
            self.assertEqual(gm._move_no, moves + 1)
            for _ in range(30):
                gm.frame(1 / 60)
            self.assertFalse(gm._link_flying)
            self.assertFalse(gm._link_landing)
            # stopped by the player with a move on the way: that move is not made
            moves, seq = gm._move_no, gm._link_seq
            fake.inbox += [["flying", "1"], ["move", str(seq), "down"], ["flying", "0", "player"]]
            for _ in range(15):
                gm.frame(1 / 60)
            self.assertEqual(gm._move_no, moves)
            fake.inbox += [["flying", "1"]]; gm.frame(1 / 60)
            # an arrow takes the wheel: it is told to stop, and it is not a move
            self.assertTrue(gm._link_flying)
            n = len(fake.sent)
            self.key(pygame.K_RIGHT)
            self.assertIn("stop", fake.sent[n:])
            self.assertFalse(gm._link_flying)
            self.assertEqual(gm._move_no, moves)
            # its settings come here (and are not echoed back); the game's go there
            fake.inbox.append(["cfg", "mode=thorough", "corner=any", "chain=any", "pace=calm"])
            n = len(fake.sent); gm.frame(1 / 60)
            self.assertEqual((gm.cfg["pilot_mode"], gm.cfg["pilot_corner"], gm.cfg["pilot_pace"]),
                             ("auto", "any", "calm"))          # an old pilot's "thorough" = auto now
            fake.inbox.append(["cfg", "mode=gentle"]); gm.frame(1 / 60)
            self.assertEqual(gm.cfg["pilot_mode"], "gentle")
            fake.inbox.append(["cfg", "mode=auto"]); gm.frame(1 / 60)
            self.assertFalse(any(l.startswith("cfg") for l in fake.sent[n:]))
            gm.cfg["pilot_pace"] = "normal"; gm.frame(1 / 60)
            self.assertTrue(any(l.startswith("cfg ") and "pace=normal" in l for l in fake.sent[n:]))
            # "move a tile" opens the game's task window; meanwhile the board is "away"
            fake.inbox.append(["task"]); gm.frame(1 / 60)
            self.assertEqual(gm.state, "pilot_task")
            gm.frame(1 / 60)
            self.assertEqual([l for l in fake.sent if l.startswith("board ")][-1].split()[-1], "away")
            self.key(pygame.K_ESCAPE); self.assertEqual(gm.state, "game")
            # a lost game: "new game" from its window starts one
            self.set_board([[2, 4, 2, 4], [4, 2, 4, 2], [2, 4, 2, 4], [4, 2, 4, 8]])
            gm.frame(1 / 60)
            self.assertEqual([l for l in fake.sent if l.startswith("board ")][-1].split()[-1], "over")
            fake.inbox.append(["newgame"]); gm.frame(1 / 60)
            self.assertTrue(gm.board.can_move())
            # a bigger board: the plane opens the panel in the game
            gm.cfg["grid_size"] = 5; gm.new_game(); self.settle(); draw()
            press(gm.pilot_box.center)
            self.assertEqual(gm.state, "pilot")
            self.key(pygame.K_ESCAPE)
            gm.cfg["grid_size"] = 4; gm.new_game(); self.settle()
            # the settings: one row - a switch (the whole row), and when on a
            # small box for the best; off closes its window and takes the plane
            # off the game screen. Everything else is in the pilot's own window.
            gm.state = "settings"; draw()
            self.assertIsNotNone(gm.s_pilot_best)
            best = gm.cfg["pilot_in_best"]
            press(gm.s_pilot_best.center); draw()
            self.assertEqual(gm.cfg["pilot_in_best"], not best)
            self.assertTrue(gm.cfg["pilot_on"])              # the box is not the switch
            press(gm.s_pilot_switch.center)
            self.assertFalse(gm.cfg["pilot_on"])
            self.assertEqual(gm.state, "settings")
            self.assertTrue(fake.closed)
            self.assertIsNone(gm.plink)
            draw()
            self.assertIsNone(gm.s_pilot_best)               # off: no box
            gm.state = "game"; draw()
            self.assertEqual(gm.pilot_box.w, 0)
            # on again: the first time, a warning; "not now" keeps it off
            self.assertFalse(g.default_config()["pilot_on"])  # a new player starts without it
            gm.cfg["pilot_warned"] = False
            gm.state = "settings"; draw()
            press(gm.s_pilot.rect.center)                    # anywhere on the row
            self.assertFalse(gm.cfg["pilot_on"])
            self.assertEqual(gm._confirm[1], "pilot_on")
            draw()
            self.assertEqual(gm.cfm_no.label, gm.L("pilot_warn_no"))
            self.key(pygame.K_ESCAPE)
            self.assertIsNone(gm._confirm)
            self.assertFalse(gm.cfg["pilot_on"])
            self.assertFalse(gm.cfg["pilot_warned"])
            press(gm.s_pilot.rect.center); draw()
            press(gm.cfm_yes.rect.center)                    # read it, and yes
            self.assertTrue(gm.cfg["pilot_on"])
            self.assertTrue(gm.cfg["pilot_warned"])
            draw(); press(gm.s_pilot_switch.center)
            self.assertFalse(gm.cfg["pilot_on"])
            draw(); press(gm.s_pilot.rect.center)            # read once: no warning again
            self.assertIsNone(gm._confirm)
            self.assertTrue(gm.cfg["pilot_on"])
            gm.state = "game"; draw()
            self.assertGreater(gm.pilot_box.w, 0)
        finally:
            g.pilotlink.find_exe, g.pilotlink.PilotLink = find, make
            gm._link_close()
            gm.cfg.update(saved)
            gm._cfg_dirty = True; gm._flush_saves(force=True)
            gm.state = "game"; gm.toast = None; gm.new_game(); self.settle()

    def test_tip_animations_are_short_and_stay_out_of_the_way(self):
        gm = self.game
        saved = gm.cfg.get("show_tips"), gm.cfg.get("sound"), gm.cfg.get("render_quality"), gm._quality
        try:
            gm.cfg["show_tips"] = True; gm.cfg["sound"] = False
            gm._set_quality(max(g.RENDER_QUALITIES))     # a computer that draws sharp
            self.set_board([[2, 4, 8, 2], [4, 16, 32, 0], [8, 64, 256, 0], [128, 512, 2048, 0]])

            def show(key, params, track=None):
                gm._tip = None; gm.frame(1 / 60)
                gm._fx = []
                gm._tip = B.Tip(key, 3, 0, params, kind="praise", track=track)
                gm._tip_since = time.monotonic()
                gm._force_draw = True; gm.frame(1 / 60)
                return [f["kind"] for f in gm._fx]

            # a first 2048: rings and particles, all of it gone within 600 ms
            self.assertEqual(show("tip_good_record", {"value": 2048, "prev": 1024}), ["cele"])
            self.assertEqual(gm._fx[0]["tier"], 3); self.assertTrue(gm._fx[0]["parts"])
            self.assertTrue(all(f["dur"] <= 0.6 for f in gm._fx))
            self.assertTrue(gm._busy())                  # frames keep coming meanwhile
            for f in gm._fx:
                f["t0"] -= 0.61
            gm._tip_in_t0 -= 1.3
            self.assertFalse(gm._fx_alive())
            gm.frame(1 / 60)
            # the same tile again, or a game that does not count: only a small ring
            show("tip_good_record", {"value": 2048, "prev": 2048})
            self.assertEqual((gm._fx[0]["tier"], gm._fx[0]["parts"]), (0, []))
            show("tip_good_record", {"value": 2048})
            self.assertEqual(gm._fx[0]["tier"], 0)
            # the tiles a tip is about get a frame
            show("tip_corner_back", {"value": 2048})
            self.assertEqual(gm._tip_cells, [(3, 2)])
            gm.board.grid[3][2], gm.board.grid[3][3] = 0, 2048    # it moved: the frame follows
            gm._force_draw = True; gm.frame(1 / 60)
            self.assertEqual(gm._tip_cells, [(3, 3)])
            gm.board.grid[3][2], gm.board.grid[3][3] = 2048, 0
            show("tip_two_join", {"value": 4})
            self.assertEqual(sorted(gm._tip_cells), [(0, 1), (1, 0)])
            show("tip_review_merge", {"dir": 1, "value": 4}, track=5)
            self.assertEqual(gm._tip_cells, [(1, 1)])
            self.assertIn("edge", [f["kind"] for f in gm._fx])  # an arrow: that side flashes
            self.assertEqual(gm._fx[0]["dir"], "right")
            self.assertEqual(show("tip_good_best", {}), ["best"])
            # a slower computer: the plain version - no particles, no flash, no shake
            gm._set_quality(min(g.RENDER_QUALITIES))
            show("tip_good_record", {"value": 2048, "prev": 1024})
            self.assertEqual(gm._fx[0]["parts"], [])
            self.assertNotIn("edge", show("tip_review_merge", {"dir": 1, "value": 4}))
            # a tip with nothing to say draws nothing, and does not break the frame
            show("tip_no_such_key", {})
            # tips off: no animation at all
            gm.cfg["show_tips"] = False
            self.assertEqual(show("tip_good_best", {}), [])
            self.assertEqual(gm._tip_cells, [])
        finally:
            gm.cfg["show_tips"], gm.cfg["sound"] = saved[:2]
            gm._set_quality(saved[3]); gm.cfg["render_quality"] = saved[2]
            gm._tip = None; gm._fx = []
            gm._board_changed("resync"); self.settle()

    def test_game_over_is_a_strip_under_the_board_with_the_records(self):
        gm = self.game
        dead = [[2, 4, 8, 16], [4, 8, 16, 32], [8, 16, 32, 64], [16, 32, 64, 2048]]
        saved = dict(gm.cfg["highscores"]), dict(gm.cfg.get("best_tiles", {}))
        prof = gm.cfg["active_profile"]
        try:
            gm.cfg["active_profile"] = 0          # Mode 1: no cheat keys - a game that counts
            gm.new_game()
            self.assertEqual(gm._records, {})
            gm.cfg["highscores"]["4"] = 20000; gm.cfg["best_tiles"]["4"] = 1024
            self.set_board(dead); gm.board.score = 23456
            gm.update_highscore()
            self.assertEqual(gm._records, {"tile": 2048, "score": 23456})
            st = gm._game_state()                 # a dead board is not saved...
            self.assertIsNone(st)
            gm.frame(1 / 60)
            self.assertEqual(gm._overlay_kind(), "over")
            b = gm.overlay_buttons["new"]
            bx0, by0, board_px, _, _ = gm.board_geometry()
            self.assertGreaterEqual(b.rect.top, by0 + board_px)   # under the board, not on it
            self.key(pygame.K_RETURN)             # Enter = new game, records start over
            self.assertTrue(gm.board.can_move())
            self.assertEqual(gm._records, {})
            # ...but a live game keeps what it broke across a restart
            gm._records = {"score": 30000}
            self.assertEqual(gm._game_state()["records"], {"score": 30000})
            # the very first game (no best yet) is no record; small tiles neither
            gm.cfg["highscores"]["4"] = 0; gm.cfg["best_tiles"]["4"] = 0
            gm._records = {}
            self.set_board([[64, 0, 0, 0], Z, Z, [0, 0, 0, 2]]); gm.board.score = 500
            gm.update_highscore()
            self.assertEqual(gm._records, {})
        finally:
            gm.cfg["highscores"], gm.cfg["best_tiles"] = saved
            gm.cfg["active_profile"] = prof
            gm._records = {}
            self.set_board([[2, 0, 0, 0], Z, Z, Z])
            gm._cfg_dirty = True; gm._flush_saves(force=True)   # nothing fake left on disk

    def test_live_targets_in_the_config(self):
        ok = g._sanitize_config(dict(g.default_config(), live_targets=[131072, 4096, 65536]))
        self.assertEqual(ok["live_targets"], [131072, 4096, 65536])
        for bad in (None, "x", [4096, 8192], [4096, 8192, 1000], [True, 8192, 16384], [4096, 8192, 262144]):
            c = g._sanitize_config(dict(g.default_config(), live_targets=bad))
            self.assertEqual(c["live_targets"], list(g.LIVE_TARGETS), bad)

    def test_live_record_slots_on_the_refuge_screen(self):
        gm = self.game
        try:
            for lang in ("he", "en"):
                gm.cfg["language"] = lang
                gm.enter_preferences()
                gm.draw_preferences()
                boxes = dict(gm.p_rows)
                self.assertEqual(set(g.ACTION_KEYS) - set(boxes), set())
                live = [boxes[a] for a in g.LIVE_ACTIONS]
                xs = [r.x for r in live]
                # smallest target first, in reading order
                self.assertEqual(xs, sorted(xs, reverse=(lang == "he")))
                for r in boxes.values():
                    self.assertLessEqual(r.bottom, gm.H - 34)    # above the note line
                # the two checkboxes share a row, and both still toggle
                self.assertEqual(gm.p_persist.y, gm.p_countbest.y)
                self.assertFalse(gm.p_persist.colliderect(gm.p_countbest))
                # a slot takes a key like any assist; a key in use moves over
                x, y = live[1].center; vs = gm.view_scale
                gm.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (x * vs, y * vs), "button": 1}))
                self.assertEqual(gm.capturing_action, "live_8192")
                self.key(pygame.K_9)
                self.assertEqual(gm.profile()["map"]["live_8192"], pygame.K_9)
                gm.profile()["map"]["live_8192"] = pygame.K_8
                # the arrows over a slot pick its number: right = bigger,
                # round from the top; the keys stay as they were
                arrows = {(a, d): r for a, d, r in gm.p_live_arrows}
                self.assertEqual(len(arrows), 2 * len(g.LIVE_ACTIONS))
                for r in arrows.values():
                    self.assertFalse(any(r.colliderect(b) for b in live))
                def click(a, d):
                    x, y = arrows[(a, d)].center
                    gm.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (x * vs, y * vs), "button": 1}))
                    gm.draw_preferences()
                for _ in range(3):
                    click("live_16384", 1)
                self.assertEqual(gm.cfg["live_targets"], [4096, 8192, 131072])
                click("live_16384", 1)
                self.assertEqual(gm.cfg["live_targets"][2], 4096)
                click("live_4096", -1)
                self.assertEqual(gm.cfg["live_targets"][0], 131072)
                self.assertIsNone(gm.capturing_action)
                self.assertEqual(gm.profile()["map"]["live_8192"], pygame.K_8)
                gm.cfg["live_targets"] = list(g.LIVE_TARGETS)
                gm.cheat_dirty = False; gm.state = "game"
        finally:
            gm.cfg["language"] = "he"; gm.state = "game"; gm.capturing_action = None

    def test_resume_after_restart(self):
        self.set_board([[2, 4, 8, 16], Z, [0, 0, 4, 0], [0, 0, 0, 2]])
        self.game.board.score = 1234
        self.game.cheat_used_this_game = True
        g.save_game_state(self.game._game_state())
        g2 = g.Game.__new__(g.Game)
        st = g.load_game_state()
        self.assertEqual(st["grid"][0], [2, 4, 8, 16])
        self.assertEqual(st["score"], 1234)
        self.assertTrue(st["cheat_used"])           # no best-score laundering


# ===========================================================================
#  Updates (against local file:// "releases" - never GitHub)
# ===========================================================================
class TestUpdates(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="2049_upd_")
        self.game = g.Game.__new__(g.Game)          # no window needed
        self.game.cfg = g.default_config()

    def tearDown(self):
        os.environ.pop("TWENTY49_UPDATE_API", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def url(self, name):
        return "file:///" + os.path.join(self.dir, name).replace("\\", "/")

    def release(self, tag, exe_bytes=None, setup_bytes=None):
        assets = []
        for name, data in (("2049.exe", exe_bytes), ("2049_Setup.exe", setup_bytes)):
            if data is not None:
                with open(os.path.join(self.dir, name), "wb") as f:
                    f.write(data)
                assets.append({"name": name, "size": len(data),
                               "browser_download_url": self.url(name)})
        with open(os.path.join(self.dir, "api.json"), "w", encoding="utf-8") as f:
            json.dump({"tag_name": tag, "assets": assets}, f)
        os.environ["TWENTY49_UPDATE_API"] = self.url("api.json")

    def check(self, installed=False):
        self.game._is_installed = lambda: installed
        _REAL_UPDATE_CHECK(self.game)
        end = time.time() + 10
        while self.game.update_status == "checking" and time.time() < end:
            time.sleep(0.02)
        return self.game.update_status

    def test_newer_release_portable_gets_the_exe(self):
        exe = b"MZ" + os.urandom(200000)
        self.release("v9.9.0", exe, b"MZ" + os.urandom(150000))
        self.assertEqual(self.check(installed=False), "update")
        self.assertEqual(self.game.update_available, "9.9.0")
        self.assertTrue(self.game.update_download_url.endswith("/2049.exe"))
        self.assertEqual(self.game.update_kind, "exe")
        self.assertEqual(self.game.update_size, len(exe))

    def test_newer_release_installed_gets_the_installer(self):
        self.release("v9.9.0", b"MZ" + os.urandom(200000), b"MZ" + os.urandom(150000))
        self.assertEqual(self.check(installed=True), "update")
        self.assertTrue(self.game.update_download_url.endswith("/2049_Setup.exe"))
        self.assertEqual(self.game.update_kind, "installer")

    def test_same_version_is_latest(self):
        self.release("v" + g.APP_VERSION, b"MZ" + os.urandom(200000))
        self.assertEqual(self.check(), "latest")
        self.release(g.APP_VERSION + ".0", b"MZ" + os.urandom(200000))
        self.assertEqual(self.check(), "latest")          # 0.18.0.0 == 0.18.0

    def test_offline(self):
        os.environ["TWENTY49_UPDATE_API"] = self.url("missing.json")
        self.assertEqual(self.check(), "error")

    def download(self):
        self.game.start_update()
        end = time.time() + 15
        while self.game.update_status == "downloading" and time.time() < end:
            time.sleep(0.02)
        return self.game.update_status

    def test_download_is_verified(self):
        good = b"MZ" + os.urandom(300000)
        self.release("v9.9.0", good)
        self.check()
        self.assertEqual(self.download(), "apply")           # ready to apply
        with open(self.game._update_file, "rb") as f:
            self.assertEqual(f.read(), good)
        self.assertAlmostEqual(self.game.update_progress, 1.0)

    def test_corrupt_download_is_refused(self):
        self.release("v9.9.0", b"<html>not a program</html>" + b"x" * 200000)
        self.check()
        self.assertEqual(self.download(), "failed")

    def test_truncated_download_is_refused(self):
        self.release("v9.9.0", b"MZ" + os.urandom(300000))
        self.check()
        self.game.update_size += 1000                         # less than promised
        self.assertEqual(self.download(), "failed")

    def test_version_compare(self):
        gt = g.Game._version_gt
        self.assertTrue(gt("0.18.1", "0.18.0"))
        self.assertTrue(gt("1.0", "0.99.9"))
        self.assertFalse(gt("1.0", "1.0.0"))
        self.assertFalse(gt("1.0.0", "1.0"))


# ===========================================================================
#  One copy at a time
# ===========================================================================
@unittest.skipUnless(sys.platform == "win32", "Windows mutex")
class TestSingleInstance(unittest.TestCase):
    def test_second_copy_is_refused(self):
        code = (
            "import importlib.util,os;"
            "os.environ['SDL_VIDEODRIVER']='dummy';"
            "s=importlib.util.spec_from_file_location('g',r'%s');"
            "g=importlib.util.module_from_spec(s);s.loader.exec_module(g);"
            "g.SINGLE_INSTANCE_NAME='BeniaBot.2049.TestInstance';"
            "a=g.acquire_single_instance();"
            "h=g._instance_handle;"
            "b=g.acquire_single_instance();"
            "print(a,b)" % _GAME_PY)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                             text=True, encoding="utf-8", errors="replace",
                             timeout=60).stdout.strip().splitlines()
        self.assertEqual(out[-1], "True False")


class TestVersions(unittest.TestCase):
    """One version everywhere. The web page loads its engine as
    brain2049.js?v=VERSION and the service worker caches by URL: if the two
    disagree, a returning visitor runs the new page with the old engine."""
    def test_versions_agree(self):
        import re
        def read(name):
            with open(os.path.join(_HERE, name), encoding="utf-8") as f:
                return f.read()
        v = g.APP_VERSION
        html, sw, iss = read("index.html"), read("sw.js"), read("installer.iss")
        self.assertIn('const APP_VERSION = "%s";' % v, html)
        self.assertIn('<script src="brain2049.js?v=%s"></script>' % v, html)
        self.assertIn('const CACHE = "2049-v%s";' % v, sw)
        self.assertIn('"brain2049.js?v=%s"' % v, sw)
        self.assertIn('#define MyAppVersion "%s"' % v, iss)
        # no other, unversioned way in
        self.assertEqual(len(re.findall(r'src="brain2049\.js', html)), 1)


class TestCompile(unittest.TestCase):
    def test_py_compile(self):
        import py_compile
        py_compile.compile(_GAME_PY, doraise=True)
        py_compile.compile(os.path.join(_HERE, "brain2049.py"), doraise=True)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
