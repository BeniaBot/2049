# -*- coding: utf-8 -*-
"""CPU and memory of the real game loop (Game.run), headless:
idle, then a long run of moves, then idle again. One sample a second.

    python tools/power_probe.py [idle_s] [play_s] [move_every_ms]

Prints per phase: mean CPU % of one core, and memory (RSS) at the start
and the end - a battery drain shows as CPU at rest, a leak as RSS that
keeps rising while playing.
"""
import os
import subprocess
import sys
import time

if len(sys.argv) > 1 and sys.argv[1] == "--child":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from diag_common import load_game
    import random
    import tempfile
    import threading
    import pygame
    idle_s, play_s, every = float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4]) / 1000
    g = load_game()
    tmp = tempfile.mkdtemp()
    g.CONFIG_PATH = os.path.join(tmp, "c.json")
    g.GAME_PATH = os.path.join(tmp, "g.json")
    g.Game._start_update_check = lambda self: setattr(self, "update_status", "latest")
    game = g.Game()

    def driver():
        rng = random.Random(1)
        keys = [pygame.K_LEFT, pygame.K_DOWN, pygame.K_RIGHT, pygame.K_UP]
        time.sleep(idle_s)
        print("PHASE play", flush=True)
        end = time.time() + play_s
        while time.time() < end:
            k = keys[rng.choice((0, 0, 1, 1, 2, 3))]
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, {"key": k, "mod": 0, "unicode": "", "scancode": 0}))
            pygame.event.post(pygame.event.Event(pygame.KEYUP, {"key": k, "mod": 0, "unicode": "", "scancode": 0}))
            time.sleep(every)
            if not game.board.can_move():
                game.new_game()
        print("PHASE idle2", flush=True)
        time.sleep(idle_s)
        game.running = False
        pygame.event.post(pygame.event.Event(pygame.USEREVENT))
    threading.Thread(target=driver, daemon=True).start()
    print("PHASE idle1", flush=True)
    game.run()
    sys.exit(0)

import psutil
idle_s = sys.argv[1] if len(sys.argv) > 1 else "20"
play_s = sys.argv[2] if len(sys.argv) > 2 else "90"
every = sys.argv[3] if len(sys.argv) > 3 else "180"
p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--child", idle_s, play_s, every],
                     stdout=subprocess.PIPE, text=True, bufsize=1)
proc = psutil.Process(p.pid)
phase, samples = "start", {}
import threading
lines = []
threading.Thread(target=lambda: [lines.append(l) for l in p.stdout], daemon=True).start()
proc.cpu_percent(None)
while p.poll() is None:
    time.sleep(1)
    for l in lines[:]:
        if l.startswith("PHASE"):
            phase = l.split()[1]
        lines.remove(l)
    try:
        samples.setdefault(phase, []).append((proc.cpu_percent(None), proc.memory_info().rss / 2**20))
    except psutil.NoSuchProcess:
        break
for ph, s in samples.items():
    if len(s) < 3:
        continue
    s = s[1:]                                     # the first second of a phase is a mix
    cpu = sum(c for c, _ in s) / len(s)
    print("%-6s %3d s  CPU %5.1f%% of a core   memory %6.1f -> %6.1f MB (max %6.1f)"
          % (ph, len(s), cpu, s[0][1], s[-1][1], max(m for _, m in s)))
