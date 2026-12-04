# מדידת שלבי הפריים: מה על החוט הראשי לוקח זמן
import os, sys, time, random, tempfile, collections, pygame
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.join(sys.argv[1], "tools"))
from diag_common import B, load_game
g = load_game()
tmp = tempfile.mkdtemp()
g.CONFIG_PATH = os.path.join(tmp, "c.json"); g.GAME_PATH = os.path.join(tmp, "g.json")
g.Game._start_update_check = lambda self: None
T = collections.defaultdict(list)
def wrap(cls, name):
    f = getattr(cls, name)
    def w(*a, **k):
        t = time.perf_counter()
        try: return f(*a, **k)
        finally: T[name].append(time.perf_counter() - t)
    setattr(cls, name, w)
for n in ("_poll_brain", "_tick_tip", "_pilot_step", "_flush_saves", "draw_game", "finish_move", "handle_move", "_save_game", "_board_changed"):
    wrap(g.Game, n)
orig = g.brain.Analysis.of_grid
def of_grid(grid):
    t = time.perf_counter(); r = orig(grid); T["worker:of_grid"].append(time.perf_counter() - t); return r
g.brain.Analysis.of_grid = staticmethod(of_grid)
co = type(None)
game = g.Game(); game.cfg["grid_size"] = 4; game.cfg["show_tips"] = True; game.new_game()
wrap(type(game.coach), "on_move")
keys = [pygame.K_DOWN, pygame.K_LEFT, pygame.K_DOWN, pygame.K_RIGHT]
mode = sys.argv[2] if len(sys.argv) > 2 else "keys"
t_end = time.perf_counter() + 25; nxt = 0; i = 0; last = time.perf_counter()
if mode == "pilot": game.pilot_auto()
while time.perf_counter() < t_end:
    now = time.perf_counter()
    if mode == "keys" and now >= nxt:
        game.handle_event(pygame.event.Event(pygame.KEYDOWN, {"key": keys[i % 4], "mod": 0, "unicode": "", "scancode": 0})); i += 1
        nxt = now + 0.15
        if game.state != "game" or (not game.board.can_move()): game.new_game()
    t0 = time.perf_counter(); game.frame(min(now - last, 0.1)); T["FRAME"].append(time.perf_counter() - t0)
    last = now
    sl = 1/60 - (time.perf_counter() - now)
    if sl > 0: time.sleep(sl)
for k, v in sorted(T.items()):
    v = sorted(v); print("%-22s n=%4d  p50 %6.2f  p99 %6.2f  max %6.2f ms  total %6.0f ms" % (k, len(v), 1000*v[len(v)//2], 1000*v[int(len(v)*.99)], 1000*v[-1], 1000*sum(v)))
