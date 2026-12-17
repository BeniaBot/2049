"""
2049  -  Enhanced 2048, classic look, Hebrew by default, real slide animation.
Fully offline. Compile to a single .exe with PyInstaller (see build_exe.bat).

Every hidden assist looks exactly like an ordinary move - no visible tell.
Assists are triggered by user-mapped hidden keys, configured in Settings.
"""

import pygame
import random
import json
import os
import sys
import copy
import math
import atexit
import threading
import time
from collections import deque

import brain2049 as brain
import pilot2049 as pilotmod
import pilotlink
from puzzles2049 import PUZZLES
# The C engine (engine2049.dll + engine2049.py, 4x4 only): packed next to the
# game, the hidden assists search deep with it - 'exactly what you need' and
# the evil tiles of hard / evil. Without it they use the brain, as the
# browser always does. (Measured: ENGINE.md / brain2049.evil_cells.)
try:
    import engine2049 as _engine
except Exception:
    _engine = None


def engine_for(grid):
    """The engine, when it is there and takes this board - else None."""
    try:
        if _engine is not None and _engine.available() and _engine.supported(grid):
            return _engine
    except Exception:
        pass
    return None

# Startup trace for the clean-machine tests: off unless TWENTY49_TRACE names
# a file. Records how long each startup stage takes.
_TRACE = os.environ.get("TWENTY49_TRACE")
_T0 = time.perf_counter()
# The lines wait in memory and a thread of their own writes them: opening
# and closing the file on the window's thread is itself a stall on a weak
# computer. A write that took long is noted, so the trace shows the file's
# delays apart from the game's own.
_trace_lines = []
_trace_cv = threading.Condition()
_trace_thread = None


def _trace_flush():
    with _trace_cv:
        lines = _trace_lines[:]
        del _trace_lines[:]
    if not lines:
        return
    t0 = time.perf_counter()
    try:
        with open(_TRACE, "a", encoding="utf-8") as f:
            f.write("".join(lines))
    except Exception:
        return
    secs = time.perf_counter() - t0
    if secs > 0.04:
        with _trace_cv:
            _trace_lines.append("%7.3f trace write %.0f ms\n" % (time.perf_counter() - _T0, secs * 1000))


def _trace_run():
    while True:
        with _trace_cv:
            _trace_cv.wait(0.5)
        _trace_flush()


def _trace(label):
    global _trace_thread
    if _TRACE:
        with _trace_cv:
            _trace_lines.append("%7.3f %s\n" % (time.perf_counter() - _T0, label))
        if _trace_thread is None:
            _trace_thread = threading.Thread(target=_trace_run, name="2049-trace", daemon=True)
            _trace_thread.start()
            atexit.register(_trace_flush)
_trace("python + imports ready")
# and, with TWENTY49_TRACE_INPUT too, every key, every move and every slow
# frame (the clean-machine burst test reads this)
_TRACE_INPUT = bool(_TRACE) and bool(os.environ.get("TWENTY49_TRACE_INPUT"))

APP_NAME    = "2049"
APP_VERSION = "2.0.0"
_trace("version " + APP_VERSION)
GITHUB_REPO = "BeniaBot/2049"   # owner/repo for auto-update checks

# Optional RTL shaping for Hebrew. Falls back gracefully if unavailable.
try:
    from bidi.algorithm import get_display as _bidi_display
    _HAS_BIDI = True
except Exception:
    _HAS_BIDI = False
    def _bidi_display(s):
        return s

# ----------------------------------------------------------------------------
# Paths (works as script and as PyInstaller-frozen exe)
# ----------------------------------------------------------------------------
def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

def make_dpi_aware():
    """On Windows, opt out of DPI virtualization so the window isn't
    stretched/blurred by the OS on high-DPI displays."""
    if sys.platform == "win32":
        try:
            import ctypes
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor v2
            except Exception:
                ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

def user_data_dir():
    """Per-user writable folder for saving config/highscore, so it survives
    even if files next to the exe are deleted."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library",
                            "Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or \
               os.path.join(os.path.expanduser("~"), ".local", "share")
    d = os.path.join(base, "2049")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        d = app_dir()  # fallback: next to the exe
    return d

def resource_path(rel):
    base = getattr(sys, "_MEIPASS", app_dir())
    return os.path.join(base, rel)

CONFIG_PATH = os.path.join(user_data_dir(), "2049_config.json")

# Migrate an old config that lived next to the exe (from earlier versions).
# Newest naming first, so if both legacy files exist the most recent one wins.
_OLD_CONFIGS = [
    os.path.join(app_dir(), "2049_config.json"),
    os.path.join(app_dir(), "2048plus_config.json"),
]
try:
    for old in _OLD_CONFIGS:
        if os.path.exists(old) and not os.path.exists(CONFIG_PATH):
            import shutil
            shutil.copy2(old, CONFIG_PATH)
            break
except Exception:
    pass

# ----------------------------------------------------------------------------
# Classic 2048 palette
# ----------------------------------------------------------------------------
BG          = (250, 248, 239)   # cream background
BOARD_BG    = (187, 173, 160)   # board frame
EMPTY_CELL  = (205, 193, 180)   # empty cell
TEXT_DARK   = (119, 110, 101)
TEXT_LIGHT  = (249, 246, 242)
BTN_BG      = (143, 122, 102)
BTN_TEXT    = (249, 246, 242)
SCORE_BG    = (187, 173, 160)
ACCENT      = (237, 124, 66)    # warm orange highlight (matches 32-tile)
CARD_BG     = (238, 228, 214)   # soft card background for settings rows

TILE_COLORS = {
    2:(238,228,218), 4:(237,224,200), 8:(242,177,121), 16:(245,149,99),
    32:(246,124,95), 64:(246,94,59), 128:(237,207,114), 256:(237,204,97),
    512:(237,200,80), 1024:(237,197,63), 2048:(237,194,46),
    # past 2048 a new league: a jewel for each tile, each rarer than the last,
    # through the purples, and black at the top (index.html has the same colours)
    4096:(20,100,74), 8192:(26,88,160), 16384:(88,44,156),
    32768:(62,24,122), 65536:(40,12,82), 131072:(18,16,20),
}
TOP_TILE_COLOR = (18, 16, 20)            # black: the top of the game
def tile_color(v):
    return TILE_COLORS.get(v, TOP_TILE_COLOR if v > 2048 else (60, 58, 50))
# the halo around a tile: golden up to 2048, then its own colour, stronger as it climbs
TILE_GLOW = {128: 0.24, 256: 0.32, 512: 0.40, 1024: 0.48, 2048: 0.56,
             4096: 0.56, 8192: 0.60, 16384: 0.64, 32768: 0.68, 65536: 0.74, 131072: 0.80}
GLOW_COLORS = {4096: (80, 196, 150), 8192: (112, 176, 255), 16384: (184, 138, 255),
               32768: (166, 110, 255), 65536: (196, 120, 255), 131072: (226, 170, 255)}
def tile_glow(v):
    """(strength, colour) of a tile's halo, or None."""
    k = TILE_GLOW.get(v, 0.84 if v > 131072 else None)
    if k is None:
        return None
    return k, GLOW_COLORS.get(v, (236, 190, 255) if v > 2048 else (243, 215, 116))
def tile_text_color(v):
    return TEXT_DARK if v in (2, 4) else TEXT_LIGHT

# ----------------------------------------------------------------------------
# Localization
# ----------------------------------------------------------------------------
STRINGS = {
    "he": {
        "score":"\u05e0\u05d9\u05e7\u05d5\u05d3", "best":"\u05e9\u05d9\u05d0",
        "new_game":"\u05de\u05e9\u05d7\u05e7 \u05d7\u05d3\u05e9",
        "settings":"\u05d4\u05d2\u05d3\u05e8\u05d5\u05ea", "menu":"\u05ea\u05e4\u05e8\u05d9\u05d8",
        "play":"\u05e9\u05d7\u05e7", "quit":"\u05d9\u05e6\u05d9\u05d0\u05d4", "back":"\u05d7\u05d6\u05e8\u05d4",
        "you_win":"\u05d4\u05d2\u05e2\u05ea \u05dc-2048!",
        "keep_going":"\u05d4\u05de\u05e9\u05da  \u2022  \u05de\u05e9\u05d7\u05e7 \u05d7\u05d3\u05e9",
        "game_over":"\u05d4\u05de\u05e9\u05d7\u05e7 \u05e0\u05d2\u05de\u05e8",
        "press_new":"\u05dc\u05d7\u05e5 Enter \u05dc\u05de\u05e9\u05d7\u05e7 \u05d7\u05d3\u05e9",
        "over_best":"שיא חדש: {score}", "over_tile":"לראשונה: {tile}",
        "tips":"\u05d8\u05d9\u05e4: \u05d4\u05e9\u05ea\u05de\u05e9 \u05d1-\u2190 \u2191 \u2192 \u2193 \u05dc\u05de\u05e9\u05d7\u05e7!",
        "grid_size":"\u05d2\u05d5\u05d3\u05dc \u05dc\u05d5\u05d7", "language":"\u05e9\u05e4\u05d4",
        "difficulty":"\u05e8\u05de\u05ea \u05e7\u05d5\u05e9\u05d9",
        "diff_normal":"\u05e8\u05d2\u05d9\u05dc", "diff_hard":"\u05e7\u05e9\u05d4",
        "diff_evil":"\u05de\u05e8\u05d5\u05e9\u05e2", "diff_impossible":"בלתי אפשרי",
        "game_mode":"\u05de\u05e6\u05d1 \u05de\u05e9\u05d7\u05e7",
        "assist_keys":"\u05de\u05e7\u05e9\u05d9 \u05e2\u05d6\u05e8\u05d4 \u05e0\u05e1\u05ea\u05e8\u05d9\u05dd",
        "click_cycle":"\u05dc\u05d7\u05e5 \u05e2\u05dc \u05ea\u05d9\u05d1\u05ea \u05de\u05e7\u05e9 \u05db\u05d3\u05d9 \u05dc\u05d4\u05d7\u05dc\u05d9\u05e3",
        "press_key":"\u05dc\u05d7\u05e5 \u05de\u05e7\u05e9...",
        "click_to_set":"\u05dc\u05d7\u05e5 \u05e2\u05dc \u05ea\u05d9\u05d1\u05d4 \u05d5\u05d0\u05d6 \u05e2\u05dc \u05de\u05e7\u05e9 \u05d1\u05de\u05e7\u05dc\u05d3\u05ea. Backspace \u05dc\u05e0\u05d9\u05e7\u05d5\u05d9.",
        "hold":"\u05d4\u05d7\u05d6\u05e7", "tap":"\u05dc\u05d7\u05d9\u05e6\u05d4", "none":"\u05dc\u05dc\u05d0",
        "live_title":"\u05e9\u05d9\u05d0 \u05d1\u05dc\u05d9\u05d9\u05d1",
        "live_detail":"\u05dc\u05d7\u05d9\u05e6\u05d4 \u2013 \u05dc\u05d5\u05d7 \u05de\u05d5\u05db\u05df, \u05de\u05de\u05e9 \u05dc\u05e4\u05e0\u05d9 \u05d4\u05d0\u05e8\u05d9\u05d7 \u05e9\u05d1\u05d7\u05e8\u05ea\u05dd \u05d1\u05d7\u05e6\u05d9\u05dd",
        "hebrew":"\u05e2\u05d1\u05e8\u05d9\u05ea", "english":"English",
        "mode_infinite":"\u05de\u05e6\u05d1 \u05d0\u05d9\u05e0\u05e1\u05d5\u05e4\u05d9",
        "mode_target":"\u05de\u05e6\u05d1 \u05e2\u05e6\u05d9\u05e8\u05d4 \u05d1-2048",
        "sound_on":"\u05e7\u05d5\u05dc \u05d3\u05dc\u05d5\u05e7", "sound_off":"\u05e7\u05d5\u05dc \u05db\u05d1\u05d5\u05d9",
        "sound":"\u05e6\u05dc\u05d9\u05dc\u05d9\u05dd", "on":"\u05d3\u05dc\u05d5\u05e7", "off":"\u05db\u05d1\u05d5\u05d9",
        "win_mode":"\u05de\u05e6\u05d1 \u05e0\u05d9\u05e6\u05d7\u05d5\u05df",
        "show_tips":"\u05d4\u05e6\u05d2 \u05e2\u05e6\u05d5\u05ea",
        "resume_game":"המשך תמיד משחק שמור", "sec_game":"משחק", "sec_display":"כללי",
        "language_both":"שפה · Language",
        "reset_settings":"איפוס הגדרות",
        "reset_score":"איפוס שיא",
        "reset_settings_q":"\u05dc\u05d0\u05e4\u05e1 \u05d0\u05ea \u05db\u05dc \u05d4\u05d4\u05d2\u05d3\u05e8\u05d5\u05ea \u05dc\u05d1\u05e8\u05d9\u05e8\u05ea \u05d4\u05de\u05d7\u05d3\u05dc?",
        "reset_score_q":"לאפס את השיא של לוח {n}?",
        "puzzles":"חידות",
        "pilot":"טייס",
        "pilot_task":"העבר אריח",
        "pilot_one":"מהלך אחד",
        "pilot_settings":"הגדרות הטייס", "pilot_row":"טייס", "pilot_in_best_short":"נספר בשיא",
        "pilot_warn_q":"להדליק את הטייס?",
        "pilot_warn_body":"שחקנים רבים שהיו מכורים למשחק איבדו בו כל טעם אחרי שראו את הטייס בפעולה. את מה שרואים כאן, קשה לשכוח.",
        "pilot_warn_yes":"כן, להדליק", "pilot_warn_no":"לא עכשיו",
        "pilot_invite_q":"הכרת את הטייס?",
        "pilot_invite_body":"במשחק יש טייס שיודע לשחק בעצמו, ומגיע לאריחים שרוב השחקנים לא רואים אף פעם. אפשר לצפות בו, לתת לו להחליף אותך לכמה דקות, או לבקש ממנו רק את המהלך הבא. כדי לשחק איתו, מדליקים את המתג \"טייס\" בהגדרות.",
        "pilot_invite_yes":"להגדרות", "pilot_invite_no":"לא עכשיו",
        "pp_sub":"משחק בשבילך, או רק עוזר כשצריך", "pp_start":"התחל לשחק",
        "pp_on":"טייס במשחק", "pp_on_d":"כפתור מטוס במסך, וחלון טייס משלו",
        "pp_on_note":"לחיצה על המטוס פותחת את חלון הטייס ליד המשחק",
        "pp_off_note":"כבוי: אין כפתור טייס, והמשחק כולו שלך",
        "pp_new":"משחק חדש עם הטייס",
        "pp_small":"בלוח {n} הטייס חלש יותר, ובוחר לבד איך לחשוב ואיפה לבנות. העברת אריח - רק בלוח 4×4.",
        "pp_hint_fast":"מחשבה קצרה וזריזה", "pp_hint_balanced":"חכמה ועדיין זריזה",
        "pp_hint_thorough":"הכי חזקה, וחושבת הכי הרבה", "pp_hint_auto":"הכי חזקה: חושבת לעומק, ועוד יותר כשההחלטה קשה",
        "pp_hint_gentle":"חושבת פחות - למחשב חלש",
        "pilot_tip":"טייס - משחק בשבילך או עוזר", "pilot_tip_stop":"עצור את הטייס",
        "pilot_pace_tip":"קצב: {p} · לחיצה מחליפה",
        "pp_corner":"פינה לאריח הגדול", "pp_c_any":"כל פינה",
        "pp_c_top_left":"שמאל למעלה", "pp_c_top_right":"ימין למעלה",
        "pp_c_bottom_left":"שמאל למטה", "pp_c_bottom_right":"ימין למטה",
        "pp_ch_none":"בלי פינה מועדפת", "pp_ch_auto":"כיוון השרשרת: אוטומטי",
        "pp_ch_above":"השני בגודלו: מעליו", "pp_ch_below":"השני בגודלו: מתחתיו",
        "pp_ch_left":"השני בגודלו: משמאלו", "pp_ch_right":"השני בגודלו: מימינו",
        "pp_help1":"מרכז הלוח = כל פינה", "pp_help2":"נקודה = מקום השני בגודלו",
        "pilot_playing":"הטייס משחק · מהלך {n}", "pilot_moving":"הטייס מעביר את ה-{v} · מהלך {n}",
        "pilot_stop":"עצור",
        "task_title":"העברת אריח", "task_hint":"גרור אריח למשבצת שאליה הוא צריך להגיע",
        "task_pick_to":"עכשיו בחר לאן", "task_ready":"ה-{v} יעבור לשם",
        "task_go":"יאללה", "task_cancel":"ביטול", "task_make_corner":"זו הפינה המועדפת שלי מעכשיו",
        "task_done":"בוצע! ה-{v} במקום", "task_unsafe":"עצרתי - הדרך לשם מסכנת עכשיו את המשחק. ההגה אצלך",
        "task_stuck":"לא הצלחתי להתקדם לשם - ההגה אצלך", "task_lost":"האריח השתנה בדרך - אפשר לנסות שוב",
        "task_error":"משהו השתבש - ההגה אצלך", "pilot_stopped":"הטייס עצר אחרי {n} מהלכים",
        "ps_mode":"חשיבה",
        "ps_fast":"קלה", "ps_balanced":"מאוזנת", "ps_thorough":"עמוקה", "ps_auto":"אוטומטית", "ps_gentle":"עדינה",
        "ps_pace":"קצב",
        "ps_calm":"רגוע", "ps_normal":"רגיל", "ps_quick":"מהיר",
        "ps_in_best_d":"לספור בשיא גם משחקים של הטייס",
        "puzzle_n":"חידה {i} מתוך {n}",
        "puzzle_goal":"הגיעו ל-{t} ב-{k} מהלכים",
        "moves_left":"נשארו {k} מהלכים",
        "move_left":"נשאר מהלך אחד",
        "puzzle_rule":"בחידה לא נופלים אריחים חדשים", "puzzle_rule_tiles":"נופלים אריחים - בכל ניסיון באותם מקומות",
        "puzzle_solved":"פתרתם!",
        "puzzle_failed":"לא הפעם",
        "next":"הבאה",
        "prev":"הקודמת",
        "retry":"שוב",
        "hint":"רמז",
        "hint_move":"המהלך הבא: {d}",
        "hint_restart":"התחילו מחדש - הדרך הזאת לא תצליח",
        "level_easy":"קל",
        "level_mid":"בינוני",
        "level_hard":"קשה",
        "puzzle_rule_sure":"אריחים אקראיים - ויש דרך שמצליחה מול כל אריח",
        "pz_tip":"טיפ",
        "pzt_g1":"מתחילים מהסוף: איפה ייווצר אריח המטרה, ומאילו שני אריחים",
        "pzt_g2":"האיחוד הכי גדול שאפשר עכשיו הוא לא תמיד הנכון",
        "pzt_g3":"לפעמים צריך קודם להזיז אריח למקום, ורק אחר כך לאחד",
        "pzt_g4":"שני אריחים שווים יתאחדו רק אם יגיעו צמודים באותה שורה או עמודה",
        "pzt_g5":"מהלך שלא מקרב למטרה - מבזבז מהלך",
        "pzt_g6":"שימו לב מאיזה צד מתחיל האיחוד: האריחים נצמדים לכיוון התנועה",
        "pzt_t1":"האריח החדש נופל אחרי כל מהלך - הסתכלו לאן הוא נפל",
        "pzt_t2":"אריח חדש יכול לחסום שורה. כדאי לתכנן לאן הוא ייפול",
        "pzt_s1":"מהלך שמשאיר משבצת ריקה אחת קובע לאן ייפול האריח הבא",
        "pzt_s2":"הדרך הבטוחה לא נותנת לאריח החדש מקום שבו יפריע",
        "solved_mark":"פתורה",
        "all_solved":"פתרתם את כל החידות!",
        "yes":"\u05db\u05df",
        "no":"\u05dc\u05d0",
        "done_reset":"\u05d0\u05d5\u05e4\u05e1 \u05d1\u05d4\u05e6\u05dc\u05d7\u05d4",
        # --- coach tips: {dir} {bad} {value} {place} are filled in ---
        "tip_open":"\u05d1\u05d7\u05e8 \u05e4\u05d9\u05e0\u05d4 \u05dc\u05d0\u05e8\u05d9\u05d7 \u05d4\u05d2\u05d1\u05d5\u05d4 \u05d5\u05e9\u05de\u05d5\u05e8 \u05d0\u05d5\u05ea\u05d5 \u05e9\u05dd",
        "tip_danger":"\u05de\u05e6\u05d1 \u05e7\u05e9\u05d4 \u2013 \u05d4\u05de\u05d4\u05dc\u05da \u05d4\u05d1\u05d8\u05d5\u05d7 \u05d1\u05d9\u05d5\u05ea\u05e8: {dir}",
        "tip_trap":"\u05d6\u05d4\u05d9\u05e8\u05d5\u05ea: {bad} \u05e2\u05dc\u05d5\u05dc \u05dc\u05d2\u05de\u05d5\u05e8 \u05d0\u05ea \u05d4\u05de\u05e9\u05d7\u05e7 \u00b7 \u05d1\u05d8\u05d5\u05d7: {dir}",
        "tip_stuck_block":"ה-{value} {place} חוסם את שני ה-{big} מלהתמזג",
        "tip_stuck_chain":"ה-{value} {place} שובר את השרשרת של ה-{big} – נסה לבנות לידו {value}",
        "tip_stuck_corner":"ה-{value} תפס את הפינה של ה-{big}",
        "tip_corner_lost":"ה-{value} יצא מהפינה – כדאי לשמור אותו שם",
        "tip_corner_goal":"אפשר להחזיר עכשיו את ה-{value} לפינה",
        "tip_hint_dirs":"בחר כיוון אחד והימנע ממנו – כך הגדול נשאר בפינה",
        "tip_open_order":"שמור את הגדולים צמודים ובסדר יורד – כך קל לאחד אותם", "tip_open_dirs":"בחר כיוון אחד והימנע ממנו – כך הגדול נשאר בפינה",
        "tip_open_row":"שמור את השורה של הפינה מלאה – כך הגדול לא זז ממנה",
        "tip_g_look":"לפני כל מהלך, חשוב איפה ייפול האריח החדש",
        "tip_g_fill":"הלוח מתמלא – האט וחשוב על כל מהלך",
        "tip_g_chain":"בנה שרשרת יורדת מהפינה – כך אריחים מתאחדים ברצף",
        "tip_g_snake":"את השורה השנייה בנה בכיוון ההפוך – כמו נחש",
        "tip_g_fourth":"בכיוון שבחרת להימנע ממנו – השתמש רק כשאין ברירה",
        "tip_g_merge":"העדף מהלך שמאחד – מהלך ריק רק ממלא את הלוח",
        "tip_g_back":"הגדול יצא מהפינה? החזר אותו לפני שאריח אחר יתפוס אותה",
        "tip_g_near":"אחד ליד הפינה, לא באמצע הלוח – כך השרשרת גדלה",
        "tip_g_space":"השאר משבצות פנויות – לוח פתוח נותן יותר אפשרויות",
        "tip_open_small":"אחד קטנים מוקדם – לוח מלא בקטנים נתקע מהר",
        "tip_hint_order":"שמור את הגדולים צמודים ובסדר יורד – כך קל לאחד אותם",
        "tip_corner_made":"ה-{value} נוצר מחוץ לפינה – כדאי לאחד לכיוון הפינה",
        "tip_corner_back":"ה-{value} יצא מהפינה – אפשר עוד להחזיר אותו",
        "tip_corner_forced":"לא הייתה ברירה – עכשיו החזר את ה-{value} לפינה",
        "tip_two_join":"שני ה-{value} יכולים להתאחד עכשיו – זה הרגע",
        "tip_two_apart":"שני ה-{value} רחוקים זה מזה – בנה להם דרך להיפגש",
        # a second look at the move just played: {dir} is the better move.
        # A list = several wordings, said in turn (tip_phrase)
        "tip_review_merge":["במהלך הקודם, {dir} היה מאחד את שני ה-{value}",
                            "שני ה-{value} חיכו לאיחוד – {dir} היה עושה את זה",
                            "לפני כל מהלך חפש איחוד גדול: {dir} היה מחבר את ה-{value}"],
        "tip_review_row":["במהלך הקודם, {dir} היה שומר על השורה של ה-{big} מלאה",
                          "השורה של ה-{big} נפתחה – {dir} היה משאיר אותה סגורה",
                          "{dir} היה משאיר את ה-{big} מוגן בשורה שלו"],
        "tip_review_space":["במהלך הקודם, {dir} היה משאיר יותר משבצות פנויות",
                            "עם {dir} הלוח היה נשאר פתוח יותר",
                            "משבצת פנויה שווה זהב – {dir} היה חוסך כמה"],
        "tip_review_move":["במהלך הקודם, {dir} היה עדיף",
                           "שווה לעצור רגע: {dir} היה המהלך החזק",
                           "{dir} היה משאיר את הלוח במצב טוב יותר"],
        "tip_good_precise":["בדיוק המהלך הנכון",
                            "זה היה המהלך היחיד שעבד – ומצאת אותו",
                            "מהלך של מקצוען"],
        "tip_good_streak":["{moves} מהלכים וה-{value} עדיין בפינה – משמעת!",
                           "{moves} מהלכים בפינה – ה-{value} כבר מקבל שם דואר",
                           "ה-{value} שומר על הפינה כבר {moves} מהלכים. יציב!"],
        "tip_good_best":["שיא ניקוד חדש! מכאן כל נקודה היא בונוס",
                         "עברת את השיא שלך – הוא כבר מאחוריך",
                         "שיא חדש! עכשיו רק להמשיך באותו קצב"],
        "tip_good_escape":["יפה! יצאת מהמצב הקשה",
                           "חילוץ מוצלח – הלוח נושם שוב",
                           "היה צפוף, ויצאת. כל הכבוד"],
        "tip_good_freed":["יפה מאוד! שחררת את האריח התקוע",
                          "הפקק השתחרר – מהלך חכם",
                          "האריח התקוע כבר לא תקוע. יפה!"],
        "tip_good_corner":["יופי, ה-{value} בפינה",
                           "ה-{value} חזר הביתה",
                           "ה-{value} במקום – בדיוק ככה"],
        # a new biggest tile: a plain word when the player's own best is not
        # known (a game that does not count)...
        "tip_good_record":["מצוין! הגעת ל-{value}",
                           "{value} על הלוח – יפה!",
                           "הנה {value}. ממשיכים"],
        # ...a first ever, a line for each tile...
        "record_first":{
            "256":"256 ראשון! מכאן זה כבר משחק רציני",
            "512":"512 ראשון! האריחים מתחילים לכבד אותך",
            "1024":"1024 ראשון! עוד אחד כזה, ויש 2048",
            "2048":"2048 ראשון! עכשיו חסר רק 1 בשביל שם המשחק",
            "4096":"4096 ראשון! ברוך הבא למועדון של מעטים",
            "8192":"8192 ראשון! זה כבר לא מזל – זו שיטה",
            "16384":"16384 ראשון! הלוח מתחיל להיראות קטן עליך",
            "32768":"32768 ראשון! את המסך הזה כדאי לצלם",
            "65536":"65536! נגמרו לנו המחמאות – בחר לך אחת",
        },
        "record_first_any":"{value} ראשון! למשחק כבר אין מילים",
        # ...the old best again ({prev} = the best before)...
        "record_tie":["{value} – בדיוק השיא שלך. עוד צעד לשטח חדש",
                      "השתווית לשיא שלך: {value}. מכאן רק למעלה",
                      "{value}, כמו בשיא. והפעם ממשיכים הלאה?"],
        # ...or one more of many, below the best
        "record_again":{
            "256":["256 – החימום מאחוריך", "256 על הלוח. ה-{prev} שלך מחכה",
                   "שוב 256 – בסיס יציב"],
            "512":["512 – הכיוון נכון", "512! הפינה עובדת בשבילך",
                   "עוד 512 בכיס, בדרך ל-{prev}"],
            "1024":["1024! עכשיו לבנות לו אח", "1024 – כאן כדאי להאט",
                    "1024 על הלוח. מכאן זה מתחיל להיות מעניין"],
            "2048":["2048 שוב! אצלך זה כבר הרגל", "2048 – בשבילך זו רק תחנה בדרך",
                    "עוד 2048 – בדרך ל-{prev} שלך"],
            "4096":["4096 שוב! מעטים מגיעים, אתה חוזר", "4096 – אתה מסתובב כאן כמו בבית",
                    "4096. הקצב שלך מדבר בעד עצמו"],
            "8192":["8192 שוב – יציבות של מקצוען", "8192! השיטה עובדת, אל תיגע בה",
                    "8192 – הלוח כבר מכיר אותך"],
            "16384":["16384 שוב! צריך להמציא לך רמה חדשה", "16384 – שקט, מומחה בעבודה",
                     "16384. מישהו פה רציני מאוד"],
            "32768":["32768 שוב?! אתה כבר לא משחק – אתה מלמד",
                     "32768 – גם את זה כדאי לצלם"],
        },
        "record_again_any":["{value}! המשחק כבר לא יודע מה להגיד", "{value} – בלי מילים"],
        "places":{
            "corner_tl":"\u05d1\u05e4\u05d9\u05e0\u05d4 \u05d4\u05e9\u05de\u05d0\u05dc\u05d9\u05ea \u05d4\u05e2\u05dc\u05d9\u05d5\u05e0\u05d4", "corner_tr":"\u05d1\u05e4\u05d9\u05e0\u05d4 \u05d4\u05d9\u05de\u05e0\u05d9\u05ea \u05d4\u05e2\u05dc\u05d9\u05d5\u05e0\u05d4",
            "corner_bl":"\u05d1\u05e4\u05d9\u05e0\u05d4 \u05d4\u05e9\u05de\u05d0\u05dc\u05d9\u05ea \u05d4\u05ea\u05d7\u05ea\u05d5\u05e0\u05d4", "corner_br":"\u05d1\u05e4\u05d9\u05e0\u05d4 \u05d4\u05d9\u05de\u05e0\u05d9\u05ea \u05d4\u05ea\u05d7\u05ea\u05d5\u05e0\u05d4",
            "edge_top":"\u05d1\u05e9\u05d5\u05e8\u05d4 \u05d4\u05e2\u05dc\u05d9\u05d5\u05e0\u05d4", "edge_bottom":"\u05d1\u05e9\u05d5\u05e8\u05d4 \u05d4\u05ea\u05d7\u05ea\u05d5\u05e0\u05d4",
            "edge_left":"\u05d1\u05e2\u05de\u05d5\u05d3\u05d4 \u05d4\u05e9\u05de\u05d0\u05dc\u05d9\u05ea", "edge_right":"\u05d1\u05e2\u05de\u05d5\u05d3\u05d4 \u05d4\u05d9\u05de\u05e0\u05d9\u05ea",
            "middle":"\u05d1\u05d0\u05de\u05e6\u05e2 \u05d4\u05dc\u05d5\u05d7",
        },
        "keep_playing":"\u05d4\u05de\u05e9\u05da \u05dc\u05e9\u05d7\u05e7",
        "hint_keys":"משחקים בחצים, ב-WASD או בגרירה",
        "offline":"\u05d0\u05d9\u05df \u05d7\u05d9\u05d1\u05d5\u05e8 \u2013 \u05dc\u05d0 \u05e0\u05d9\u05ea\u05df \u05dc\u05d1\u05d3\u05d5\u05e7 \u05e2\u05d3\u05db\u05d5\u05e0\u05d9\u05dd",
        "update_now":"עדכן עכשיו", "updating":"מעדכן...",
        "downloading":"מוריד את העדכון...",
        "update_failed":"העדכון לא הושלם – אפשר להוריד ידנית",
        "updated_to":"עודכן לגרסה {v}",
        "infinite":"\u05d0\u05d9\u05e0\u05e1\u05d5\u05e4\u05d9", "target":"\u05e2\u05e6\u05d9\u05e8\u05d4 \u05d1-2048",
        "preferences":"\u05d4\u05e2\u05d3\u05e4\u05d5\u05ea",
        "prefs_hint":"\u05d4\u05d2\u05d3\u05e8\u05d5\u05ea \u05de\u05ea\u05e7\u05d3\u05de\u05d5\u05ea",
        "prefs_title":"\u05de\u05e7\u05dc\u05d8 \u05d4\u05e8\u05de\u05d0\u05d9\u05dd \u05d5\u05d4\u05e0\u05d5\u05db\u05dc\u05d9\u05dd",
        "prefs_sub":"\u05db\u05d0\u05df \u05de\u05ea\u05d0\u05e1\u05e4\u05d9\u05dd \u05db\u05dc \u05d0\u05dc\u05d5 \u05e9\u05dc\u05d0 \u05de\u05e1\u05e4\u05d9\u05e7 \u05d8\u05d5\u05d1\u05d9\u05dd \u05d1\u05d6\u05db\u05d5\u05ea \u05e2\u05e6\u05de\u05dd",
        "persist_cheats":"\u05e9\u05de\u05d5\u05e8 \u05e8\u05de\u05d0\u05d5\u05d9\u05d5\u05ea \u05d1\u05d9\u05df \u05d4\u05e4\u05e2\u05dc\u05d5\u05ea",
        "count_best":"\u05d7\u05e9\u05d1 \u05e8\u05de\u05d0\u05d5\u05d9\u05d5\u05ea \u05d1\u05e9\u05d9\u05d0",
        "credit":"\u05e0\u05d5\u05e6\u05e8 \u05e2\u05dc \u05d9\u05d3\u05d9 Claude \u2022 BeniaBot",
        "about":"\u05d0\u05d5\u05d3\u05d5\u05ea",
        "opened_by":"\u05e4\u05d5\u05ea\u05d7 \u05e2\u05dc \u05d9\u05d3\u05d9",
        "up_to_date":"\u05d4\u05d0\u05e4\u05dc\u05d9\u05e7\u05e6\u05d9\u05d4 \u05de\u05e2\u05d5\u05d3\u05db\u05e0\u05ea \u05dc\u05d2\u05e8\u05e1\u05d4 \u05d4\u05d0\u05d7\u05e8\u05d5\u05e0\u05d4",
        "update_ready":"\u05d2\u05e8\u05e1\u05d4 \u05d7\u05d3\u05e9\u05d4 \u05d6\u05de\u05d9\u05e0\u05d4 \u05dc\u05d4\u05d5\u05e8\u05d3\u05d4",
        "check_again":"\u05d1\u05d3\u05d5\u05e7 \u05e9\u05d5\u05d1",
        "checking":"\u05d1\u05d5\u05d3\u05e7...",
        "visit_github":"עמוד הפרויקט ב-GitHub", "article":"הכול על 2048 - מאמר",
        "article_failed":"לא הצלחתי לפתוח את המאמר",
        "download_update":"\u05d4\u05d5\u05e8\u05d3 \u05d2\u05e8\u05e1\u05d4 \u05d7\u05d3\u05e9\u05d4",
        "version_lbl":"\u05d2\u05e8\u05e1\u05d4",
        "update_avail":"\u05e2\u05d3\u05db\u05d5\u05df \u05d6\u05de\u05d9\u05df!",
        "confess_title":"\u05e8\u05d2\u05e2 \u05d0\u05d7\u05d3...",
        "confess_body":"\u05db\u05d3\u05d9 \u05dc\u05e9\u05de\u05d5\u05e8 \u05d4\u05d2\u05d3\u05e8\u05d5\u05ea \u05e8\u05de\u05d0\u05d5\u05ea, \u05e2\u05dc\u05d9\u05da \u05dc\u05d4\u05d5\u05d3\u05d5\u05ea:",
        "confess_line":"\"\u05d0\u05e0\u05d9 \u05de\u05e8\u05de\u05d4 \u05db\u05d9 \u05d0\u05e0\u05d9 \u05dc\u05d0 \u05de\u05e1\u05e4\u05d9\u05e7 \u05d8\u05d5\u05d1\"",
        "confess_yes":"\u05d0\u05e0\u05d9 \u05de\u05d5\u05d3\u05d4",
        "confess_no":"\u05dc\u05e2\u05d5\u05dc\u05dd \u05dc\u05d0!",
        "confess_rejected":"\u05d0\u05d6 \u05e9\u05d5\u05d1 \u05dc\u05d0\u05d9\u05de\u05d5\u05e0\u05d9\u05dd. \u05d4\u05d4\u05d2\u05d3\u05e8\u05d5\u05ea \u05dc\u05d0 \u05e0\u05e9\u05de\u05e8\u05d5.",
        "praise_title":"\u05db\u05dc \u05d4\u05db\u05d1\u05d5\u05d3!",
        "praise_body":"\u05d1\u05d7\u05e8\u05ea \u05dc\u05d1\u05d8\u05dc \u05d0\u05ea \u05d4\u05e8\u05de\u05d0\u05d5\u05ea \u05d5\u05dc\u05d4\u05ea\u05de\u05d5\u05d3\u05d3 \u05db\u05de\u05d5 \u05d2\u05d1\u05e8!",
        "praise_body2":"\u05d6\u05d4 \u05de\u05e8\u05e9\u05d9\u05dd. \u05d4\u05e9\u05d9\u05e0\u05d5\u05d9 \u05e0\u05e9\u05de\u05e8 \u05d0\u05d5\u05d8\u05d5\u05de\u05d8\u05d9\u05ea.",
        "praise_ok":"\u05ea\u05d5\u05d3\u05d4!",
        "praise_toast":"\u05d9\u05d0\u05d0\u05dc\u05d4, \u05dc\u05e9\u05d7\u05e7 '\u05e2\u05dc \u05d0\u05de\u05ea'\n\u05e8\u05e7 \u05d0\u05dc \u05ea\u05ea\u05d9\u05d9\u05d0\u05e9 \u05de\u05d4\u05e8 \u05de\u05d3\u05d9!",
        "mode_names":["\u05de\u05e6\u05d1 1 - \u05e8\u05d2\u05d9\u05dc",
                      "\u05de\u05e6\u05d1 2 - \u05e9\u05dc\u05d9\u05d8\u05d4 \u05d1-2/4",
                      "\u05de\u05e6\u05d1 3 - \u05de\u05e0\u05e7\u05d4",
                      "\u05de\u05e6\u05d1 4 - \u05e2\u05e8\u05db\u05ea \u05de\u05dc\u05d0\u05d4"],
        "actions":{
            "force_2":"\u05d4\u05d0\u05e8\u05d9\u05d7 \u05d4\u05d1\u05d0 \u05d9\u05d4\u05d9\u05d4 2",
            "force_4":"\u05d4\u05d0\u05e8\u05d9\u05d7 \u05d4\u05d1\u05d0 \u05d9\u05d4\u05d9\u05d4 4",
            "spawn_corner":"אריח חדש רחוק מהגדול",
            "clean_stuck":"\u05e0\u05e7\u05d4 \u05d0\u05e8\u05d9\u05d7 \u05ea\u05e7\u05d5\u05e2",
            "undo":"\u05d1\u05d8\u05dc \u05de\u05d4\u05dc\u05da",
            "smart_spawn":"\u05d4\u05d0\u05e8\u05d9\u05d7 \u05d4\u05d1\u05d0 \u2013 \u05d1\u05d3\u05d9\u05d5\u05e7 \u05de\u05d4 \u05e9\u05e6\u05e8\u05d9\u05da",
        },
        "action_detail":{
            "force_2":"\u05d4\u05d7\u05d6\u05e7 \u05d1\u05de\u05d4\u05dc\u05da \u2013 \u05d4\u05d0\u05e8\u05d9\u05d7 \u05e9\u05d9\u05d5\u05e4\u05d9\u05e2 \u05d9\u05d4\u05d9\u05d4 2 \u05d5\u05dc\u05d0 4 (\u05e9\u05d5\u05de\u05e8 \u05e2\u05dc \u05dc\u05d5\u05d7 \u05e0\u05e7\u05d9)",
            "force_4":"\u05d4\u05d7\u05d6\u05e7 \u05d1\u05de\u05d4\u05dc\u05da \u2013 \u05d4\u05d0\u05e8\u05d9\u05d7 \u05e9\u05d9\u05d5\u05e4\u05d9\u05e2 \u05d9\u05d4\u05d9\u05d4 4 (\u05e6\u05d5\u05d1\u05e8 \u05e0\u05e7\u05d5\u05d3\u05d5\u05ea \u05de\u05d4\u05e8)",
            "spawn_corner":"החזק במהלך – האריח החדש יופיע רחוק מהאריח הגדול, לא על השרשרת",
            "clean_stuck":"\u05dc\u05d7\u05d9\u05e6\u05d4 \u2013 \u05d1\u05de\u05d4\u05dc\u05da \u05d4\u05d1\u05d0 \u05e0\u05e2\u05dc\u05dd \u05d4\u05d0\u05e8\u05d9\u05d7 \u05e9\u05d4\u05db\u05d9 \u05de\u05e4\u05e8\u05d9\u05e2 (\u05e0\u05e8\u05d0\u05d4 \u05db\u05de\u05d5 \u05de\u05d9\u05d6\u05d5\u05d2)",
            "undo":"\u05dc\u05d7\u05d9\u05e6\u05d4 \u2013 \u05de\u05d7\u05d6\u05d9\u05e8 \u05d0\u05ea \u05d4\u05dc\u05d5\u05d7 \u05dc\u05e4\u05e0\u05d9 \u05d4\u05de\u05d4\u05dc\u05da \u05d4\u05d0\u05d7\u05e8\u05d5\u05df",
            "smart_spawn":"\u05d4\u05d7\u05d6\u05e7 \u05d1\u05de\u05d4\u05dc\u05da \u2013 \u05d4\u05de\u05e9\u05d7\u05e7 \u05d1\u05d5\u05d7\u05e8 \u05d0\u05d9\u05d6\u05d4 \u05d0\u05e8\u05d9\u05d7 \u05d5\u05d0\u05d9\u05e4\u05d4, \u05dc\u05d8\u05d5\u05d1\u05ea\u05da",
        },
    },
    "en": {
        "score":"SCORE", "best":"BEST", "new_game":"New Game",
        "settings":"Settings", "menu":"Menu", "play":"Play", "quit":"Quit",
        "back":"Back",
        "you_win":"You reached 2048!", "keep_going":"Keep going  \u2022  New game",
        "game_over":"Game over", "press_new":"Press Enter for new game",
        "over_best":"New best: {score}", "over_tile":"Your first {tile}!",
        "tips":"Tips: use \u2190 \u2191 \u2192 \u2193 to play!",
        "grid_size":"Grid size", "language":"Language", "game_mode":"Game mode",
        "difficulty":"Difficulty",
        "diff_normal":"Normal", "diff_hard":"Hard", "diff_evil":"Evil", "diff_impossible":"Impossible",
        "assist_keys":"Hidden assist keys", "click_cycle":"Click a key box to cycle keys.",
        "press_key":"Press a key...",
        "click_to_set":"Click a box, then press any key. Backspace to clear.",
        "hold":"hold", "tap":"tap", "none":"None",
        "live_title":"Live record",
        "live_detail":"Tap - a ready board, just before the tile you pick",
        "hebrew":"\u05e2\u05d1\u05e8\u05d9\u05ea", "english":"English",
        "mode_infinite":"Infinite mode", "mode_target":"Stop-at-2048 mode",
        "sound_on":"Sound on", "sound_off":"Sound off",
        "sound":"Sound", "on":"On", "off":"Off",
        "win_mode":"Win mode", "infinite":"Infinite", "target":"Stop at 2048",
        "show_tips":"Show tips",
        "resume_game":"Always continue the saved game", "sec_game":"Game", "sec_display":"General",
        "language_both":"Language · שפה",
        "reset_settings":"Reset settings",
        "reset_score":"Reset best",
        "reset_settings_q":"Reset all settings to default?",
        "reset_score_q":"Reset your {n} best?",
        "puzzles":"Puzzles",
        "pilot":"Pilot",
        "pilot_task":"Move a tile",
        "pilot_one":"One move",
        "pilot_settings":"Pilot settings", "pilot_row":"Pilot", "pilot_in_best_short":"In your best",
        "pilot_warn_q":"Turn on the pilot?",
        "pilot_warn_body":"Many players who were hooked on the game lost all taste for it after watching the pilot in action. What you see here is hard to unsee.",
        "pilot_warn_yes":"Yes, turn it on", "pilot_warn_no":"Not now",
        "pilot_invite_q":"Have you met the pilot?",
        "pilot_invite_body":"The game has a pilot that plays by itself and reaches tiles most players never see. Watch it, let it take over for a few minutes, or ask it for just the next move. To play with it, turn on the \"Pilot\" switch in the settings.",
        "pilot_invite_yes":"To settings", "pilot_invite_no":"Not now",
        "pp_sub":"Plays for you, or just helps", "pp_start":"Start playing",
        "pp_on":"The pilot", "pp_on_d":"A plane button, and a window of its own",
        "pp_on_note":"A click on the plane opens the pilot's window",
        "pp_off_note":"Off: no pilot button - the game is all yours",
        "pp_new":"New game with the pilot",
        "pp_small":"On a {n} board the pilot is weaker, and picks how to think and where to build by itself. Moving a tile: 4×4 only.",
        "pp_hint_fast":"A short, quick think", "pp_hint_balanced":"Smart and still quick",
        "pp_hint_thorough":"The strongest, and thinks the most", "pp_hint_auto":"The strongest: thinks deep, deeper when it's hard",
        "pp_hint_gentle":"Thinks less - for a weak computer",
        "pilot_tip":"Pilot - plays for you, or helps", "pilot_tip_stop":"Stop the pilot",
        "pilot_pace_tip":"Pace: {p} · click to change",
        "pp_corner":"Corner for the biggest tile", "pp_c_any":"Any corner",
        "pp_c_top_left":"Top left", "pp_c_top_right":"Top right",
        "pp_c_bottom_left":"Bottom left", "pp_c_bottom_right":"Bottom right",
        "pp_ch_none":"No preferred corner", "pp_ch_auto":"Chain: automatic",
        "pp_ch_above":"Second biggest: above it", "pp_ch_below":"Second biggest: below it",
        "pp_ch_left":"Second biggest: left of it", "pp_ch_right":"Second biggest: right of it",
        "pp_help1":"Board centre = any corner", "pp_help2":"Dot = the 2nd biggest's place",
        "pilot_playing":"Pilot playing · move {n}", "pilot_moving":"Pilot moving the {v} · move {n}",
        "pilot_stop":"Stop",
        "task_title":"Move a tile", "task_hint":"Drag a tile to the cell it should reach",
        "task_pick_to":"Now pick where to", "task_ready":"The {v} goes there",
        "task_go":"Go", "task_cancel":"Cancel", "task_make_corner":"Make this my preferred corner",
        "task_done":"Done! The {v} is in place", "task_unsafe":"Stopped - the way there would risk the game now. Your turn",
        "task_stuck":"Could not get there - your turn", "task_lost":"The tile changed on the way - try again",
        "task_error":"Something went wrong - your turn", "pilot_stopped":"The pilot stopped after {n} moves",
        "ps_mode":"Thinking",
        "ps_fast":"Light", "ps_balanced":"Balanced", "ps_thorough":"Deep", "ps_auto":"Auto", "ps_gentle":"Gentle",
        "ps_pace":"Pace",
        "ps_calm":"Calm", "ps_normal":"Normal", "ps_quick":"Fast",
        "ps_in_best_d":"Count the pilot's games in your best",
        "puzzle_n":"Puzzle {i} of {n}",
        "puzzle_goal":"Make {t} in {k} moves",
        "moves_left":"{k} moves left",
        "move_left":"1 move left",
        "puzzle_rule":"No new tiles appear in a puzzle", "puzzle_rule_tiles":"New tiles fall - in the same places every try",
        "puzzle_solved":"Solved!",
        "puzzle_failed":"Not this time",
        "next":"Next",
        "prev":"Previous",
        "retry":"Retry",
        "hint":"Hint",
        "hint_move":"Next move: {d}",
        "hint_restart":"Start over - this way will not work",
        "level_easy":"easy",
        "level_mid":"medium",
        "level_hard":"hard",
        "puzzle_rule_sure":"Random new tiles - one way wins against any tile",
        "pz_tip":"Tip",
        "pzt_g1":"Start from the end: where will the target tile form?",
        "pzt_g2":"The biggest merge you can make now is not always the right one",
        "pzt_g3":"Sometimes a tile must move into place first, and merge later",
        "pzt_g4":"Equal tiles merge only when they meet in one row or column",
        "pzt_g5":"A move that does not bring you closer is a wasted move",
        "pzt_g6":"Tiles pack toward the move - the far end merges first",
        "pzt_t1":"A new tile falls after every move - look where it landed",
        "pzt_t2":"A new tile can block a row. Plan where it will fall",
        "pzt_s1":"A move that leaves one empty cell decides where the next tile falls",
        "pzt_s2":"The sure way leaves the new tile nowhere to get in the way",
        "solved_mark":"solved",
        "all_solved":"You solved every puzzle!",
        "yes":"Yes",
        "no":"No",
        "done_reset":"Reset done",
        "tip_open":"Pick a corner for your biggest tile and keep it there",
        "tip_danger":"Tight spot - safest move: {dir}",
        "tip_trap":"Careful: {bad} may end the game · safe: {dir}",
        "tip_stuck_block":"The {value} {place} keeps your two {big}s from merging",
        "tip_stuck_chain":"The {value} {place} breaks your {big}'s chain - build another {value} next to it",
        "tip_stuck_corner":"The {value} took your {big}'s corner",
        "tip_corner_lost":"Your {value} left its corner - try to keep it there",
        "tip_corner_goal":"You can get your {value} back into a corner now",
        "tip_hint_dirs":"Pick one direction and avoid it - your biggest tile stays in its corner",
        "tip_open_order":"Keep big tiles side by side, in descending order - they merge easily", "tip_open_dirs":"Pick one direction and avoid it - your biggest tile stays in its corner",
        "tip_open_row":"Keep your corner's row full - then the biggest tile cannot slide out",
        "tip_g_look":"Before each move, think where the new tile will land",
        "tip_g_fill":"The board is filling up - slow down and weigh each move",
        "tip_g_chain":"Build a descending chain from the corner - tiles then merge in a row",
        "tip_g_snake":"Build the second row the other way round - like a snake",
        "tip_g_fourth":"The direction you chose to avoid - use it only when there is no choice",
        "tip_g_merge":"Prefer a move that merges - an empty move only fills the board",
        "tip_g_back":"Biggest tile out of its corner? Get it back before another tile takes it",
        "tip_g_near":"Merge near the corner, not in the middle - the chain grows that way",
        "tip_g_space":"Keep cells free - an open board leaves you more choices",
        "tip_open_small":"Merge small tiles early - a board full of small ones jams fast",
        "tip_hint_order":"Keep big tiles side by side, in descending order - they merge easily",
        "tip_corner_made":"Your {value} was made outside the corner - merge toward the corner",
        "tip_corner_back":"Your {value} left its corner - you can still bring it back",
        "tip_corner_forced":"No choice there - now bring your {value} back to a corner",
        "tip_two_join":"Your two {value}s can merge right now - this is the moment",
        "tip_two_apart":"Your two {value}s are far apart - build them a way to meet",
        "tip_review_merge":["Last move, {dir} would have merged your two {value}s",
                            "Your two {value}s were waiting - {dir} would have joined them",
                            "Look for a big merge first: {dir} would have joined the {value}s"],
        "tip_review_row":["Last move, {dir} would have kept your {big}'s row full",
                          "Your {big}'s row opened up - {dir} would have kept it shut",
                          "{dir} would have kept your {big} safe in its row"],
        "tip_review_space":["Last move, {dir} would have left more free cells",
                            "With {dir} the board would have stayed more open",
                            "A free cell is gold - {dir} would have saved a few"],
        "tip_review_move":["Last move, {dir} was better",
                           "Worth a pause: {dir} was the strong move",
                           "{dir} would have left the board in better shape"],
        "tip_good_precise":["Exactly the right move",
                            "That was the only move that worked - and you found it",
                            "A pro's move"],
        "tip_good_streak":["{moves} moves and your {value} still holds its corner - discipline!",
                           "{moves} moves in the corner - your {value} gets its mail there now",
                           "Your {value} has kept its corner for {moves} moves. Steady!"],
        "tip_good_best":["New best score! Every point from here is a bonus",
                         "You passed your best - it is behind you now",
                         "New best! Now just keep the pace"],
        "tip_good_escape":["Nice - you got out of that tight spot",
                           "Rescue complete - the board can breathe again",
                           "That was tight, and you got out. Well done"],
        "tip_good_freed":["Great - you freed the stuck tile",
                          "The jam is cleared - smart move",
                          "The stuck tile is not stuck anymore. Nice!"],
        "tip_good_corner":["Good - your {value} is in the corner",
                           "Your {value} is back home",
                           "Your {value} is in place - just like that"],
        "tip_good_record":["Excellent - you reached {value}!",
                           "{value} on the board - nice!",
                           "There's {value}. Keep going"],
        "record_first":{
            "256":"Your first 256! Now it's a real game",
            "512":"Your first 512! The tiles are starting to respect you",
            "1024":"Your first 1024! One more like it and there's 2048",
            "2048":"Your first 2048! Only 1 short of this game's name",
            "4096":"Your first 4096! Welcome to a very small club",
            "8192":"Your first 8192! That's not luck anymore - that's a method",
            "16384":"Your first 16384! The board is starting to look small on you",
            "32768":"Your first 32768! Take a screenshot of this one",
            "65536":"65536! We're out of compliments - pick one yourself",
        },
        "record_first_any":"Your first {value}! The game is lost for words",
        "record_tie":["{value} - exactly your best. One more step to new ground",
                      "You matched your best: {value}. Only up from here",
                      "{value}, just like your best. Going further this time?"],
        "record_again":{
            "256":["256 - warm-up done", "256 on the board. Your {prev} is waiting",
                   "256 again - a solid base"],
            "512":["512 - right on course", "512! The corner is working for you",
                   "Another 512, on the way to your {prev}"],
            "1024":["1024! Now build it a twin", "1024 - time to slow down",
                    "1024 on the board. Now it gets interesting"],
            "2048":["2048 again! For you it's a habit", "2048 - just a stop on your way",
                    "Another 2048 - on the way to your {prev}"],
            "4096":["4096 again! Few get here - you come back",
                    "4096 - you walk around here like it's home",
                    "4096. Your pace speaks for itself"],
            "8192":["8192 again - a pro's consistency", "8192! The method works - don't touch it",
                    "8192 - the board knows you by now"],
            "16384":["16384 again! We need a new level for you", "16384 - quiet, expert at work",
                     "16384. Someone here is very serious"],
            "32768":["32768 again?! You're not playing anymore - you're teaching",
                     "32768 - take a screenshot of this one too"],
        },
        "record_again_any":["{value}! The game doesn't know what to say", "{value} - no words"],
        "places":{
            "corner_tl":"in the top-left corner", "corner_tr":"in the top-right corner",
            "corner_bl":"in the bottom-left corner", "corner_br":"in the bottom-right corner",
            "edge_top":"in the top row", "edge_bottom":"in the bottom row",
            "edge_left":"in the left column", "edge_right":"in the right column",
            "middle":"in the middle",
        },
        "keep_playing":"Keep playing",
        "hint_keys":"Play with the arrows, WASD or a drag",
        "offline":"Offline - couldn't check for updates",
        "update_now":"Update now", "updating":"Updating...",
        "downloading":"Downloading the update...",
        "update_failed":"The update didn't finish - download it manually",
        "updated_to":"Updated to version {v}",
        "preferences":"Preferences", "prefs_hint":"Advanced settings", "prefs_title":"Refuge of Cheats & Crooks",
        "prefs_sub":"Where everyone who isn't good enough on their own gathers",
        "persist_cheats":"Keep cheats next time",
        "count_best":"Count cheats in best",
        "credit":"Made by Claude \u2022 BeniaBot",
        "about":"About",
        "opened_by":"Developed by",
        "up_to_date":"The app is up to date",
        "update_ready":"A new version is available",
        "check_again":"Check again",
        "checking":"Checking...",
        "visit_github":"Project page on GitHub", "article":"All about 2048",
        "article_failed":"Couldn't open the article",
        "download_update":"Download new version",
        "version_lbl":"Version",
        "update_avail":"Update available!",
        "confess_title":"One moment...",
        "confess_body":"To save cheat settings, you must admit:",
        "confess_line":"\"I cheat because I'm not good enough\"",
        "confess_yes":"I admit it", "confess_no":"Never!",
        "confess_rejected":"Back to practice then. Settings not saved.",
        "praise_title":"Respect!",
        "praise_body":"You chose to drop the cheats and play like a champ!",
        "praise_body2":"That's impressive. Your change was saved automatically.",
        "praise_ok":"Thanks!",
        "praise_toast":"Go play 'for real'\nJust don't give up too fast!",
        "mode_names":["Mode 1 - Classic","Mode 2 - 2/4 Control",
                      "Mode 3 - Cleaner","Mode 4 - Full Kit"],
        "actions":{
            "force_2":"Next tile will be 2",
            "force_4":"Next tile will be 4",
            "spawn_corner":"New tile far from the biggest",
            "clean_stuck":"Clear a stuck tile",
            "undo":"Undo a move",
            "smart_spawn":"Next tile: exactly what you need",
        },
        "action_detail":{
            "force_2":"Hold during a move - new tile spawns as 2, not 4 (keeps board tidy)",
            "force_4":"Hold during a move - new tile spawns as 4 (scores faster)",
            "spawn_corner":"Hold during a move - the new tile lands far from your biggest, off its chain",
            "clean_stuck":"Tap - on your next move the tile that hurts most vanishes (looks like a merge)",
            "undo":"Tap - restores the board to before your last move",
            "smart_spawn":"Hold during a move - the game picks the tile and the spot, in your favor",
        },
    },
}

# Global current-language shaper, set by Game each frame. Buttons use it too.
_CURRENT_LANG = "he"
def _has_hebrew(text):
    return any("\u0590" <= ch <= "\u05ff" for ch in text)

def shape_text(text):
    # Hebrew is put in display order in the Hebrew UI - and wherever it
    # shows up in the English one too ("עברית" in the language switch used
    # to come out reversed there)
    if _HAS_BIDI and (_CURRENT_LANG == "he" or _has_hebrew(text)):
        try:
            return _bidi_display(text)
        except Exception:
            return text
    return text

# "Live record": a tap jumps to a ready board a few moves before this tile,
# to "make history" in front of whoever sits next to you (live_record_board)
LIVE_TARGETS = (4096, 8192, 16384)
# each slot's number is the player's to pick, with arrows on the refuge
# screen (cfg "live_targets"); the slots keep their names (live_4096...)
LIVE_CHOICES = (4096, 8192, 16384, 32768, 65536, 131072)
LIVE_ACTIONS = ["live_%d" % t for t in LIVE_TARGETS]
ACTION_KEYS = ["smart_spawn","force_2","force_4","spawn_corner","clean_stuck","undo"] + LIVE_ACTIONS
HOLD_ACTIONS = {"smart_spawn","force_2","force_4","spawn_corner"}
TAP_ACTIONS  = {"clean_stuck","undo"} | set(LIVE_ACTIONS)

DIR_ARROWS = {"left":"←", "right":"→", "up":"↑", "down":"↓"}


def tip_phrase(S, key, params, seed=0):
    """The wording of a tip, from one language's strings S. A list holds
    several wordings: params["n"] (how many times the coach said this tip
    before - per value for a record) picks the next, so the same line never
    comes twice running; seed shifts where each session starts.
    A new biggest tile depends on the player's own best before it (prev):
    above it a line for that very tile (a first ever), equal to it 'your
    best again', below it one more of many - and with no prev (a game that
    does not count) a plain word of praise."""
    n = params.get("n", 0) + seed

    def one(t):
        if isinstance(t, (list, tuple)):
            return t[n % len(t)] if t else ""
        return t or ""
    if key == "tip_good_record" and "prev" in params:
        v, prev = params.get("value", 0), params["prev"]
        if v > prev:
            t = S.get("record_first", {}).get(str(v)) or S.get("record_first_any")
        elif v == prev:
            t = S.get("record_tie")
        else:
            t = S.get("record_again", {}).get(str(v)) or S.get("record_again_any")
        if t:
            return one(t)
    return one(S.get(key, ""))

def live_record_board(n, target, rng=random):
    """A board from a strong game, a few moves before `target`: the big tiles
    in a snake from a corner (target/2, target/4, ... down to a pair of 4s),
    the way good players build them. Merging the pair starts a run of merges
    along the snake that ends in `target` - each move of it ordinary. A few
    small tiles around, and a score and move count that tiles like these
    would really have (about 1 new tile in 10 is a 4).
    Returns (grid, score, moves)."""
    t = target.bit_length() - 1
    path = []                               # the snake, from the bottom-left
    for rb in range(n):
        cols = range(n) if rb % 2 == 0 else range(n - 1, -1, -1)
        path += [(n - 1 - rb, c) for c in cols]
    low = 2
    # room to move (4x4 ends at 8s/16s for the big ones), and a run of at
    # most 12 merges: a big target starts its snake from bigger tiles
    while (t - low) + 1 > min(n * n - 5, 13):
        low += 1
    chain = [1 << k for k in range(t - 1, low - 1, -1)] + [1 << low]
    grid = [[0] * n for _ in range(n)]
    for (r, c), v in zip(path, chain):
        grid[r][c] = v
    rest = path[len(chain):]
    empties = max(2, round(len(rest) * 0.3))
    small = [2, 2, 2, 4, 4, 8, 16, 32, 64] if n > 4 else [2, 2, 4, 8]
    for r, c in rng.sample(rest, len(rest) - empties):
        grid[r][c] = rng.choice(small)
    # one of the 8 corners/turns, so it is not always the same picture
    for _ in range(rng.randrange(4)):
        grid = [list(row) for row in zip(*grid[::-1])]
    if rng.random() < 0.5:
        grid = [row[::-1] for row in grid]
    vals = [v for row in grid for v in row if v]
    # a tile v built from 2s scores v*(log2 v - 1); every 4 that fell (1 in
    # 10 new tiles; v/22 of them in v) saved 4 points
    exp = sum(v * (v.bit_length() - 2) - 4 * v / 22 for v in vals if v >= 4)
    score = int(exp * rng.uniform(0.985, 1.0)) // 4 * 4
    moves = int(sum(vals) / 2.2 * rng.uniform(0.96, 1.04))
    return grid, score, moves

DRAG_MIN = 24       # logical px: a shorter drag is a click, not a move (= the web's swipe)

def drag_direction(start, end):
    """The move a mouse drag / swipe from start to end means, or None."""
    if start is None:
        return None
    dx, dy = end[0] - start[0], end[1] - start[1]
    if max(abs(dx), abs(dy)) < DRAG_MIN:
        return None
    if abs(dx) > abs(dy):
        return "right" if dx > 0 else "left"
    return "down" if dy > 0 else "up"

# Keys we never allow binding to (reserved for gameplay/navigation).
RESERVED_KEYS = {pygame.K_LEFT, pygame.K_RIGHT, pygame.K_UP, pygame.K_DOWN,
                 pygame.K_a, pygame.K_w, pygame.K_s, pygame.K_d,
                 pygame.K_ESCAPE}

def key_display_name(code):
    """Human-readable label for a pygame key code (or None)."""
    if code is None:
        return None
    try:
        name = pygame.key.name(code)
    except Exception:
        return "?"
    # tidy up common names
    pretty = {
        "left shift":"Shift(L)", "right shift":"Shift(R)",
        "left ctrl":"Ctrl(L)", "right ctrl":"Ctrl(R)",
        "left alt":"Alt(L)", "right alt":"Alt(R)",
        "left meta":"Meta(L)", "right meta":"Meta(R)",
        "space":"Space", "return":"Enter", "tab":"Tab",
    }
    return pretty.get(name, name.upper() if len(name)==1 else name.title())

# Chance per spawn that the new tile is placed adversarially (see
# Board._evil_cell). Values are calibrated so "hard" stings and "evil" hurts.
# Calibrated by simulation (400 games/setting): hard cuts a solid player's
# 2048-reach rate roughly in half; evil makes 2048 nearly unreachable while
# 512-1024 stays common. See git history / release notes for the full table.
DIFFICULTY_EVIL_P = {"normal": 0.0, "hard": 0.30, "evil": 0.75, "impossible": 1.0}
# "impossible": every new tile is evil, and the computer picks its value too
# (2 or 4, whichever hurts more) - see Board._worst_spawn
BOARD_SIZES = (4, 5, 6)
# Drawing is done at this many times the window's pixels, then shrunk (crisp
# edges). A slow computer steps down on its own (Game._note_frame_time).
QUALITY_TRIES = 3                 # a lower quality stays only once it was needed on this many starts
RENDER_QUALITIES = (2.0, 1.0)


def start_quality(cfg):
    """The drawing quality a start begins at. Stepped down before - maybe the
    computer was only busy then (a build, an update): the sharp quality is
    tried again, until it stepped down on QUALITY_TRIES starts."""
    q = float(cfg.get("render_quality", 2.0))
    if q < RENDER_QUALITIES[0] and cfg.get("quality_drops", 0) < QUALITY_TRIES:
        q = RENDER_QUALITIES[0]
    return q     # 1.5 saved ~10% only: a non-integer shrink is costly too
SLOW_FRAME = 0.012          # s: a frame drawn slower than this, typically, is too slow
HITCH_FRAME = 0.08          # s: a frame this long is a stall an eye sees

def _system_language():
    """The language a first run starts in: Hebrew when this computer speaks it
    (a Hebrew keyboard, Windows in Hebrew or Hebrew regional settings),
    English everywhere else - so nobody meets a screen they cannot read."""
    try:
        import ctypes
        k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
        ids = [k32.GetUserDefaultUILanguage(), k32.GetUserDefaultLangID()]
        n = u32.GetKeyboardLayoutList(0, None)
        if n > 0:
            arr = (ctypes.c_void_p * n)()
            n = u32.GetKeyboardLayoutList(n, arr)
            ids += [(h or 0) & 0xFFFF for h in arr[:n]]
        return "he" if any((i & 0x3FF) == 0x0D for i in ids) else "en"   # 0x0D = Hebrew
    except Exception:
        return "he"


def default_config():
    return {
        "config_version": 3,
        "grid_size":4, "language":_system_language(), "active_profile":0,
        # a best for each board size (a 6x6 score says nothing about a 4x4 one)
        "highscores":{str(n): 0 for n in BOARD_SIZES},
        # the biggest tile ever made on each size - under the same rule as the
        # best score - so the coach knows a first 2048 from the tenth
        "best_tiles":{str(n): 0 for n in BOARD_SIZES},
        "sound":True, "infinite":True, "show_tips":True, "resume_game":True,
        "persist_cheats":False,
        "count_cheats_in_best":False, "difficulty":"normal",
        "render_quality": 2.0,       # see Game._note_frame_time
        "quality_drops": 0,          # starts it stepped down on (QUALITY_TRIES)
        # the pilot (pilot2049): how it thinks and plays, and whether a game
        # it played in counts for the best (like the cheats: off)
        "pilot_mode": "auto", "pilot_pace": "normal", "pilot_corner": "bottom_right",
        "pilot_chain": "any", "pilot_guard": True, "pilot_relocate": True,
        "pilot_in_best": False,
        # the pilot at all: off, no plane on the game screen (some players
        # want none of it - it takes the fun away). Off until the player turns
        # it on; the first time, a word of warning (pilot_warned once read)
        "pilot_on": False, "pilot_warned": False,
        # ...and so that no one misses it: time at play (seconds of moves),
        # and how many times a window has offered it (Game.INVITE_AFTER)
        "play_secs": 0, "pilot_invites": 0,
        "puzzles_solved": [], "puzzle_at": 0, "puzzle_tip": 0,
        "live_targets": list(LIVE_TARGETS),
        "profiles":[
            {"map":{}},
            {"map":{"force_4":pygame.K_LSHIFT}},
            {"map":{"clean_stuck":pygame.K_LSHIFT,"undo":pygame.K_LCTRL}},
            {"map":{"force_4":pygame.K_LSHIFT,"clean_stuck":pygame.K_c,
                    "undo":pygame.K_z,"spawn_corner":pygame.K_LALT,
                    "smart_spawn":pygame.K_x, **LIVE_DEFAULT_KEYS}},
        ],
    }

# the number row: never a game key, and each digit opens its target:
# 4 -> 4096, 8 -> 8192, 1 -> 16384
LIVE_DEFAULT_KEYS = {"live_4096": pygame.K_4, "live_8192": pygame.K_8,
                     "live_16384": pygame.K_1}

CONFIG_VERSION = 4

# Legacy name->code map, to migrate old configs that stored key names.
_LEGACY_KEYNAMES = {
    "Left Shift":pygame.K_LSHIFT, "Right Shift":pygame.K_RSHIFT,
    "Left Ctrl":pygame.K_LCTRL, "Right Ctrl":pygame.K_RCTRL,
    "Left Alt":pygame.K_LALT, "Space":pygame.K_SPACE, "Tab":pygame.K_TAB,
    "Q":pygame.K_q,"E":pygame.K_e,"F":pygame.K_f,"C":pygame.K_c,
    "V":pygame.K_v,"B":pygame.K_b,"Z":pygame.K_z,"X":pygame.K_x,
    "1":pygame.K_1,"2":pygame.K_2,"3":pygame.K_3,"None":None,
}
def _migrate_map(m):
    """Convert any legacy string key names in a profile map to int keycodes."""
    out = {}
    for action, val in m.items():
        if isinstance(val, str):
            code = _LEGACY_KEYNAMES.get(val)
            if code is not None:
                out[action] = code
        elif isinstance(val, int):
            out[action] = val
    return out

def _read_json(path):
    # utf-8-sig: a file saved by Notepad/PowerShell starts with a BOM, which
    # plain utf-8 json rejects - that silently reset the settings
    with open(path, "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data

def _is_score(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0

def _bests_from_one(saved):
    """Up to 1.0.0 there was ONE best for all board sizes ("highscore"). Which
    size it was made on was never recorded: it goes to the size the player has
    selected, so nobody opens the game to find it gone. (The old number stays
    in the file.)"""
    bests = {str(n): 0 for n in BOARD_SIZES}
    n = saved.get("grid_size")
    if _is_score(saved.get("highscore")):
        bests[str(n if n in BOARD_SIZES else 4)] = saved["highscore"]
    return bests

def _is_tile(v):
    return _is_score(v) and (v == 0 or (v >= 2 and v & (v - 1) == 0))

def _tiles_from_scores(highscores):
    """Configs from before 1.4 kept no best tile: guess it from the best
    score, from ABOVE (the biggest tile that score could hold), so the coach
    never calls a tile 'your first' that the player has made before. A tile
    2^r takes about (r-1)*2^r points to build; with fours, ~80% of that."""
    out = {}
    for n in BOARD_SIZES:
        hs = highscores.get(str(n), 0)
        t = 0
        r = 2
        while hs > 0 and r <= 20 and (r - 2) * (1 << r) * 0.8 <= hs:
            t = 1 << r
            r += 1
        out[str(n)] = t
    return out

def _sanitize_config(cfg):
    """Coerce every field to a sane value so a hand-edited or half-written
    config can never crash the game (e.g. an unknown language)."""
    d = default_config()
    def pick(key, ok):
        if not ok(cfg.get(key)):
            cfg[key] = d[key]
    pick("grid_size", lambda v: v in BOARD_SIZES)
    pick("language", lambda v: v in STRINGS)
    pick("difficulty", lambda v: v in DIFFICULTY_EVIL_P)
    pick("render_quality", lambda v: v in RENDER_QUALITIES and not isinstance(v, bool))
    pick("quality_drops", lambda v: isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 10 ** 6)
    if isinstance(cfg.get("pilot_mode"), str):        # four modes before, two now
        cfg["pilot_mode"] = pilotmod.OLD_MODES.get(cfg["pilot_mode"], cfg["pilot_mode"])
    pick("pilot_mode", lambda v: v in pilotmod.MODES)
    ids = {p["id"] for p in PUZZLES}
    ps = cfg.get("puzzles_solved")
    cfg["puzzles_solved"] = sorted({i for i in ps if i in ids}) if isinstance(ps, list) else []
    pick("puzzle_at", lambda v: isinstance(v, int) and not isinstance(v, bool)
         and 0 <= v < len(PUZZLES))
    lt = cfg.get("live_targets")
    if not (isinstance(lt, list) and len(lt) == len(LIVE_TARGETS)
            and all(v in LIVE_CHOICES and not isinstance(v, bool) for v in lt)):
        cfg["live_targets"] = list(LIVE_TARGETS)
    pick("puzzle_tip", lambda v: isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 10 ** 6)
    pick("play_secs", lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 10 ** 9)
    pick("pilot_invites", lambda v: isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 100)
    for k in ("sound", "infinite", "show_tips", "resume_game", "persist_cheats",
              "count_cheats_in_best", "pilot_on", "pilot_warned", "pilot_in_best"):
        pick(k, lambda v: isinstance(v, bool))
    hs = cfg.get("highscores")
    hs = hs if isinstance(hs, dict) else {}
    cfg["highscores"] = {str(n): (hs[str(n)] if _is_score(hs.get(str(n))) else 0)
                         for n in BOARD_SIZES}
    bt = cfg.get("best_tiles")
    bt = bt if isinstance(bt, dict) else {}
    cfg["best_tiles"] = {str(n): (bt[str(n)] if _is_tile(bt.get(str(n))) else 0)
                         for n in BOARD_SIZES}
    profs = cfg.get("profiles")
    if not (isinstance(profs, list) and profs
            and all(isinstance(p, dict) and isinstance(p.get("map"), dict)
                    for p in profs)):
        cfg["profiles"] = d["profiles"]
    for p in cfg["profiles"]:
        p["map"] = {a: v for a, v in p["map"].items()
                    if a in ACTION_KEYS and isinstance(v, int)
                    and not isinstance(v, bool)}
    pick("active_profile", lambda v: isinstance(v, int)
         and not isinstance(v, bool) and 0 <= v < len(cfg["profiles"]))
    return cfg

def load_config():
    cfg = default_config()
    saved = None
    for path in (CONFIG_PATH, CONFIG_PATH + ".bak"):
        if os.path.exists(path):
            try:
                saved = _read_json(path)
                break
            except Exception:
                continue        # corrupt -> fall back to the last good copy
    if saved is not None:
        try:
            old_version = saved.get("config_version", 1)
            cfg.update(saved)
            if not isinstance(saved.get("highscores"), dict):
                cfg["highscores"] = _bests_from_one(saved)
            if not isinstance(saved.get("best_tiles"), dict):
                hs = cfg["highscores"]
                cfg["best_tiles"] = _tiles_from_scores(hs if isinstance(hs, dict) else {})
            cfg["config_version"] = CONFIG_VERSION
            if not cfg.get("profiles"):
                cfg["profiles"] = default_config()["profiles"]
            # migrate any legacy string key-names to int keycodes
            for p in cfg["profiles"]:
                if isinstance(p.get("map"), dict):
                    p["map"] = _migrate_map(p["map"])
            # If the config predates the built-in-modes fix (v3 repairs configs
            # damaged by the old exit-wipe bug too), re-seed the four built-in
            # modes so "Mode 2" etc. come with their cheats again.
            # (User's grid/language/sound/highscore are preserved above.)
            if old_version < 3:
                cfg["profiles"] = default_config()["profiles"]
                cfg["active_profile"] = 0
            elif old_version < 4 and len(cfg["profiles"]) > 3:
                # kept cheats from before 1.3: Mode 4 gets the live-record
                # keys too, where the player has not used those keys
                m = cfg["profiles"][3].get("map")
                if isinstance(m, dict):
                    for a, k in LIVE_DEFAULT_KEYS.items():
                        if a not in m and k not in m.values():
                            m[a] = k
        except Exception:
            pass
    return _sanitize_config(cfg)

def finalize_config_for_quit(cfg):
    """On exit: unless the player opted to keep cheats, restore the four
    built-in modes to their defaults and return to honest Mode 1."""
    if not cfg.get("persist_cheats", False):
        cfg["profiles"] = default_config()["profiles"]
        cfg["active_profile"] = 0
    return cfg

def _atomic_write_json(path, data, backup=False):
    """Write to a temp file and swap it in, so a crash or power cut mid-write
    can never leave a half-written file (which used to reset everything,
    the high score included). Optionally keep the previous file as .bak."""
    _write_text_atomic(path, json.dumps(data, indent=2, ensure_ascii=False), backup)


def _write_text_atomic(path, text, backup=False):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        try:
            os.fsync(f.fileno())
        except Exception:
            pass
    if backup and os.path.exists(path):
        try:
            _read_json(path)                 # only back up a good file
            os.replace(path, path + ".bak")
        except Exception:
            pass
    os.replace(tmp, path)

class _DiskWriter:
    """The saves made during play go to disk on a thread of their own. The
    write itself waits for the disk (fsync), and on the window's thread that
    froze the game - up to 60 ms on a fast SSD, far more on a weak computer's
    disk. The text is made on the caller's thread (the data keeps changing);
    only the newest text of each file is written, and a direct save made
    later always wins over an older one still waiting here."""

    def __init__(self):
        self._cv = threading.Condition()
        self._io = threading.Lock()
        self._todo = {}              # path -> (seq, text, backup)
        self._seq = {}               # path -> newest seq handed out
        self._busy = 0
        self._thread = None

    def _next(self, path):
        n = self._seq.get(path, 0) + 1
        self._seq[path] = n
        return n

    def later(self, path, text, backup=False):
        with self._cv:
            self._todo[path] = (self._next(path), text, backup)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="2049-save", daemon=True)
                self._thread.start()
            self._cv.notify()

    def now(self, path, write):
        """A direct save: newer than anything waiting for this file."""
        with self._cv:
            seq = self._next(path)
            self._todo.pop(path, None)
        with self._io:
            if self._seq.get(path) == seq:
                write()

    def _run(self):
        while True:
            with self._cv:
                while not self._todo:
                    self._cv.wait()
                path, (seq, text, backup) = self._todo.popitem()
                self._busy += 1
            try:
                with self._io:
                    if self._seq.get(path) == seq:
                        _write_text_atomic(path, text, backup)
            except Exception:
                pass
            with self._cv:
                self._busy -= 1
                self._cv.notify_all()

    def wait(self, secs=5.0):
        """Until everything handed over is on disk (tests, quitting)."""
        end = time.monotonic() + secs
        with self._cv:
            while (self._todo or self._busy) and time.monotonic() < end:
                self._cv.wait(0.05)


_WRITER = _DiskWriter()


def save_config(cfg, background=False):
    try:
        if background:
            _WRITER.later(CONFIG_PATH, json.dumps(cfg, indent=2, ensure_ascii=False), True)
        else:
            _WRITER.now(CONFIG_PATH, lambda: _atomic_write_json(CONFIG_PATH, cfg, backup=True))
    except Exception:
        pass

GAME_PATH = os.path.join(user_data_dir(), "2049_game.json")

def save_game_state(state, background=False):
    def write():
        if state is None:
            if os.path.exists(GAME_PATH):
                os.remove(GAME_PATH)
        else:
            _atomic_write_json(GAME_PATH, state)
    try:
        if background and state is not None:
            _WRITER.later(GAME_PATH, json.dumps(state, indent=2, ensure_ascii=False))
        else:
            _WRITER.now(GAME_PATH, write)
    except Exception:
        pass

def load_game_state():
    try:
        if os.path.exists(GAME_PATH):
            return _read_json(GAME_PATH)
    except Exception:
        pass
    return None

# ============================================================================
# Board
# ============================================================================
class Board:
    def __init__(self, size):
        self.size = size
        self.grid = [[0]*size for _ in range(size)]
        self.score = 0
    def clone(self):
        b = Board(self.size); b.grid = copy.deepcopy(self.grid); b.score = self.score
        return b
    def empty_cells(self):
        return [(r,c) for r in range(self.size)
                for c in range(self.size) if self.grid[r][c]==0]
    def ranks(self):
        """Flat rank tuple for the brain (0 = empty, k = 2**k)."""
        return brain.to_ranks(self.grid)[0]

    def far_cells(self, cells):
        """Of these empty cells, the ones farthest from the biggest tile
        (the 'new tile far away' assist - brain.far_cells)."""
        n = self.size
        far = set(brain.far_cells(self.ranks(), n, [r * n + c for r, c in cells]))
        return [(r, c) for (r, c) in cells if r * n + c in far]

    def spawn(self, force_value=None, prefer_far=False, evil=False, at=None, pick_value=False):
        cells = self.empty_cells()
        if not cells: return None
        if at is not None and at in cells:
            # a spawn already chosen by the brain (the 'smart tile' assist)
            r, c = at
            val = force_value or 2
            self.grid[r][c] = val
            return (r, c, val)
        if prefer_far:
            cells = self.far_cells(cells) or cells
        if evil and pick_value and not force_value:
            # 'impossible': the worst cell AND value - even on the last free
            # cell (the value still hurts). The 'next tile is 2/4' assist wins
            # over it: then only the cell is chosen, as below
            (r, c), val = self._worst_spawn(cells)
            self.grid[r][c] = val
            return (r, c, val)
        val = force_value if force_value else (4 if random.random()<0.1 else 2)
        # evil placement runs AFTER the 'far' filter so that assist still
        # constrains where the adversary may strike
        if evil and len(cells) > 1:
            r,c = self._evil_cell(cells, val)
        else:
            r,c = random.choice(cells)
        self.grid[r][c] = val
        return (r,c,val)

    def adjacent_pairs(self):
        n = self.size; cnt = 0
        for r in range(n):
            for c in range(n):
                v = self.grid[r][c]
                if v == 0: continue
                if c+1 < n and self.grid[r][c+1] == v: cnt += 1
                if r+1 < n and self.grid[r+1][c] == v: cnt += 1
        return cnt

    def max_in_corner(self):
        n = self.size
        mx = self.max_tile()
        return mx in (self.grid[0][0], self.grid[0][n-1],
                      self.grid[n-1][0], self.grid[n-1][n-1])

    def _evil_cell(self, cells, val):
        """Where an evil tile lands (difficulty hard / evil): the cell that
        hurts the player most. With the C engine (desktop, 4x4) by a deep
        search; else by the brain's one-move look (brain.evil_cells), as in
        the browser. Measured on 300 simulated games each (3.12.2026), the
        score a human-like player keeps: hard 73% with the engine, 80% with
        the brain (the old rule here: 90%); evil 59% / 68% (old: 70%).
        Ties break at random so evil tiles don't look scripted."""
        n = self.size
        idx = [r * n + c for r, c in cells]
        eng = engine_for(self.grid)
        worst = None
        if eng is not None:
            try:
                worst = eng.worst_cells(self.grid, val, idx)
            except Exception:
                worst = None
        if not worst:
            worst = brain.evil_cells(self.ranks(), n, val.bit_length() - 1, idx)
        return divmod(random.choice(worst), n)

    def _worst_spawn(self, cells):
        """Difficulty 'impossible': where the new tile lands AND which it is
        (2 or 4) - the pair that hurts the player most; the engine's deep
        search on 4x4 (desktop), else the brain's one-move look, as in the
        browser. Equally bad pairs: one at random. Measured (4.12.2026,
        research/evil_sim.py, 24 games): the engine itself as the player
        reaches 64-256; 'evil' (75%, a random value) lets it reach 1024."""
        n = self.size
        idx = [r * n + c for r, c in cells]
        worst = None
        eng = engine_for(self.grid)
        if eng is not None:
            try:
                worst = list(eng.worst_spawns(self.grid, idx))
            except Exception:
                worst = None
        if not worst:
            worst = [(i, 1 << rank) for i, rank in
                     brain.evil_spawns(self.ranks(), n, (1, 2), idx)]
        i, val = random.choice(worst) if worst else (random.choice(idx), 2)
        return divmod(i, n), val

    def _line_moves(self, line):
        entries = [(v,i) for i,v in enumerate(line) if v!=0]
        new_line = [0]*len(line); moves = []; dest = 0; i = 0
        while i < len(entries):
            v, src = entries[i]
            if i+1 < len(entries) and entries[i+1][0]==v:
                src2 = entries[i+1][1]
                new_line[dest] = v*2
                moves.append((dest,[src,src2],True,v*2))
                i += 2
            else:
                new_line[dest] = v
                moves.append((dest,[src],False,v))
                i += 1
            dest += 1
        return new_line, moves

    def move(self, direction):
        n = self.size; changed = False; gain = 0; anims = []; merges = []
        if direction in ("left","right"):
            for r in range(n):
                line = self.grid[r][:]
                oriented = line[:] if direction=="left" else line[::-1]
                new_line, moves = self._line_moves(oriented)
                back = (lambda p: p) if direction=="left" else (lambda p: n-1-p)
                for dest,srcs,merged,val in moves:
                    for s in srcs:
                        anims.append({"from":(r,back(s)),"to":(r,back(dest)),
                                      "value":oriented[s],"merged":merged,"new_value":val})
                    if merged:
                        gain += val; merges.append((r,back(dest),val))
                final = new_line if direction=="left" else new_line[::-1]
                if final != line: changed = True
                self.grid[r] = final
        else:
            for c in range(n):
                line = [self.grid[r][c] for r in range(n)]
                oriented = line[:] if direction=="up" else line[::-1]
                new_line, moves = self._line_moves(oriented)
                back = (lambda p: p) if direction=="up" else (lambda p: n-1-p)
                for dest,srcs,merged,val in moves:
                    for s in srcs:
                        anims.append({"from":(back(s),c),"to":(back(dest),c),
                                      "value":oriented[s],"merged":merged,"new_value":val})
                    if merged:
                        gain += val; merges.append((back(dest),c,val))
                final = new_line if direction=="up" else new_line[::-1]
                if final != line: changed = True
                for r in range(n):
                    self.grid[r][c] = final[r]
        if changed: self.score += gain
        return changed, anims, merges

    def can_move(self):
        if self.empty_cells(): return True
        n = self.size
        for r in range(n):
            for c in range(n):
                v = self.grid[r][c]
                if (c+1<n and self.grid[r][c+1]==v) or (r+1<n and self.grid[r+1][c]==v):
                    return True
        return False
    def max_tile(self):
        return max(max(row) for row in self.grid)

    def clean_target(self, analysis=None):
        """The tile the 'clear stuck tile' assist should remove: the low tile
        whose disappearance helps the position most (the brain's harm
        measure), or None when no low tile is really in the way."""
        if analysis is None:
            analysis = brain.Analysis.of_grid(self.grid)
        p = analysis.problem
        return None if p is None else divmod(p, self.size)

    def remove_stuck_low(self, analysis=None):
        pos = self.clean_target(analysis)
        if pos is not None:
            self.grid[pos[0]][pos[1]] = 0
        return pos

# ============================================================================
FALLBACK_GLYPHS = set("←↑→↓✓")   # not in Rubik

class MixedFont:
    """A font that draws with `main` and switches to `fallback` for the few
    characters main has no glyph for, all on one shared baseline. Same
    surface as pygame.font.Font for what the game uses."""

    def __init__(self, main, fallback):
        self.main, self.fb = main, fallback
        self._asc = max(main.get_ascent(), fallback.get_ascent())
        self._h = self._asc + max(-main.get_descent(), -fallback.get_descent())

    def _runs(self, text):
        runs, cur, cur_fb = [], "", None
        for ch in text:
            fb = ch in FALLBACK_GLYPHS
            if cur and fb != cur_fb:
                runs.append((cur, cur_fb)); cur = ""
            cur += ch; cur_fb = fb
        if cur:
            runs.append((cur, cur_fb))
        return runs

    def size(self, text):
        w = 0
        for run, fb in self._runs(text):
            w += (self.fb if fb else self.main).size(run)[0]
        return (w, self._h)

    def render(self, text, aa, color, background=None):
        runs = self._runs(text)
        if len(runs) <= 1 and not (runs and runs[0][1]):
            return self.main.render(text, aa, color, background)
        surf = pygame.Surface((max(1, self.size(text)[0]), self._h), pygame.SRCALPHA)
        if background is not None:
            surf.fill(background)
        x = 0
        for run, fb in runs:
            f = self.fb if fb else self.main
            img = f.render(run, aa, color)
            surf.blit(img, (x, self._asc - f.get_ascent()))
            x += img.get_width()
        return surf

    def get_height(self):
        return self._h

    def get_linesize(self):
        return self.main.get_linesize()

    def get_ascent(self):
        return self._asc


# ============================================================================
class Button:
    def __init__(self, rect, label, font, base=BTN_BG, text_col=BTN_TEXT):
        self.rect = pygame.Rect(rect); self.label = label; self.font = font
        self.base = base; self.text_col = text_col
    def draw(self, surf):
        # surf is a ScaledScreen proxy: use its scaled primitives
        surf.rect(self.base, self.rect, border_radius=6)
        t = self.font.render(shape_text(self.label), True, self.text_col)
        r = t.get_rect(center=(self.rect.centerx*surf.s, self.rect.centery*surf.s))
        surf.surf.blit(t, r)
    def hit(self, pos):
        return self.rect.collidepoint(pos)

def ease_out(t):
    return 1 - (1-t)**3

class ScaledScreen:
    """Proxy that scales every draw/blit coordinate by a factor, so all UI code
    can be written in logical coordinates while rendering at higher resolution
    for crisp, anti-aliased output. Wraps a larger pygame Surface.
    The factor may be fractional (twice the window's display scaling, e.g.
    2.5 at 125%) - so the final shrink onto the window is always exactly
    2:1, which keeps edges and text sharp. Everything that pygame wants in
    whole pixels is rounded here."""
    def __init__(self, surface, scale):
        self.surf = surface
        self.s = scale
    def _i(self, v):
        return int(round(v * self.s))
    def _rz(self, rect):
        # scale a rect-like (Rect or 4-tuple) by s, snapped to whole pixels
        if isinstance(rect, pygame.Rect):
            x, y, w, h = rect.x, rect.y, rect.w, rect.h
        else:
            x, y, w, h = rect
        x0, y0 = self._i(x), self._i(y)
        return pygame.Rect(x0, y0, self._i(x + w) - x0, self._i(y + h) - y0)
    def _pz(self, pt):
        return (pt[0]*self.s, pt[1]*self.s)
    def fill(self, color, rect=None):
        if rect is None:
            self.surf.fill(color)
        else:
            self.surf.fill(color, self._rz(rect))
    def blit(self, src, dest, *a, **k):
        # If dest is a Rect produced by src.get_rect(center=(lx,ly)) with the
        # text rendered at SS scale, recover the logical center and place the
        # SS-sized text centered at (lx*s, ly*s). Otherwise treat dest as a
        # logical top-left point and scale it.
        if isinstance(dest, pygame.Rect):
            # logical center = dest.center (rect was built in logical center,
            # but src is SS-sized, so its own w/h are SS). Recover center:
            cx = dest.x + dest.w/2
            cy = dest.y + dest.h/2
            tw, th = src.get_width(), src.get_height()
            self.surf.blit(src, (round(cx*self.s - tw/2),
                                 round(cy*self.s - th/2)), *a, **k)
        else:
            self.surf.blit(src, (round(dest[0]*self.s), round(dest[1]*self.s)),
                           *a, **k)
    def blit_topleft_scaled(self, src, logical_xy):
        self.surf.blit(src, (round(logical_xy[0]*self.s),
                             round(logical_xy[1]*self.s)))
    def get_size(self):
        return (self.surf.get_width()/self.s, self.surf.get_height()/self.s)
    def get_width(self):
        return self.surf.get_width()/self.s
    def get_height(self):
        return self.surf.get_height()/self.s
    # scaled primitive helpers (called by draw_* wrappers)
    def rect(self, color, rect, width=0, border_radius=0):
        pygame.draw.rect(self.surf, color, self._rz(rect),
                         self._i(width) if width else 0,
                         border_radius=self._i(border_radius))
    def circle(self, color, center, radius, width=0):
        pygame.draw.circle(self.surf, color, self._pz(center),
                           radius*self.s, self._i(width) if width else 0)
    def line(self, color, p1, p2, width=1):
        pygame.draw.line(self.surf, color, self._pz(p1), self._pz(p2),
                         max(1, self._i(width)))
    def polygon(self, color, points, width=0):
        pts = [self._pz(p) for p in points]
        pygame.draw.polygon(self.surf, color, pts, self._i(width) if width else 0)
    def arc(self, color, rect, a0, a1, width=1):
        pygame.draw.arc(self.surf, color, self._rz(rect), a0, a1,
                        max(1, self._i(width)))
    def card(self, color, rect, radius=12, shadow=True):
        """Rounded card with an optional soft drop shadow for depth."""
        r = self._rz(rect)
        rad = self._i(radius)
        if shadow:
            pad = self._i(16)
            sh = pygame.Surface((r.w + pad, r.h + pad), pygame.SRCALPHA)
            sh.fill((60, 50, 40, 0))     # keep blur from dragging in black
            pygame.draw.rect(sh, (60, 50, 40, 45),
                             (self._i(8), self._i(10), r.w, r.h),
                             border_radius=rad)
            try:
                # cheap blur: scale down and up
                small = pygame.transform.smoothscale(sh, (max(1,sh.get_width()//4),
                                                          max(1,sh.get_height()//4)))
                sh = pygame.transform.smoothscale(small, sh.get_size())
            except Exception:
                pass
            self.surf.blit(sh, (r.x - self._i(8), r.y - self._i(10)))
        pygame.draw.rect(self.surf, color, r, border_radius=rad)

# ============================================================================
#  Platform helpers: window sizing, single instance, accessibility hotkeys
# ============================================================================
def window_geometry(w, h):
    """(scale, client_pos) for the window. Scale = the display's own scaling
    (125%/150% screens get a properly sized window), shrunk when needed so
    the WHOLE window - title bar and borders included, measured exactly -
    fits the work area above the taskbar. client_pos centres it in that
    work area (SDL's own centring uses the full screen, so on a small
    screen the bottom slid under the taskbar). (1.0, None) elsewhere."""
    if sys.platform != "win32":
        return 1.0, None
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        try:
            dpi = user32.GetDpiForSystem()
        except Exception:
            hdc = user32.GetDC(0)
            dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)   # LOGPIXELSY
            user32.ReleaseDC(0, hdc)
        wa = wintypes.RECT()
        if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(wa), 0):
            return max(1.0, dpi / 96.0), None
        # the frame SDL gives a fixed-size window: caption, sysmenu, minimize
        style = 0x00C00000 | 0x00080000 | 0x00020000
        fr = wintypes.RECT(0, 0, 100, 100)
        try:
            user32.AdjustWindowRectExForDpi(ctypes.byref(fr), style, False, 0, dpi)
        except Exception:
            user32.AdjustWindowRectEx(ctypes.byref(fr), style, False, 0)
        extra_w = (fr.right - fr.left) - 100
        extra_h = (fr.bottom - fr.top) - 100
        aw, ah = wa.right - wa.left, wa.bottom - wa.top
        s = min(max(1.0, dpi / 96.0), (ah - extra_h - 8) / h, (aw - extra_w - 8) / w)
        s = max(0.55, s)
        cw, ch = round(w * s), round(h * s)
        x = wa.left + (aw - cw - extra_w) // 2 - fr.left
        y = wa.top + max(0, (ah - ch - extra_h) // 2) - fr.top
        return s, (x, y)
    except Exception:
        return 1.0, None




SINGLE_INSTANCE_NAME = "BeniaBot.2049.SingleInstance"
_instance_handle = None


def acquire_single_instance(wait=0.0):
    """True if this is the only running copy. Otherwise bring the running
    window to the front and return False (the caller then just exits).
    The installer checks the same mutex name (AppMutex). `wait`: keep
    trying this long (a freshly updated copy starts while the old one is
    still closing)."""
    global _instance_handle
    if sys.platform == "win32":
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            end = time.monotonic() + wait
            while True:
                h = kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_NAME)
                if kernel32.GetLastError() != 183:      # not ALREADY_EXISTS
                    _instance_handle = h                # keep it for life
                    return True
                if h:
                    kernel32.CloseHandle(ctypes.c_void_p(h))
                if time.monotonic() >= end:
                    _activate_running_window()
                    return False
                time.sleep(0.2)
        except Exception:
            pass
        return True
    try:                                                # macOS / Linux
        import fcntl
        f = open(os.path.join(user_data_dir(), ".2049.lock"), "w")
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _instance_handle = f
    except BlockingIOError:
        return False
    except Exception:
        pass
    return True


def release_single_instance():
    """Let go of the single-instance mutex before handing over to a new
    version (its installer, or the swapped exe)."""
    global _instance_handle
    h, _instance_handle = _instance_handle, None
    if h is None:
        return
    try:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(h))
        else:
            h.close()
    except Exception:
        pass


def independent_env():
    """Environment for a process that must run as its own, separate copy.
    A one-file PyInstaller exe hands its children hidden variables
    (_PYI_*, _MEIPASS2) that make a newly started copy think it is a part
    of THIS one and run from this copy's temporary folder - which is gone
    the moment we exit. The relaunch after an update failed exactly so.
    PYINSTALLER_RESET_ENVIRONMENT=1 is PyInstaller's documented switch."""
    env = {k: v for k, v in os.environ.items()
           if not (k.upper().startswith("_PYI_") or k.upper().startswith("_MEIPASS"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def _cleanup_after_update():
    """A portable update leaves the previous exe as '<exe>.old' (a running
    exe can be renamed, not deleted). Remove it once that copy has exited."""
    if not getattr(sys, "frozen", False):
        return
    old = sys.executable + ".old"
    if not os.path.exists(old):
        return
    def worker():
        for _ in range(60):
            try:
                os.remove(old)
                return
            except FileNotFoundError:
                return
            except Exception:
                time.sleep(1.0)
    threading.Thread(target=worker, name="2049-cleanup", daemon=True).start()


def _activate_running_window():
    """Find the running 2049 window (SDL class + our title) and raise it."""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        found = []
        proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(hwnd, _):
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls, 64)
            title = ctypes.create_unicode_buffer(64)
            user32.GetWindowTextW(hwnd, title, 64)
            if cls.value in ("pygame", "SDL_app") and title.value == APP_NAME:
                found.append(hwnd)
                return False
            return True
        user32.EnumWindows(proto(cb), 0)
        if found:
            hwnd = found[0]
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)                  # SW_RESTORE
            # Windows only lets the foreground process hand over the
            # foreground. A one-file exe runs the game in a child process,
            # which may not have that right - so briefly share input state
            # with the current foreground thread (the documented way).
            kernel32 = ctypes.windll.kernel32
            fg = user32.GetForegroundWindow()
            me = kernel32.GetCurrentThreadId()
            other = user32.GetWindowThreadProcessId(fg, None) if fg else 0
            attached = bool(other and other != me
                            and user32.AttachThreadInput(me, other, True))
            try:
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            finally:
                if attached:
                    user32.AttachThreadInput(me, other, False)
            if user32.GetForegroundWindow() != hwnd:
                user32.FlashWindow(hwnd, True)              # at least flag it
    except Exception:
        pass


class AccessibilityHotkeys:
    """Pressing Shift five times (or holding it) pops up Windows' Sticky /
    Filter Keys dialogs - right on top of the game, mid-cheat. Microsoft's
    guidance for games: switch off only those *shortcut hotkeys* while the
    game has focus (never if the feature itself is on) and restore them
    when focus leaves or the game exits. Nothing is written to the
    registry, so even a crash leaves the user's settings intact."""

    def __init__(self):
        self.saved = None
        if sys.platform != "win32":
            return
        try:
            import ctypes

            class STICKYKEYS(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwFlags", ctypes.c_uint)]

            class TOGGLEKEYS(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwFlags", ctypes.c_uint)]

            class FILTERKEYS(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwFlags", ctypes.c_uint),
                            ("iWaitMSec", ctypes.c_uint), ("iDelayMSec", ctypes.c_uint),
                            ("iRepeatMSec", ctypes.c_uint), ("iBounceMSec", ctypes.c_uint)]

            self._spi = ctypes.windll.user32.SystemParametersInfoW
            self._ctypes = ctypes
            # (get, set, struct, "feature on" flag)
            self._kinds = [(0x003A, 0x003B, STICKYKEYS, 0x1),
                           (0x0034, 0x0035, TOGGLEKEYS, 0x1),
                           (0x0032, 0x0033, FILTERKEYS, 0x1)]
            self.saved = []
            for get, _set, st, _on in self._kinds:
                s = st()
                s.cbSize = ctypes.sizeof(st)
                self._spi(get, s.cbSize, ctypes.byref(s), 0)
                self.saved.append(s)
        except Exception:
            self.saved = None
        self.active = False

    def suppress(self):
        if not self.saved or self.active:
            return
        try:
            ct = self._ctypes
            for (get, set_, st, on), orig in zip(self._kinds, self.saved):
                if orig.dwFlags & on:
                    continue                 # the user uses the feature: hands off
                s = st()
                ct.memmove(ct.addressof(s), ct.addressof(orig), ct.sizeof(st))
                s.dwFlags &= ~(0x4 | 0x8)    # HOTKEYACTIVE | CONFIRMHOTKEY
                self._spi(set_, s.cbSize, ct.byref(s), 0)
            self.active = True
        except Exception:
            pass

    def restore(self):
        if not self.saved or not self.active:
            return
        try:
            ct = self._ctypes
            for (get, set_, st, on), orig in zip(self._kinds, self.saved):
                self._spi(set_, orig.cbSize, ct.byref(orig), 0)
        except Exception:
            pass
        self.active = False


class Analyst:
    """Runs brain analyses on a worker thread. Python threads share one
    interpreter lock, so thinking WHILE tiles slide made frames late
    (measured: 9-12% of frames over budget). The worker therefore waits
    while anything animates and thinks once the board settles; only the
    newest board is kept waiting (a burst of fast moves = one analysis).
    But a player who never stops would never be analysed at all - no tip,
    not even a warning (measured 20.11: 0 tips in 771 fast moves) - so a
    board never waits longer than MAX_WAIT: then it is analysed even while
    tiles move, and the coach gets the whole burst at once."""
    MAX_WAIT = 0.35

    def __init__(self):
        self._job = None
        self._since = None           # when the oldest unanalysed board arrived
        self._done = deque()
        self._busy_ui = False
        self._working = False
        self._cv = threading.Condition()
        t = threading.Thread(target=self._run, name="2049-brain", daemon=True)
        self._thread = t
        t.start()

    def submit(self, tag, grid):
        snap = [row[:] for row in grid]
        with self._cv:
            self._job = (tag, snap)              # newer board supersedes
            if self._since is None:
                self._since = time.monotonic()
            self._cv.notify()

    def set_ui_busy(self, busy):
        with self._cv:
            if busy != self._busy_ui:
                self._busy_ui = busy
                self._cv.notify()

    def _run(self):
        while True:
            with self._cv:
                while True:
                    if self._job is not None:
                        waited = time.monotonic() - self._since
                        if not self._busy_ui or waited >= self.MAX_WAIT:
                            break
                        self._cv.wait(self.MAX_WAIT - waited)
                    else:
                        self._cv.wait()
                tag, grid = self._job
                self._job = None
                self._since = None
                self._working = True
            try:
                self._ran_since = time.perf_counter()
                brain.PAUSE = self._pause
                a = brain.Analysis.of_grid(grid)
            except Exception:
                a = None
            with self._cv:
                self._done.append((tag, a))
                self._working = False

    def _pause(self):
        # while tiles move, let the UI thread run between chunks of thinking:
        # after every ~4 ms of work, 1 ms off (only this worker pauses - an
        # assist thinking on the UI thread must not)
        if self._busy_ui and threading.current_thread() is self._thread:
            now = time.perf_counter()
            if now - self._ran_since >= 0.004:
                time.sleep(0.001)
                self._ran_since = time.perf_counter()

    def results(self):
        with self._cv:
            out = list(self._done)
            self._done.clear()
        return out

    def idle(self):
        with self._cv:
            return self._job is None and not self._working


# ============================================================================
class Game:
    def __init__(self):
        make_dpi_aware()
        os.environ["SDL_VIDEO_CENTERED"] = "1"  # must be set before init
        # Only what the game needs, and NOT audio here: on a machine with no
        # working audio device (VMs, remote sessions, a stuck audio service)
        # opening it waits ~8 s per try - a clean Windows 10 took 24 s of
        # such waits before the first frame. Audio opens in the background.
        pygame.display.init()
        pygame.font.init()
        _trace("pygame.init")
        self.cfg = load_config()
        self.W, self.H = 560, 780          # logical coordinate space (larger)
        # Set the window icon BEFORE creating the window so the taskbar picks
        # it up. Use a PNG (pygame loads PNG reliably; ICO support is patchy).
        try:
            for cand in ("icon_64.png", "icon_256.png", "icon_512.png", "icon.ico"):
                p = resource_path(cand)
                if os.path.exists(p):
                    surf = pygame.image.load(p)
                    pygame.display.set_icon(surf)
                    break
        except Exception:
            pass
        # Window size follows the display's scaling (125%/150% screens used
        # to get a small window) and always fits the work area (a 768-px
        # laptop used to cut the bottom off).
        self.view_scale, pos = window_geometry(self.W, self.H)
        if pos is not None:
            os.environ.pop("SDL_VIDEO_CENTERED", None)
            os.environ["SDL_VIDEO_WINDOW_POS"] = "%d,%d" % pos
        self.win_w = round(self.W * self.view_scale)
        self.win_h = round(self.H * self.view_scale)
        # drawing scale = exactly twice the window's pixels per logical unit,
        # so the final shrink is 2:1 (a 1.6:1 shrink at 125% made it soft)
        self._quality = start_quality(self.cfg)
        self.SS = self._quality * self.win_w / self.W
        self.window = pygame.display.set_mode((self.win_w, self.win_h))
        # paint the background at once: the window never shows black
        # while the rest of startup finishes
        self.window.fill(BG)
        pygame.display.flip()
        _trace("window shown")
        self.hotkeys = AccessibilityHotkeys()
        self.hotkeys.suppress()          # the new window has the focus
        # Load a high-res icon surface for the About screen.
        self.about_icon = None
        try:
            for cand in ("icon_256.png", "icon_512.png", "icon_64.png"):
                p = resource_path(cand)
                if os.path.exists(p):
                    self.about_icon = pygame.image.load(p).convert_alpha()
                    break
        except Exception:
            self.about_icon = None
        # Load the owner's circular profile avatar (shown next to "opened by").
        self.avatar = None
        try:
            ap = resource_path("avatar.png")
            if os.path.exists(ap):
                self.avatar = pygame.image.load(ap).convert_alpha()
        except Exception:
            self.avatar = None
        # We render into a surface SS times larger, using a scaling draw wrapper,
        # then smooth-downscale to the window for crisp anti-aliased output.
        self._render_surf = pygame.Surface((round(self._quality * self.win_w),
                                            round(self._quality * self.win_h))).convert_alpha()
        self.screen = ScaledScreen(self._render_surf, self.SS)
        self._frame_times = []
        self._stall_times = []
        pygame.display.set_caption("2049")
        self.clock = pygame.time.Clock()
        _trace("images + render surface")
        self._init_sound()
        _trace("sound")
        self._load_fonts()
        _trace("fonts")
        self.state = "game"
        self.board = None
        self.history = []
        self.won = False; self.keep_going = False
        self.anim_tiles = []; self.anim_time = 0.0; self.anim_dur = 0.11
        self.animating = False; self.pending_spawn = None
        self.pop_tiles = {}; self.pending_merges = []
        self.flash = None
        self.capturing_action = None   # preferences: action awaiting a key press
        self.cheat_dirty = False       # unsaved cheat changes in this session
        self.confessing = False        # showing the confession dialog
        self.praising = False          # showing the praise dialog (quit cheating)
        self._profiles_snapshot = None # on-disk profiles when entering prefs
        self.toast = None              # (text, timer) transient message
        self.update_available = None   # newer version string if found online
        self.update_download_url = None  # direct .exe download link if available
        self._confirm = None           # (question, action) pending confirmation
        # --- the brain -------------------------------------------------
        self.analyst = Analyst()       # analyses on a worker thread
        self.coach = brain.Coach()     # turns analyses into tips
        self._phrase_seed = random.randrange(1 << 16)   # where each wording round starts
        self._board_tag = 0            # bumps on every board change
        self._coach_tag = 0            # last tag the coach has seen
        self._pending_coach = {}       # tag -> what happened (for the coach)
        self._pending_move = None
        self._analysis = None          # analysis of the CURRENT board
        self._tip = None               # tip on screen (brain.Tip)
        self._tip_told = None          # the last tip the coach heard was really seen
        self._tip_since = 0.0
        self._fx = []                  # short effects on screen (see _tip_started)
        self._tip_drawn = None         # the tip the card shows (its entrance runs from _tip_in_t0)
        self._tip_in_t0 = 0.0
        self._tip_anim_len = 0.0
        self._tip_cells = []           # the tiles that tip is about (a frame around them)
        self._tip_out = None           # (tip, start) - a card fading out
        self._armed_clean = None       # (tag, cell) - removed on next move
        self._live_target = None       # the live-record assist, until made
        self._move_no = 0
        self._records = {}             # what this game broke (the game-over strip says it)
        self.pilot = pilotmod.Pilot()  # plays by itself / carries out a task
        self.pilot_used_this_game = False
        self._pilot_ready_at = 0.0     # the pilot's next move: not before this
        self._pilot_back = "game"      # where the pilot settings screen returns to
        self._task_src = self._task_dst = None     # the task window: from / to (cells)
        self._task_drag = None         # (cell, pos) while a tile is dragged
        self._task_corner = False      # "make this my preferred corner"
        self._veil = None
        self._game_dirty = False
        self._game_saved_at = 0.0
        self._cfg_dirty = False
        self._cfg_saved_at = 0.0
        self._score_pops = []          # (gain, start time) for the "+N" float
        self.overlay_buttons = {}
        self.update_status = "checking"
        self._start_update_check()
        # "always continue the saved game" (on unless the player turned it off)
        if not (self.cfg.get("resume_game", True) and self._restore_game()):
            self.new_game()
        self._maybe_invite()               # the game just opened: a quiet moment
        _trace("game ready")

    def _find_font_files(self):
        """Rubik (the browser version's face too) for text; DejaVu stays as
        the fallback for the few glyphs Rubik lacks (arrows, check mark)."""
        def first(*names):
            for cand in names:
                p = resource_path(cand)
                if os.path.exists(p):
                    return p
            return None
        return {"bold": first("Rubik-Bold.ttf"), "medium": first("Rubik-Medium.ttf"),
                "fb_bold": first("DejaVuSans-Bold.ttf"), "fb": first("DejaVuSans.ttf")}

    def _mk(self, sz, bold=False):
        ff = getattr(self, "_font_files", {}) or {}
        main = ff.get("bold") if bold else ff.get("medium")
        fb = ff.get("fb_bold") if bold else ff.get("fb")
        try:
            if main and fb:
                return MixedFont(pygame.font.Font(main, sz), pygame.font.Font(fb, sz))
            if fb:
                return pygame.font.Font(fb, sz)
        except Exception:
            pass
        for name in ("arialhebrew","arial","segoeui","dejavusans"):
            try:
                return pygame.font.SysFont(name, sz, bold=bold)
            except Exception:
                continue
        return pygame.font.SysFont(None, sz, bold=bold)
    def _init_sound(self):
        """Tones are synthesised in plain Python, lazily on first use - the
        old numpy version pulled ~20 MB into the exe, and a one-file exe
        unpacks (and Defender scans) all of it on every launch."""
        self.sounds = {}
        self._merge_tones = {}
        self.sound_ok = False          # becomes True once audio is open

        def has_audio_device():
            # pygame holds Python's lock while SDL waits for a missing audio
            # device (~8 s), freezing even the main thread - so ask Windows
            # first, instantly, whether there is any output device at all
            if sys.platform != "win32":
                return True
            try:
                import ctypes
                return ctypes.windll.winmm.waveOutGetNumDevs() > 0
            except Exception:
                return True

        def open_audio():
            # one try, off the main thread: if there is no audio device the
            # game simply stays silent instead of waiting for it
            if not has_audio_device():
                _trace("audio unavailable (no output device)")
                return
            try:
                pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=512)
                info = pygame.mixer.get_init()
                if info and info[1] == -16:
                    self._sr, self._channels = info[0], info[2]
                    self.sound_ok = True
            except Exception:
                self.sound_ok = False
            _trace("audio %s" % ("ready" if self.sound_ok else "unavailable"))

        self._audio_thread = threading.Thread(target=open_audio, name="2049-audio",
                                              daemon=True)
        self._audio_thread.start()

    def _tone(self, freqs, ms, vol=0.35):
        """A soft sine chord: short attack, smooth decay (no clicks)."""
        import array
        sr = self._sr
        n = int(sr * ms / 1000.0)
        dur = ms / 1000.0
        a = max(1, int(n * 0.05))
        two_pi = 2 * math.pi
        k = len(freqs)
        out = array.array("h")
        for i in range(n):
            t = i * dur / n
            w = 0.0
            for f in freqs:
                w += math.sin(f * two_pi * t)
            env = (i / (a - 1) if a > 1 else 1.0) if i < a else 1.0
            env *= (1 - i / (n - 1)) ** 1.2 if n > 1 else 1.0
            v = int(w / k * env * vol * 32767)
            out.append(v)
            if self._channels == 2:
                out.append(v)
        return pygame.mixer.Sound(buffer=out.tobytes())

    _TONE_SPECS = {"merge": ([523, 659], 90, 0.35), "spawn": ([392], 55, 0.22),
                   "win": ([523, 659, 784], 300, 0.4),
                   # a new biggest tile: a brighter chord for each step up
                   "cele0": ([784, 988], 110, 0.22), "cele1": ([659, 784], 140, 0.28),
                   "cele2": ([523, 659, 784], 180, 0.3), "cele3": ([523, 659, 784, 1047], 260, 0.33),
                   "cele4": ([392, 523, 659, 784, 1047], 340, 0.36)}
    # merge pitch rises with the tile made: 4 is the lowest note, each
    # doubling climbs the C-major scale, so chained merges sound melodic
    _SCALE = [261.63, 293.66, 329.63, 349.23, 392.00, 440.00, 493.88,
              523.25, 587.33, 659.25, 698.46, 783.99, 880.00, 987.77,
              1046.50, 1174.66, 1318.51]

    def _sound(self, name):
        if not self.sound_ok:
            return None
        s = self.sounds.get(name)
        if s is None and name in self._TONE_SPECS:
            try:
                s = self.sounds[name] = self._tone(*self._TONE_SPECS[name])
            except Exception:
                return None
        return s

    def _merge_sound(self, value):
        if not self.sound_ok:
            return None
        s = self._merge_tones.get(value)
        if s is None:
            idx = max(0, value.bit_length() - 3)          # 4 -> 0, 8 -> 1 ...
            if idx >= len(self._SCALE):
                return self._sound("merge")
            base = self._SCALE[idx]
            try:
                s = self._merge_tones[value] = self._tone([base, base * 1.5], 95, 0.34)
            except Exception:
                return None
        return s

    def play_sound(self, name):
        if not self.cfg.get("sound", True):
            return
        s = self._sound(name)
        if s:
            try: s.play()
            except Exception: pass

    def play_merge(self, value):
        """Play the merge tone pitched to the resulting tile value."""
        if not self.cfg.get("sound", True):
            return
        s = self._merge_sound(value) or self._sound("merge")
        if s:
            try: s.play()
            except Exception: pass

    def _load_fonts(self):
        self._font_files = self._find_font_files()
        s = self.SS
        self.f_title=self._mk(round(48*s),True); self.f_big=self._mk(round(30*s),True)
        self.f_med=self._mk(round(24*s),True); self.f_small=self._mk(round(19*s),True)
        self.f_tiny=self._mk(round(15*s)); self._tile_fonts={}

    def shape(self, text):
        return shape_text(text)

    def _sync_lang(self):
        global _CURRENT_LANG
        _CURRENT_LANG = self.cfg["language"]
    def tile_font(self, cell, digits):
        key=(int(cell),digits)
        if key not in self._tile_fonts:
            base = cell*0.42
            if digits>=6: base = cell*0.20
            elif digits==5: base = cell*0.245   # 16384+ used to overflow
            elif digits==4: base = cell*0.30
            elif digits==3: base = cell*0.36
            # render at SS resolution; blit position is in logical space
            self._tile_fonts[key]=self._mk(int(base*self.SS),True)
        return self._tile_fonts[key]

    def L(self, key):
        return STRINGS[self.cfg["language"]][key]
    def is_rtl(self):
        return self.cfg["language"]=="he"
    def profile(self):
        return self.cfg["profiles"][self.cfg["active_profile"] % len(self.cfg["profiles"])]
    def mode_name(self):
        idx = self.cfg["active_profile"] % len(self.cfg["profiles"])
        names = self.L("mode_names")
        return names[idx] if idx < len(names) else f"Mode {idx+1}"
    def key_for_action(self, a):
        v = self.profile()["map"].get(a)
        return v if isinstance(v, int) else None
    def taps_for_key(self, kc):
        return [a for a,code in self.profile()["map"].items()
                if a in TAP_ACTIONS and code==kc and kc is not None]

    # ------------------------------------------------------------------
    #  Game flow
    # ------------------------------------------------------------------
    def new_game(self):
        self._finish_now()
        self.board = Board(self.cfg["grid_size"])
        s1 = self.board.spawn(); s2 = self.board.spawn()
        self.history = []; self.won = False; self.keep_going = False
        self.anim_tiles = []; self.animating = False; self.pending_spawn = None
        self.pop_tiles = {}
        self.cheat_used_this_game = False   # fresh game, clean slate
        self.pilot.stop(None)
        self.pilot_used_this_game = False
        self._armed_clean = None
        self._live_target = None
        self._move_no = 0
        self._records = {}
        if s1: self.pop_tiles[(s1[0],s1[1])] = 1.0
        if s2: self.pop_tiles[(s2[0],s2[1])] = 1.0
        self._board_changed("new")
        self._save_game(force=True)
        self._maybe_invite()               # a fresh board: a quiet moment

    # The pilot, for a player who never turned it on: once this much play
    # (seconds, see _count_play) is behind the player, a window tells what it is and
    # where its switch is - at a quiet moment only (the game just opened, a
    # new board). "Not now": once more an hour of play later, then never.
    INVITE_AFTER = (15 * 60, 75 * 60)
    _play_t = None                 # when the player last moved (monotonic)
    _glow_pilot_until = 0.0        # the settings' pilot row lit up until then

    def _count_play(self):
        """Time at play: from move to move, a long pause (thinking, or away
        from the computer) counts 20 seconds at most."""
        now = time.monotonic()
        last, self._play_t = self._play_t, now
        if last is not None:
            self.cfg["play_secs"] = self.cfg.get("play_secs", 0) + min(now - last, 20.0)

    def _maybe_invite(self):
        c = self.cfg
        n = c.get("pilot_invites", 0)
        if (c.get("pilot_on", False) or c.get("pilot_warned", False)
                or n >= len(self.INVITE_AFTER) or c.get("play_secs", 0) < self.INVITE_AFTER[n]
                or self.state != "game" or self._confirm is not None
                or self.pilot.running or self._link_flying):
            return
        c["pilot_invites"] = n + 1                # counted once shown, whatever the answer
        save_config(c)
        self.cfm_yes = self.cfm_no = None         # the buttons are laid out when it is drawn
        self._confirm = (self.L("pilot_invite_q"), "pilot_invite", self.L("pilot_invite_body"))

    def _restore_game(self):
        """Pick up the game that was on screen when the app last closed."""
        st = load_game_state()
        try:
            n = st["size"]
            grid = st["grid"]
            ok = (n == self.cfg["grid_size"] and len(grid) == n
                  and all(len(row) == n for row in grid)
                  and all(isinstance(v, int) and v >= 0 and (v & (v - 1)) == 0
                          for row in grid for v in row))
            if not ok:
                return False
            b = Board(n)
            b.grid = [list(row) for row in grid]
            b.score = int(st.get("score", 0))
            if not b.can_move() or b.max_tile() == 0:
                return False
        except Exception:
            return False
        self.board = b
        self.history = []
        self.won = bool(st.get("won", False))
        self.keep_going = bool(st.get("keep_going", False))
        self.cheat_used_this_game = bool(st.get("cheat_used", False))
        self.pilot_used_this_game = bool(st.get("pilot_used", False))
        self._move_no = int(st.get("moves", 0))
        rec = st.get("records")
        self._records = {k: v for k, v in rec.items() if k in ("score", "tile") and isinstance(v, int)} \
            if isinstance(rec, dict) else {}
        self._armed_clean = None
        self._live_target = None
        self._board_changed("new")
        return True

    def _game_state(self):
        st = getattr(self, "_game_stash", None)
        if self.state == "puzzle" and st:         # a puzzle is never the saved game
            b = st["board"]
            if b is None or not b.can_move():
                return None
            return {"version": 1, "size": b.size, "grid": [row[:] for row in b.grid],
                    "score": b.score, "won": st["won"], "keep_going": st["keep_going"],
                    "cheat_used": st["cheat_used_this_game"], "moves": st["_move_no"],
                    "pilot_used": st.get("pilot_used_this_game", False),
                    "records": dict(st.get("_records") or {})}
        if self.board is None or not self.board.can_move():
            return None                       # a finished game is not resumed
        return {"version": 1, "size": self.board.size,
                "grid": [row[:] for row in self.board.grid],
                "score": self.board.score, "won": self.won,
                "keep_going": self.keep_going,
                "cheat_used": self.cheat_used_this_game,
                "pilot_used": self.pilot_used_this_game,
                "moves": self._move_no, "records": dict(self._records)}

    def _save_game(self, force=False):
        """Mark the game for saving; the actual write happens at rest
        (see _flush_saves) unless forced."""
        self._game_dirty = True
        if force:
            save_game_state(self._game_state())
            self._game_dirty = False
            self._game_saved_at = time.monotonic()

    def best_score(self):
        """The saved best of the board being played."""
        return self.cfg["highscores"].get(str(self.board.size), 0)

    def _counts_for_best(self):
        """A game "counts" for the saved best if it was cheat-free, OR the
        player explicitly enabled "count cheats in best"."""
        cheating = getattr(self, "cheat_used_this_game", False) or self._active_cheat_on()
        if getattr(self, "pilot_used_this_game", False) and not self.cfg.get("pilot_in_best", False):
            return False                    # the pilot played here (its own switch)
        return not cheating or self.cfg.get("count_cheats_in_best", False)

    def best_tile(self):
        """The biggest tile ever made (and counted) on this board size."""
        return self.cfg.get("best_tiles", {}).get(str(self.board.size), 0)

    def update_highscore(self):
        # Otherwise the best still rises on screen (see draw) but is never
        # written to disk.
        if not self._counts_for_best():
            return
        top = self.board.max_tile()
        if top > self.best_tile():
            if top >= 256:                      # a first 256 and up is worth a line at the end
                self._records["tile"] = top
            self.cfg.setdefault("best_tiles", {})[str(self.board.size)] = top
            self._cfg_dirty = True
        if self.board.score > self.best_score():
            if self.best_score() > 0:           # the very first game is no record
                self._records["score"] = self.board.score
            # written when the board is at rest (and on quit) - a safe write
            # on every record-breaking move used to cost a frame mid-slide
            self.cfg["highscores"][str(self.board.size)] = self.board.score
            self._cfg_dirty = True

    def _flush_saves(self, force=False):
        """Persist best score / current game - only while nothing moves
        (or when forced), at most every 2 seconds."""
        if not force and (self.animating or self.pop_tiles):
            return
        now = time.monotonic()
        if getattr(self, "_cfg_dirty", False) and (force or now - self._cfg_saved_at > 2.0):
            save_config(self.cfg, background=not force)
            self._cfg_dirty = False
            self._cfg_saved_at = now
        if self._game_dirty and (force or now - self._game_saved_at > 2.0):
            save_game_state(self._game_state(), background=not force)
            self._game_dirty = False
            self._game_saved_at = now

    def held_spawn_params(self):
        """Hold-assists read at the moment of the move. Returns
        (force_value, prefer_far, smart)."""
        pressed = pygame.key.get_pressed()
        def held(action):
            k = self.key_for_action(action)
            try:
                return bool(k) and bool(pressed[k])
            except (IndexError, TypeError):
                return False
        fv = None
        if held("force_2"): fv = 2
        if held("force_4"): fv = 4
        pe = held("spawn_corner")
        smart = held("smart_spawn")
        if fv is not None or pe or smart:
            self.cheat_used_this_game = True   # taint the score
        return fv, pe, smart

    def roll_evil(self):
        """Rolled once per spawn: does the difficulty make THIS spawn evil?"""
        p = DIFFICULTY_EVIL_P.get(self.cfg.get("difficulty", "normal"), 0)
        return p > 0 and random.random() < p

    def _finish_now(self):
        """Settle a sliding move immediately. Called when the next key comes
        in mid-slide, so fast players never lose a move (they used to)."""
        if getattr(self, "animating", False):
            self.anim_time = self.anim_dur
            self.finish_move()

    def handle_move(self, direction, by_pilot=False):
        if self.state == "puzzle":
            return self._puzzle_move(direction)
        if self.state != "game":
            if _TRACE_INPUT: _trace("move %s ignored: %s screen" % (direction, self.state))
            return
        self._finish_now()
        if self.won and not self.keep_going:
            if _TRACE_INPUT: _trace("move %s ignored: win screen" % direction)
            return
        probe = self.board.clone()
        changed, orig_anims, _ = probe.move(direction)
        if _TRACE_INPUT: _trace("move %s %s" % (direction, "moved" if changed else "blocked"))
        if not changed: return
        if by_pilot:
            self.pilot_used_this_game = True
        else:
            self._count_play()
        prev = self.board.clone()
        cheated = False
        ghost = None
        # an armed 'clear stuck tile' happens INSIDE this move: the tile
        # slides with everyone else and disappears as if it merged
        target = self._armed_target()
        self._armed_clean = None
        if target is not None:
            r, c = target
            dest = next((a["to"] for a in orig_anims if a["from"] == (r, c)),
                        (r, c))
            ghost = {"from": (r, c), "to": dest, "value": self.board.grid[r][c],
                     "merged": False, "new_value": 0, "ghost": True}
            self.board.grid[r][c] = 0
            self.cheat_used_this_game = True
            cheated = True
        changed, anims, merges = self.board.move(direction)
        if ghost is not None:
            anims.insert(0, ghost)
        self.history.append(prev)
        if len(self.history)>40: self.history.pop(0)
        self.anim_tiles = anims; self.anim_time = 0.0; self.animating = True
        self.pending_merges = merges
        fv, pe, smart = self.held_spawn_params()
        cheated = cheated or fv is not None or pe or smart
        at = None
        if smart:
            at, fv = self._smart_spawn_choice(fv, pe)
        elif self._live_target and self.board.max_tile() < self._live_target:
            at = self._far_cell()        # the live record: nothing lands on the chain
        self.pending_spawn = (fv, pe, at)
        n = self.board.size
        moved = {}
        for a in anims:
            if a.get("ghost"):
                continue
            fr, to = a["from"], a["to"]
            moved[fr[0] * n + fr[1]] = (to[0] * n + to[1], a["merged"])
        self._pending_move = (brain.NAME_TO_DIR[direction], moved, cheated or by_pilot)

    def _far_cell(self):
        """During a live record: an empty cell as far as can be from the
        biggest tile, so a new tile never blocks the run of merges (measured:
        a player who sees the run then reaches the target ~98%, ~93% with
        luck). Tiles keep landing in the open, so nothing looks odd."""
        g, n = self.board.grid, self.board.size
        br, bc = max(((r, c) for r in range(n) for c in range(n)),
                     key=lambda rc: g[rc[0]][rc[1]])
        cells = self.board.empty_cells()
        if not cells:
            return None
        far = max(abs(r - br) + abs(c - bc) for r, c in cells)
        return random.choice([(r, c) for r, c in cells
                              if abs(r - br) + abs(c - bc) == far])

    def _smart_spawn_choice(self, fv, prefer_far):
        """Where and what the 'exactly what you need' tile should be: with
        the C engine (desktop, 4x4) a deep search, else the brain's.
        Measured, held all game (3.12.2026): 1024 in 80% of games with the
        engine, 50% with the brain, 4% without the assist."""
        n = self.board.size
        cells = self.board.empty_cells()
        if prefer_far:
            cells = self.board.far_cells(cells) or cells
        if not cells:
            return None, fv
        idx = [r * n + c for r, c in cells]
        pick = None
        eng = engine_for(self.board.grid)
        if eng is not None:
            try:
                got = eng.best_spawn(self.board.grid, idx,
                                     (fv,) if fv else (2, 4))
                if got is not None:
                    pick = (got[0], got[1].bit_length() - 1)
            except Exception:
                pick = None
        if pick is None:
            ranks = (fv.bit_length() - 1,) if fv else (1, 2)
            try:
                pick = brain.best_spawn(self.board.ranks(), n, ranks,
                                        cells=idx)
            except Exception:
                pick = None
        if pick is None:
            return None, fv
        i, rank = pick
        return divmod(i, n), 1 << rank

    def finish_move(self):
        self.animating = False; self.anim_tiles = []
        merges = self.pending_merges
        merged_any = bool(merges)
        highest_merge = 0
        for entry in merges:
            r, c = entry[0], entry[1]
            self.pop_tiles[(r, c)] = 1.0
            if len(entry) > 2:
                highest_merge = max(highest_merge, entry[2])
        self.pending_merges = []
        if self.state == "puzzle":            # no best, no save; a new tile only 'like the game'
            if self.pending_spawn is not None:
                fv, _, at = self.pending_spawn
                s = self.board.spawn(force_value=fv, at=at)
                if s: self.pop_tiles[(s[0], s[1])] = 1.0
            self.pending_spawn = None
            if merged_any: self.play_merge(highest_merge)
            else: self.play_sound("spawn")
            self._puzzle_check()
            return
        if self.pending_spawn is not None:
            fv, pe, at = self.pending_spawn
            s = self.board.spawn(force_value=fv, prefer_far=pe, at=at,
                                 pick_value=self.cfg.get("difficulty") == "impossible",
                                 evil=(at is None and self.roll_evil()))
            if s: self.pop_tiles[(s[0],s[1])] = 1.0
            self.pending_spawn = None
        self.update_highscore()
        gain = sum(e[2] for e in merges if len(e) > 2)
        if gain:
            # one "+N" at a time: fast moves (the pilot) piled them up over
            # the box's label. A gain soon after the last one joins it.
            now = time.monotonic()
            last = self._score_pops[-1] if self._score_pops else None
            if last and now - last[1] < self.SCORE_POP_JOIN:
                self._score_pops[-1] = (last[0] + gain, last[1])
            else:
                self._score_pops = [(gain, now)]
        if merged_any:
            # pitch rises with the value created -> chained merges = rising scale
            self.play_merge(highest_merge)
        else:
            self.play_sound("spawn")
        if not self.won and self.board.max_tile()>=2048:
            self.won = True
            self.play_sound("win")
            if self.cfg.get("infinite", True):
                self.keep_going = True  # auto-continue in infinite mode
        self._move_no += 1
        pm = getattr(self, "_pending_move", None)
        self._pending_move = None
        self._board_changed(("move",) + pm if pm else "resync")
        self._save_game()

    # ------------------------------------------------------------------
    #  The brain: analyses run on a worker thread, in order; the coach
    #  consumes them in order (it tracks tiles from move to move); the tip
    #  on screen always belongs to the CURRENT board, never a stale one.
    # ------------------------------------------------------------------
    def _board_changed(self, how):
        """Every board change gets a new tag and an analysis job.
        how: "new" | "resync" | ("move", dir, moved, cheated)."""
        self._board_tag += 1
        self._analysis = None
        if how == "new":
            self._tip = None
            self._fx = []
        if not self.cfg.get("show_tips", True):
            # tips off: no analysis after every move (CPU, battery); the
            # assists that need one make it on the spot (_analysis_now)
            self._pending_coach.clear()
            return
        if how != "new" and (self.pilot.running or self._link_flying):
            # the pilot flies: no tip is shown, so no analysis after each of
            # its moves - on a weak computer that thinking fought the pilot
            # and the window for one core (measured: frames up to 1.5 s).
            # One analysis when it lands catches the coach up (_pilot_step).
            self._pending_coach.clear()
            self._coach_behind = True
            return
        self._coach_behind = False
        self._pending_coach[self._board_tag] = how
        self.analyst.submit(self._board_tag, self.board.grid)

    def _poll_brain(self):
        for tag, a in self.analyst.results():
            how = self._pending_coach.pop(tag, None)
            # boards superseded by a burst of fast moves were never analysed
            skipped = sorted(t for t in self._pending_coach if t < tag)
            news = any(self._pending_coach[t] == "new" for t in skipped)
            burst = [(t, self._pending_coach[t]) for t in skipped] + [(tag, how)]
            for t in skipped:
                del self._pending_coach[t]
            if a is None or how is None:
                continue
            if how == "new" or news:
                # 'your first 2048' vs 'again': the best before this game
                bt = self.best_tile()
                self.coach.best_ever = bt.bit_length() - 1 if bt else 0
                # 'a new best score': once a game, only past a real best that
                # this game is not itself (a resumed record game)
                best = self.best_score()
                self._best_to_beat = best if best > self.board.score else 0
                self.coach.new_game(a)
            elif burst and burst[0][0] == self._coach_tag + 1 and \
                    all(isinstance(h, tuple) for _, h in burst):
                # one move, or a burst too fast to analyse move by move: the
                # tiles are followed through every move of it
                moved, dirs, cheated = burst[0][1][2], [], False
                for i, (_, h) in enumerate(burst):
                    if i:
                        moved = brain.compose_moves(moved, h[2])
                    dirs.append(h[1])
                    cheated = cheated or h[3]
                counts = self._counts_for_best()
                if not counts:
                    self.coach.best_ever = None     # no 'first ever' in this game
                beat = getattr(self, "_best_to_beat", 0)
                record_score = bool(counts and beat and self.board.score > beat)
                if record_score:
                    self._best_to_beat = 0          # said once
                self.coach.on_move(dirs[-1], moved, a, cheated,
                                   steps=len(burst), dirs=dirs,
                                   record_score=record_score)
            else:
                self.coach.resync(a)      # an assist / undo in between
            self._coach_tag = tag
            if tag == self._board_tag:
                self._analysis = a
                tip = self.coach.current
                if tip is not self._tip and not self._keep_tip(tip, a):
                    self._tip = tip
                    self._tip_since = time.monotonic()
            elif self.coach.current is not None and self.coach.current is not self._tip \
                    and (self.coach.current.kind in ("info", "praise") or
                         self.coach.current.key in ("tip_corner_lost", "tip_corner_made",
                                                   "tip_corner_back")) \
                    and not self._keep_tip(self.coach.current, a):
                # the board already moved on (fast play): a general tip, praise,
                # or a word about a move just made ("it left its corner") is not
                # about this exact board - it may show; a warning or a tip about
                # a tile waits for a board that holds still
                self._tip = self.coach.current
                self._tip_since = time.monotonic()

    def _analysis_now(self):
        """The current board's analysis - computed right here if the worker
        has not delivered it yet (assists must act on the board as it is)."""
        a = self._analysis
        if a is None or a.b != self.board.ranks():
            a = brain.Analysis.of_grid(self.board.grid)
        return a

    def _armed_target(self):
        """The cell an armed 'clear stuck tile' will remove on this move."""
        armed = self._armed_clean
        if armed is None:
            return None
        tag, cell = armed
        if tag == self._board_tag:
            return cell
        p = self._analysis_now().problem          # board changed: re-pick
        return None if p is None else divmod(p, self.board.size)

    TIP_MIN_SECS = 3.5      # long enough to read a sentence, whatever the pace

    def _keep_tip(self, new, a):
        """Keep the tip on screen although the coach moved on? A tip stays
        readable - TIP_MIN_SECS at least - while it is still true on this
        board, unless a more urgent one comes. Measured 20.11: without this,
        fast play showed most tips for under 1.5 s (median 0.8 s)."""
        old = self._tip
        if old is None or time.monotonic() - self._tip_since >= self.TIP_MIN_SECS:
            return False
        if new is not None and new.prio > old.prio:
            return False
        return self.coach.still_true(old, a)

    def _tick_tip(self):
        if self._tip is not None:
            if time.monotonic() - self._tip_since > self._tip.max_secs:
                self.coach.dismiss()
                self._tip = None
        # a tip held for reading has had its time: show what the coach says now
        cur = self.coach.current
        if cur is not self._tip and self._analysis is not None and \
                (self._tip is None or time.monotonic() - self._tip_since >= self.TIP_MIN_SECS):
            if cur is None or self.coach.is_valid(cur, self._analysis):
                self._tip = cur
                self._tip_since = time.monotonic()

    def tip_text(self, tip):
        L = self.L
        p = tip.params
        fmt = {}
        if "dir" in p:
            fmt["dir"] = DIR_ARROWS[brain.DIR_NAMES[p["dir"]]]
        if "bad" in p:
            fmt["bad"] = " ".join(DIR_ARROWS[brain.DIR_NAMES[d]] for d in p["bad"])
        if "value" in p:
            fmt["value"] = str(p["value"])
        if "big" in p:
            fmt["big"] = str(p["big"])
        if "place" in p:
            fmt["place"] = L("places").get(p["place"], "")
        if "moves" in p:
            fmt["moves"] = str(p["moves"])
        if "prev" in p:
            fmt["prev"] = str(p["prev"])
        try:
            return tip_phrase(STRINGS[self.cfg["language"]], tip.key, p,
                              self._phrase_seed).format(**fmt)
        except Exception:
            return ""

    # ------------------------------------------------------------------
    #  Tap assists. No toast ever: a message on screen would give the
    #  cheat away. A tiny dot in the corner tells the player it took.
    # ------------------------------------------------------------------
    def _signal(self, ok):
        self.flash = (14, (143, 122, 102) if ok else (214, 148, 120))

    def do_tap_action(self, action):
        self._finish_now()
        if action in LIVE_ACTIONS:
            self.live_record(self.live_target_of(action))
            return
        if action == "undo":
            if self.history:
                self.board = self.history.pop(); self.pop_tiles = {}
                self.cheat_used_this_game = True   # undo used -> taint
                self._armed_clean = None
                self._move_no = max(0, self._move_no - 1)
                self._board_changed("resync")      # never praise/warn for it
                self._save_game()
                self._signal(True)
            else:
                self._signal(False)
            return
        if action == "clean_stuck":
            a = self._analysis_now()
            p = a.problem
            if p is None:
                self._armed_clean = None
                self._signal(False)
                return
            cell = divmod(p, self.board.size)
            if not self.board.can_move():
                # no move left to hide it in: rescue the board right away
                self.history.append(self.board.clone())
                self.board.grid[cell[0]][cell[1]] = 0
                self.cheat_used_this_game = True
                self.update_highscore()
                self._board_changed("resync")
                self._save_game()
            else:
                self._armed_clean = (self._board_tag, cell)
            self._signal(True)

    def board_geometry(self):
        n = self.board.size
        margin = 24
        board_px = self.W - 2*margin      # full-width board with equal margins
        by = 168                          # below the two header rows
        gap = 12
        cell = int((board_px - gap*(n+1))/n)
        # recompute board_px so cells+gaps fit exactly (avoids right-edge sliver)
        board_px = cell*n + gap*(n+1)
        bx = (self.W - board_px)//2
        return bx, by, board_px, gap, cell
    def cell_rect(self, r, c):
        bx, by, _, gap, cell = self.board_geometry()
        return int(bx+gap+c*(cell+gap)), int(by+gap+r*(cell+gap)), cell

    def _tile_glow(self, value, ic):
        """The soft halo: golden for 128..2048 as in the classic game, then in
        the tile's own colour (cached per value and size: blurred once, then
        just blitted)."""
        kc = tile_glow(value)
        if kc is None or ic < 8:
            return None
        k, gc = kc
        cache = self.__dict__.setdefault("_glow_cache", {})
        key = (value, ic)
        if key not in cache:
            m = max(4, int(ic * 0.16))
            S = self.SS
            size = int(round((ic + 2 * m) * S))
            surf = pygame.Surface((size, size), pygame.SRCALPHA)
            # transparent pixels carry the glow's own colour: blurring then
            # never drags in black (that made a muddy brown frame)
            surf.fill(gc + (0,))
            pygame.draw.rect(surf, gc + (int(255 * k * 0.55),),
                             (int(m * S // 2), int(m * S // 2),
                              int(size - m * S), int(size - m * S)),
                             border_radius=int(12 * S))
            small = pygame.transform.smoothscale(surf, (max(1, size // 6), max(1, size // 6)))
            surf = pygame.transform.smoothscale(small, (size, size))
            cache[key] = (surf, m)
        return cache[key]

    def draw_tile(self, value, x, y, cell, scale=1.0):
        base_cell = cell
        if scale != 1.0:
            new = cell*scale; off = (cell-new)/2
            x, y, cell = x+off, y+off, new
        # integer coords = crisp edges (no sub-pixel shimmer)
        ix, iy, ic = round(x), round(y), round(cell)
        glow = self._tile_glow(value, ic)
        if glow is not None:
            g, m = glow
            self.screen.surf.blit(g, (round((ix - m) * self.SS), round((iy - m) * self.SS)))
        self.screen.rect(tile_color(value),
                         (ix, iy, ic, ic), border_radius=8)
        if value:
            f = self.tile_font(base_cell, len(str(value)))
            t = f.render(str(value), True, tile_text_color(value))
            self.screen.blit(t, t.get_rect(center=(ix+ic//2, iy+ic//2)))

    def draw_game(self):
        self._sync_lang(); self.screen.fill(BG); L = self.L
        M = 24  # margin

        # --- Title (left) ---
        title = self.f_title.render("2049", True, TEXT_DARK)
        self.screen.blit(title, (M, 20))

        # --- Score + Best boxes (right side, right-aligned to margin) ---
        box_w, box_h, box_gap = 118, 56, 10
        best_x = self.W - M - box_w
        score_x = best_x - box_gap - box_w
        self._score_box(L("score"), self.board.score, score_x, 26, pops=True)
        # The BEST box shows the higher of the saved best and the current score,
        # so it rises during play like normal - but the saved value only
        # actually updates for clean (cheat-free) games (see update_highscore).
        shown_best = max(self.best_score(), self.board.score)
        self._score_box(L("best"), shown_best, best_x, 26)

        # --- Second row: settings (left) + 4x4 selector & refresh (right) ---
        sel_y = 100
        # refresh (new game) icon at far right
        self.refresh_box = pygame.Rect(self.W-M-42, sel_y, 42, 42)
        mp = None if self._behind else self._mouse_logical()
        hot = mp is not None and self.refresh_box.collidepoint(mp)
        self.screen.rect((172, 157, 143) if hot else BOARD_BG, self.refresh_box, border_radius=8)
        self._refresh_icon(self.refresh_box)
        # size selector box + arrows to the left of refresh
        self.sel_box = pygame.Rect(self.refresh_box.x-10-84, sel_y, 84, 42)
        self.screen.rect(BOARD_BG, self.sel_box, border_radius=8)
        st = self.f_small.render(f"{self.board.size}\u00d7{self.board.size}",
                                 True, TEXT_LIGHT)
        self.screen.blit(st, st.get_rect(center=(self.sel_box.centerx+9,
                                                 self.sel_box.centery)))
        self.sel_up = pygame.Rect(self.sel_box.x+6, sel_y+5, 18, 15)
        self.sel_down = pygame.Rect(self.sel_box.x+6, sel_y+22, 18, 15)
        self._tri(self.sel_up, "up")
        self._tri(self.sel_down, "down")

        # settings button (left)
        self.game_buttons = {}
        self.btn_settings = Button((M, sel_y, 104, 42), L("settings"), self.f_small)
        self.btn_settings.draw(self.screen)
        self.game_buttons["settings"] = self.btn_settings
        # puzzles, next to it (settings stays put: the VM update test clicks it there)
        pw = max(96, self.f_small.size(L("puzzles"))[0] / self.SS + 32)
        self.game_buttons["puzzles"] = Button((M + 104 + 10, sel_y, pw, 42), L("puzzles"),
                                              self.f_small, base=ACCENT, text_col=TEXT_LIGHT)
        self.game_buttons["puzzles"].draw(self.screen)
        # the pilot: a paper plane left of the board size - only when the
        # pilot is on at all (the settings can take it away)
        if self.cfg.get("pilot_on", False):
            self.pilot_box = pygame.Rect(self.sel_box.x - 10 - 42, sel_y, 42, 42)
            self._pilot_icon(self.pilot_box, self.pilot.running, hover=True)
        else:
            self.pilot_box = pygame.Rect(0, 0, 0, 0)          # nothing to click

        # --- Board ---
        self._draw_board_area()

        self.overlay_buttons = {}
        overlay = self._overlay_kind()
        if overlay == "won":
            self._overlay(L("you_win"), [("keep", L("keep_playing")),
                                         ("new", L("new_game"))])
        elif overlay == "over":
            self._over_strip()

        # --- Bottom row: functional icons (left) + tip (right) ---
        self._draw_bottom_bar()

        # --- the coach's tip (below the board) when tips are on ---
        tip = self._tip
        flying = self.pilot.running and overlay is None
        shown = tip if (tip is not None and self.cfg.get("show_tips", False)
                        and overlay is None and not flying
                        and not self._link_flying) else None
        if shown is not self._tip_drawn:
            old = self._tip_drawn
            self._tip_drawn = shown
            if shown is not None:
                self._tip_started(shown)
            else:
                self._tip_cells = []
                if old is not None and overlay is None and self.cfg.get("show_tips", False):
                    self._tip_out = (old, time.monotonic())     # it fades out
        self._draw_fx_board()
        if shown is not None:
            self._tip_out = None
            self._draw_tip_animated(shown)
            if tip is not self._tip_told:   # drawn: the player can read it now -
                self._tip_told = tip        # only that counts as said (Coach.shown)
                self.coach.shown(tip)
        elif flying:
            self._draw_pilot_chip()
        elif self._tip_out is not None:
            old, t0 = self._tip_out
            p = (time.monotonic() - t0) / self.FX_TIP_OUT
            if p < 1:
                self._with_alpha(self._tip_rect(old), 1 - p, lambda: self._draw_tip(old))
        self._draw_fx_top()
        self._pilot_hover()

        # in-game toast (settings confirmations etc. - never for assists)
        self._draw_toast()

        # the assists' only feedback: a 3-px dot in the window corner.
        # It stays lit while a 'clear stuck tile' waits for the next move.
        if self.flash:
            frames, col = self.flash
            self.screen.circle(col, (self.W-6, 6), 3)
            frames -= 1
            self.flash = (frames, col) if frames > 0 else None
        elif self._armed_clean is not None:
            self.screen.circle((143, 122, 102), (self.W-6, 6), 2)

        if self._confirm:                       # the pilot's invitation, over it all
            self._draw_confirm()

    def _overlay_kind(self):
        if self.animating:
            return None
        if self.won and not self.keep_going and not self.cfg["infinite"]:
            return "won"
        if not self.board.can_move():
            return "over"
        return None

    def _wrap(self, text, font, max_w):
        """Greedy word wrap in logical pixels (works for Hebrew too: the
        words keep their logical order, each line is shaped separately)."""
        words = text.split(" ")
        lines, cur = [], ""
        for w in words:
            cand = w if not cur else cur + " " + w
            if font.size(cand)[0] / self.SS <= max_w or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        # no lone word on the last line ('...נסה לבנות לידו' / '2' looked
        # broken): it takes one more word down with it, when that fits
        if len(lines) >= 2 and " " not in lines[-1]:
            prev = lines[-2].split(" ")
            moved = prev[-1] + " " + lines[-1]
            if len(prev) >= 3 and font.size(moved)[0] / self.SS <= max_w:
                lines[-2] = " ".join(prev[:-1])
                lines[-1] = moved
        return lines

    # (card, border, badge) per tone: gold for tips, green for praise, red
    # for warnings - soft cards in the classic palette, a clear badge
    TIP_TONES = {
        "gold":   ((251, 241, 212), (228, 188, 84), (209, 158, 26)),
        "praise": ((227, 243, 228), (128, 194, 124), (60, 152, 74)),
        "warn":   ((251, 228, 222), (228, 124, 104), (206, 72, 54)),
    }

    @staticmethod
    def tip_tone(tip):
        """gold: a general tip or a chance ("you can get it back now");
        praise: green; anything that went wrong or is dangerous: red."""
        if tip.kind == "praise":
            return "praise"
        if tip.kind == "info" or tip.key == "tip_corner_goal":
            return "gold"
        return "warn"

    def _tip_icon(self, tone, cx, cy):
        """White glyph in the badge: a bulb, a check mark, an exclamation."""
        w = (255, 255, 255)
        if tone == "gold":
            self.screen.circle(w, (cx, cy - 1.6), 4.3)
            self.screen.rect(w, pygame.Rect(cx - 2.1, cy + 2.0, 4.2, 3.4), border_radius=1)
        elif tone == "praise":
            self.screen.line(w, (cx - 4.6, cy + 0.3), (cx - 1.4, cy + 3.5), 2.2)
            self.screen.line(w, (cx - 1.4, cy + 3.5), (cx + 4.8, cy - 3.4), 2.2)
        else:
            self.screen.rect(w, pygame.Rect(cx - 1.25, cy - 5.6, 2.5, 7.0), border_radius=1)
            self.screen.circle(w, (cx, cy + 4.0), 1.45)

    # ---- tip animations: short (600 ms at most), never over the board, never
    # holding a move back (they only draw); a slower computer (the lower
    # render quality) gets the plain version, tips off = none at all ----
    FX_TIP_IN, FX_TIP_OUT = 0.18, 0.15
    _CORNER_KEYS = ("tip_corner_back", "tip_corner_forced", "tip_corner_goal", "tip_corner_lost")

    def _fx_low(self):
        return self._quality < RENDER_QUALITIES[0]

    def _fx_alive(self):
        now = time.monotonic()
        if self._fx:
            self._fx = [f for f in self._fx if now - f["t0"] < f["dur"]]
        if self._tip_out is not None and now - self._tip_out[1] >= self.FX_TIP_OUT:
            self._tip_out = None
        return bool(self._fx or self._tip_out or
                    (self._tip_drawn is not None and now - self._tip_in_t0 < self._tip_anim_len))

    def _with_alpha(self, rect, alpha, draw):
        """Draw something half see-through: draw it, then blend it over what
        was there (a small region only - cheap, and the same on every surface)."""
        if alpha >= 0.995:
            draw(); return
        surf = self._render_surf
        r = self.screen._rz(pygame.Rect(rect)).clip(surf.get_rect())
        if r.w <= 0 or r.h <= 0:
            return
        under = surf.subsurface(r).copy()
        draw()
        over = surf.subsurface(r).copy()
        surf.blit(under, r.topleft)
        over.set_alpha(max(0, int(255 * alpha)))
        surf.blit(over, r.topleft)

    def _cells_of(self, value):
        g, n = self.board.grid, self.board.size
        return [(r, c) for r in range(n) for c in range(n) if g[r][c] == value]

    def _cells_for(self, tip):
        """The tiles a tip is about, on the board as it is now (the coach
        moves a tracked cell along with its tile)."""
        p, k, n = tip.params, tip.key, self.board.size
        if tip.track is not None and 0 <= tip.track < n * n:
            return [divmod(tip.track, n)]
        if k in ("tip_two_join", "tip_two_apart"):
            return self._cells_of(p.get("value", self.board.max_tile()))[:2]
        if k in self._CORNER_KEYS:
            return self._cells_of(self.board.max_tile())[:1]
        return []

    def _tip_started(self, tip):
        """A tip just came on screen: its entrance, the tiles it is about,
        and - for a milestone - the celebration that goes with it."""
        now = time.monotonic()
        self._tip_in_t0 = now
        p, k = tip.params, tip.key
        top = self.board.max_tile()
        cells = self._tip_cells = self._cells_for(tip)
        self._tip_anim_len = 1.2 if cells else 0.5
        if "dir" in p and not self._fx_low():
            self._fx.append({"kind": "edge", "dir": brain.DIR_NAMES[p["dir"]], "t0": now, "dur": 0.6})
        if k == "tip_good_record":
            v = p.get("value", top)
            first = "prev" in p and (p.get("prev") or 0) < v
            tier = 4 if v >= 4096 else 3 if v >= 2048 else 2 if v >= 1024 else 1
            at = self._cells_of(v)[:1]
            if at:
                parts = []
                if first and tier >= 3 and not self._fx_low():
                    k_n = 14 if tier == 3 else 24
                    for i in range(k_n):
                        a = 2 * math.pi * i / k_n + random.uniform(-0.2, 0.2)
                        parts.append((a, random.uniform(40, 70 if tier == 3 else 95),
                                      random.uniform(3.5, 5.5),
                                      random.choice(((237, 194, 46), (246, 94, 59), (237, 124, 66),
                                                     (255, 255, 255)))))
                self._fx.append({"kind": "cele", "cell": at[0], "tier": tier if first else 0,
                                 "parts": parts, "t0": now, "dur": 0.6})
            self.play_sound("cele%d" % (tier if first else 0))
        elif k == "tip_good_best":
            self._fx.append({"kind": "best", "t0": now, "dur": 0.6})
        elif k == "tip_good_streak":
            at = self._cells_of(top)[:1]
            if at:
                self._fx.append({"kind": "spark", "cell": at[0], "t0": now, "dur": 0.6})
        elif k == "tip_good_precise":
            self._fx.append({"kind": "check", "t0": now, "dur": 0.6})

    def _tip_rect(self, tip):
        """Where the card of this tip is (logical), its shadow included."""
        txt = self.tip_text(tip)
        bx0, by0, board_px, gap, cell = self.board_geometry()
        lines = self._wrap(txt, self.f_tiny, self.W - 48 - 60)[:2] if txt else []
        if not lines:
            return pygame.Rect(0, 0, 0, 0)
        tw = max(self.f_tiny.size(ln)[0] for ln in lines) / self.SS
        bw = min(self.W - 48, tw + 60)
        bh = 14 + 21 * len(lines)
        return pygame.Rect(self.W/2 - bw/2 - 6, by0 + board_px + 2, bw + 12, bh + 16)

    def _draw_tip_animated(self, tip):
        t = time.monotonic() - self._tip_in_t0
        if self._fx_low():
            self._draw_tip(tip); return
        p = min(1.0, t / self.FX_TIP_IN)
        e = 1 - (1 - p) ** 3                              # ease out
        tone = self.tip_tone(tip)
        dx = 0.0
        badge, glow = 1.0, 0.0
        if tone == "warn" and t < 0.42:                   # a warning: one short shake
            dx = 3.0 * math.sin(t * 2 * math.pi * 6) * (1 - t / 0.42)
        elif tone == "praise" and t < 0.32:               # praise: the badge pops
            badge = 1 + 0.28 * math.sin(math.pi * t / 0.32)
        elif tone == "gold" and t < 0.5:                  # a tip: the bulb lights up
            glow = math.sin(math.pi * t / 0.5)
        r = self._tip_rect(tip).inflate(16, 4)
        self._with_alpha(r, e, lambda: self._draw_tip(tip, dy=6 * (1 - e), dx=dx,
                                                      pop=badge, glow=glow))

    def _draw_fx_board(self):
        """Effects that belong to the board (drawn over the tiles, under the card)."""
        now = time.monotonic()
        low = self._fx_low()
        # the tiles the tip is about: a frame that pulses twice, then stays
        if self._tip_drawn is not None and not self.animating:
            self._tip_cells = self._cells_for(self._tip_drawn)
        if self._tip_cells and self._tip_drawn is not None and not self.animating:
            tone = self.tip_tone(self._tip_drawn)
            col = self.TIP_TONES[tone][2]
            t = now - self._tip_in_t0
            pulse = 0.0 if (low or t > 1.2) else 0.5 - 0.5 * math.cos(t * 2 * math.pi / 0.6)
            for (r, c) in self._tip_cells:
                x, y, cs = self.cell_rect(r, c)
                rr = pygame.Rect(x, y, cs, cs).inflate(6 + 4 * pulse, 6 + 4 * pulse)
                self.screen.rect(col, rr, 3, border_radius=9)
        bx0, by0, board_px, _, _ = self.board_geometry()
        for f in self._fx:
            t = (now - f["t0"]) / f["dur"]
            if t >= 1:
                continue
            k = f["kind"]
            if k == "edge":
                # a soft flash along the board side the arrow points to
                a = math.sin(math.pi * t)
                d = f["dir"]
                if d in ("left", "right"):
                    x = bx0 - 9 if d == "left" else bx0 + board_px + 4
                    rr = pygame.Rect(x, by0 + 14, 5, board_px - 28)
                else:
                    y = by0 - 9 if d == "up" else by0 + board_px + 3
                    rr = pygame.Rect(bx0 + 14, y, board_px - 28, 5)
                self._with_alpha(rr.inflate(2, 2), 0.85 * a,
                                 lambda rr=rr: self.screen.rect(ACCENT, rr, border_radius=3))
            elif k == "cele":
                x, y, cs = self.cell_rect(*f["cell"])
                cx, cy = x + cs / 2, y + cs / 2
                tier = f["tier"]
                rings = 1 if tier <= 1 else 2
                if tier >= 2 and t < 0.6:                 # 1024 and up: a warm halo round the tile
                    a = 0.8 * math.sin(math.pi * t / 0.6)
                    rr = pygame.Rect(x, y, cs, cs).inflate(10, 10)
                    self._with_alpha(rr.inflate(4, 4), a, lambda rr=rr: (
                        self.screen.rect((255, 226, 140), rr, 6, border_radius=13)))
                for i in range(rings):
                    ti = (t - 0.18 * i) / (1 - 0.18 * i)
                    if ti <= 0:
                        continue
                    grow = 3 + (18 if tier else 9) * (1 - (1 - ti) ** 2)
                    rr = pygame.Rect(x, y, cs, cs).inflate(grow * 2, grow * 2)
                    edge = (230, 160, 20) if tier >= 2 else (237, 124, 66)
                    def ring(rr=rr, edge=edge, w=3 if tier else 2):
                        self.screen.rect(edge, rr, w + 2, border_radius=12)
                        self.screen.rect((255, 255, 255), rr.inflate(-3, -3), w - 1, border_radius=10)
                    self._with_alpha(rr.inflate(8, 8), 0.95 * (1 - ti), ring)
                for (ang, dist, size, col) in f["parts"]:
                    e = 1 - (1 - t) ** 2
                    px = cx + math.cos(ang) * (cs / 2 + dist * e)
                    py = cy + math.sin(ang) * (cs / 2 + dist * e)
                    sz = size * (1 - t) ** 0.5
                    if sz > 0.6:
                        self.screen.circle(col, (px, py), sz)
            elif k == "spark":
                # a small spark on the corner of the biggest tile
                x, y, cs = self.cell_rect(*f["cell"])
                n = self.board.size
                r_, c_ = f["cell"]
                kx = x + (cs if c_ == n - 1 else 0)
                ky = y + (cs if r_ == n - 1 else 0)
                a = math.sin(math.pi * t)
                for i in range(6):
                    ang = math.pi / 3 * i + t
                    l1, l2 = 4 + 6 * t, 9 + 10 * t
                    self._with_alpha(pygame.Rect(kx - 22, ky - 22, 44, 44), a,
                                     lambda ang=ang, l1=l1, l2=l2: self.screen.line(
                                         (255, 236, 170), (kx + math.cos(ang) * l1, ky + math.sin(ang) * l1),
                                         (kx + math.cos(ang) * l2, ky + math.sin(ang) * l2), 2.2))
            elif k == "check":
                # a small green check over the board's top corner, in and out
                a = math.sin(math.pi * t)
                rtl = self.is_rtl()
                cx = bx0 + 22 if rtl else bx0 + board_px - 22
                cy = by0 + 22
                rr = pygame.Rect(cx - 15, cy - 15, 30, 30)
                def draw(cx=cx, cy=cy):
                    self.screen.circle((60, 152, 74), (cx, cy), 13)
                    self.screen.line((255, 255, 255), (cx - 6, cy + 0.5), (cx - 1.5, cy + 5), 2.6)
                    self.screen.line((255, 255, 255), (cx - 1.5, cy + 5), (cx + 6.5, cy - 4.5), 2.6)
                self._with_alpha(rr, a, draw)

    def _draw_fx_top(self):
        """Effects over the header: the BEST box lights up on a new best."""
        now = time.monotonic()
        for f in self._fx:
            if f["kind"] != "best":
                continue
            t = (now - f["t0"]) / f["dur"]
            if t >= 1:
                continue
            a = math.sin(math.pi * t)           # a glowing frame - the number stays clear
            box = pygame.Rect(self.W - 24 - 118, 26, 118, 56)
            grow = 3 + 4 * t
            self._with_alpha(box.inflate(22, 22), a, lambda box=box, grow=grow: (
                self.screen.rect((255, 220, 150), box.inflate(grow * 2 + 6, grow * 2 + 6), 4,
                                 border_radius=14),
                self.screen.rect(ACCENT, box.inflate(grow * 2, grow * 2), 3, border_radius=12)))

    def _draw_tip(self, tip, dy=0.0, dx=0.0, pop=1.0, glow=0.0):
        txt = self.tip_text(tip)
        if not txt:
            return
        bx0, by0, board_px, gap, cell = self.board_geometry()
        rtl = self.is_rtl()
        max_text = self.W - 48 - 60
        lines = self._wrap(txt, self.f_tiny, max_text)[:2]
        tw = max(self.f_tiny.size(ln)[0] for ln in lines) / self.SS
        bw = min(self.W - 48, tw + 60)
        bh = 14 + 21 * len(lines)
        bx = self.W/2 - bw/2 + dx
        by = by0 + board_px + 8 + dy
        tone = self.tip_tone(tip)
        bg, border, bcol = self.TIP_TONES[tone]
        card = pygame.Rect(bx, by, bw, bh)
        self.screen.card(bg, card, radius=10, shadow=True)
        self.screen.rect(border, card, 1.5, border_radius=10)
        r = 10
        cx = (bx + bw - 8 - r) if rtl else (bx + 8 + r)
        cy = by + bh / 2
        if glow > 0:                                # the bulb lighting up: a warm halo
            self.screen.circle((255, 226, 140), (cx, cy), r + 1 + 4 * glow)
        self.screen.circle(bcol, (cx, cy), r * pop)
        self._tip_icon(tone, cx, cy)
        shift = -(r + 4) if rtl else (r + 4)       # the text centred beside the badge
        for i, ln in enumerate(lines):
            tt = self.f_tiny.render(self.shape(ln), True, TEXT_DARK)
            self.screen.blit(tt, (self.W/2 - tt.get_width()/2/self.SS + shift + dx,
                                  by + 7 + 21*i))

    def _tri(self, rect, direction):
        self.screen.rect(EMPTY_CELL, rect, border_radius=3)
        cx, cy = rect.center
        s = 4
        if direction == "up":
            pts = [(cx, cy-s), (cx-s, cy+s), (cx+s, cy+s)]
        else:
            pts = [(cx, cy+s), (cx-s, cy-s), (cx+s, cy-s)]
        self.screen.polygon(TEXT_DARK, pts)

    def _refresh_icon(self, box):
        """New game: a round arrow going clockwise, its head at the top
        pointing into the gap. Drawn once large and shrunk to the screen's
        own pixels - a thick pygame arc has holes and a jagged edge (it read
        as a broken letter C)."""
        px = max(1, round(box.w * self.SS))
        cache = self.__dict__.setdefault("_refresh_png", {})
        im = cache.get(px)
        if im is None:
            k = 4                                   # supersampling
            n = px * k
            big = pygame.Surface((n, n), pygame.SRCALPHA)
            u = n / 42.0                            # one logical pixel of the box
            cx = cy = n / 2
            R, w = 10.2 * u, 3.4 * u                # the ring's middle, its stroke
            t0, t1 = math.radians(-28), math.radians(250)   # tail ... head (clockwise)
            steps = 64
            outer, inner = [], []
            for i in range(steps + 1):
                t = t0 + (t1 - t0) * i / steps
                c, s = math.cos(t), math.sin(t)
                outer.append((cx + (R + w / 2) * c, cy + (R + w / 2) * s))
                inner.append((cx + (R - w / 2) * c, cy + (R - w / 2) * s))
            pygame.draw.polygon(big, TEXT_LIGHT, outer + inner[::-1])
            pygame.draw.circle(big, TEXT_LIGHT,                     # a round tail
                               (cx + R * math.cos(t0), cy + R * math.sin(t0)), w / 2)
            h, ln = 2.1 * w / 2 * 1.45, 2.0 * w                     # the head: half-width, length
            tip_t = t1 + ln / R
            tip = (cx + R * math.cos(tip_t), cy + R * math.sin(tip_t))
            back = t1 - 0.06                                         # a hair over the ring's end
            pygame.draw.polygon(big, TEXT_LIGHT, [
                (cx + (R + h) * math.cos(back), cy + (R + h) * math.sin(back)),
                tip,
                (cx + (R - h) * math.cos(back), cy + (R - h) * math.sin(back))])
            im = pygame.transform.smoothscale(big, (px, px))
            cache[px] = im
        self.screen.blit_topleft_scaled(im, (box.x, box.y))

    def _draw_bottom_bar(self):
        L = self.L
        y = self.H - 34
        # icons at left: sound, infinite/target
        self.icon_sound = pygame.Rect(24, y, 30, 26)
        self.icon_mode = pygame.Rect(62, y, 30, 26)
        self._speaker_icon(self.icon_sound, self.cfg["sound"])
        self._infinity_icon(self.icon_mode, self.cfg["infinite"])
        # update-available badge (only when a newer version is found online)
        self.update_badge = None
        if self.update_available:
            ut = self.f_tiny.render(self.shape(L("update_avail")), True, TEXT_LIGHT)
            uw = ut.get_width()/self.SS
            self.update_badge = pygame.Rect(100, y, uw+16, 26)
            self.screen.rect(ACCENT, self.update_badge, border_radius=6)
            self.screen.blit(ut, (108, y+5))
        # how to play
        tip_txt = L("hint_keys")
        tip = self.f_tiny.render(self.shape(tip_txt), True, BOARD_BG)
        self.screen.blit(tip, (self.W-24-tip.get_width()/self.SS, y+4))

    def _speaker_icon(self, rect, on):
        self.screen.rect(EMPTY_CELL, rect, border_radius=5)
        cx, cy = rect.center
        col = TEXT_DARK if on else BOARD_BG
        # speaker body
        self.screen.polygon(col,
            [(cx-6, cy-3),(cx-2, cy-3),(cx+2, cy-7),(cx+2, cy+7),(cx-2, cy+3),(cx-6, cy+3)])
        if on:
            self.screen.arc(col, pygame.Rect(cx+1, cy-6, 8, 12), -1.0, 1.0, 2)
        else:
            self.screen.line((200,90,80), (cx+4, cy-5), (cx+10, cy+5), 2)

    def _infinity_icon(self, rect, on):
        self.screen.rect(EMPTY_CELL, rect, border_radius=5)
        cx, cy = rect.center
        col = TEXT_DARK if on else BOARD_BG
        if on:
            # infinity symbol: two small circles
            self.screen.circle(col, (cx-4, cy), 4, 2)
            self.screen.circle(col, (cx+4, cy), 4, 2)
        else:
            # target/flag: a small trophy-ish mark
            self.screen.polygon(col,
                [(cx-5, cy-6),(cx+5, cy-6),(cx+3, cy+2),(cx-3, cy+2)], 2)
            self.screen.line(col, (cx, cy+2), (cx, cy+6), 2)

    def _draw_static(self, cell):
        n = self.board.size
        for r in range(n):
            for c in range(n):
                v = self.board.grid[r][c]
                if v==0: continue
                x, y, _ = self.cell_rect(r, c)
                scale = 1.0
                if (r,c) in self.pop_tiles:
                    p = self.pop_tiles[(r,c)]  # 1 -> 0
                    scale = 0.6 + 0.4*(1-p) + 0.12*math.sin((1-p)*math.pi)
                    scale = min(max(scale,0.5),1.12)
                self.draw_tile(v, x, y, cell, scale)

    def _draw_animating(self, cell):
        t = ease_out(min(self.anim_time/self.anim_dur, 1.0))
        # ghosts (a tile the 'clear stuck tile' assist takes away) slide with
        # everyone else, drawn underneath, shrinking - so the eye reads it
        # as one more merge in the move
        for a in sorted(self.anim_tiles, key=lambda a: not a.get("ghost")):
            fr, fc = a["from"]; tr, tc = a["to"]
            fx, fy, _ = self.cell_rect(fr, fc)
            tx, ty, _ = self.cell_rect(tr, tc)
            x = round(fx + (tx-fx)*t); y = round(fy + (ty-fy)*t)
            scale = (1.0 - 0.5*t) if a.get("ghost") else 1.0
            self.draw_tile(a["value"], x, y, cell, scale)

    def _update_pops(self):
        dt = getattr(self, "_dt", 1/60); done = []
        for pos in list(self.pop_tiles.keys()):
            self.pop_tiles[pos] -= dt/0.14
            if self.pop_tiles[pos] <= 0: done.append(pos)
        for p in done: del self.pop_tiles[p]

    SCORE_POP_JOIN = 0.25     # s: a gain this soon after the last joins its "+N"

    def _score_box(self, label, value, x, y, pops=False):
        w, h = 118, 56
        self.screen.rect(SCORE_BG, (x,y,w,h), border_radius=10)
        lab = self.f_tiny.render(self.shape(label), True, (238,228,218))
        self.screen.blit(lab, (x+w/2-lab.get_width()/2/self.SS, y+7))
        val = self.f_med.render(str(value), True, TEXT_LIGHT)
        self.screen.blit(val, (x+w/2-val.get_width()/2/self.SS, y+24))
        if pops:
            # "+N" floats up and fades, like the classic game
            now = time.monotonic()
            live = []
            for gain, t0 in self._score_pops:
                p = (now - t0) / 0.65
                if p >= 1:
                    continue
                live.append((gain, t0))
                t = self.f_small.render("+%d" % gain, True, TEXT_DARK)
                t.set_alpha(int(230 * (1 - p)))
                self.screen.blit(t, (x+w/2-t.get_width()/2/self.SS, y+24-38*p))
            self._score_pops = live

    # ---- puzzles: a fixed board, one solution (puzzles2049.py); quiet, or new tiles "like the game" ----
    _STASH = ("board", "history", "won", "keep_going", "cheat_used_this_game", "_move_no",
              "_armed_clean", "_tip", "_records", "pilot_used_this_game")

    def enter_puzzles(self):
        self._finish_now()
        self._game_stash = {k: getattr(self, k, None) for k in self._STASH}
        self.state = "puzzle"
        self._load_puzzle(self.cfg.get("puzzle_at", 0))

    def leave_puzzles(self):
        self._finish_now()
        for k, v in getattr(self, "_game_stash", {}).items():
            setattr(self, k, v)
        self.pop_tiles = {}; self._score_pops = []
        self.state = "game"
        self._game_stash = None

    PZ_LEVELS = ("easy", "mid", "hard")
    # tips that show under a puzzle, one each new puzzle, in turn: general
    # ones, and ones for its kind (new tiles / sure against any tile)
    PZ_TIPS = {"": ("pzt_g1", "pzt_g2", "pzt_g3", "pzt_g4", "pzt_g5", "pzt_g6"),
               "tiles": ("pzt_t1", "pzt_t2"), "sure": ("pzt_s1", "pzt_s2")}

    @staticmethod
    def _pz_level(p):
        return p.get("level") or ("easy" if p["moves"] <= 3 else "mid" if p["moves"] == 4 else "hard")

    @staticmethod
    def _pz_kind(p):
        return "sure" if p.get("sure") else "tiles" if p.get("spawn") else ""

    def _pz_in_level(self, level):
        return [i for i, p in enumerate(PUZZLES) if self._pz_level(p) == level]

    def _pz_step(self, delta):
        """Next / previous within the level shown."""
        ids = self._pz_in_level(self._pz_level(PUZZLES[self.puzzle["i"]]))
        j = ids.index(self.puzzle["i"]) if self.puzzle["i"] in ids else 0
        self._load_puzzle(ids[(j + delta) % len(ids)])

    def _pz_goto_level(self, level):
        """A level's tab: its first puzzle not yet solved (or its first)."""
        ids = self._pz_in_level(level)
        if not ids:
            return
        solved = set(self.cfg.get("puzzles_solved", []))
        self._load_puzzle(next((i for i in ids if PUZZLES[i]["id"] not in solved), ids[0]))

    def _pz_tip(self, p):
        k = self.cfg.get("puzzle_tip", 0)
        own = self.PZ_TIPS.get(self._pz_kind(p), ())
        if own and k % 2 == 0:
            return self.L(own[(k // 2) % len(own)])
        return self.L(self.PZ_TIPS[""][k % len(self.PZ_TIPS[""])])

    def _load_puzzle(self, i):
        self._finish_now()
        i %= len(PUZZLES)
        if getattr(self, "puzzle", None) is None or self.puzzle.get("i") != i:
            self.cfg["puzzle_tip"] = self.cfg.get("puzzle_tip", 0) + 1     # a new puzzle: the next tip
        p = PUZZLES[i]
        n = p["n"]
        b = Board(n)
        b.grid = [p["board"][r * n:(r + 1) * n] for r in range(n)]
        self.board = b
        self.history = []; self.won = False; self.keep_going = True
        self._armed_clean = None; self.pop_tiles = {}; self._score_pops = []
        self.puzzle = {"i": i, "left": p["moves"], "path": [], "done": None, "hint": None}
        self.cfg["puzzle_at"] = i
        self._cfg_dirty = True

    def _puzzle_move(self, direction):
        pz = self.puzzle
        self._finish_now()
        if pz["done"]:
            return
        probe = self.board.clone()
        changed, _, _ = probe.move(direction)
        if not changed:
            return
        changed, anims, merges = self.board.move(direction)
        self.anim_tiles = anims; self.anim_time = 0.0; self.animating = True
        self.pending_merges = merges; self.pending_spawn = None
        p = PUZZLES[pz["i"]]
        if p.get("sure") and self.board.max_tile() < p["target"]:
            self.pending_spawn = (None, False, None)        # a random tile, as in the game
        elif p.get("spawn") and self.board.max_tile() < p["target"]:
            d = self._puzzle_drop(self.board.grid, p["spawn"])
            if d:
                self.pending_spawn = (d[1], False, d[0])   # falls when the slide ends
        pz["left"] -= 1; pz["path"].append(direction); pz["hint"] = None

    @staticmethod
    def _puzzle_drop(grid, seed):
        """The new tile of a puzzle 'like the real game': decided by the
        board alone, so the same moves bring the same tiles on a retry
        (= drop() in tools/make_puzzles.py and puzzleDrop in index.html).
        -> ((row, col), value), or None on a full board."""
        n = len(grid)
        ranks = [v.bit_length() - 1 if v else 0 for row in grid for v in row]
        h = (2166136261 ^ seed) & 0xFFFFFFFF
        for v in ranks:
            h = ((h ^ v) * 16777619) & 0xFFFFFFFF
        empty = [i for i, v in enumerate(ranks) if v == 0]
        if not empty:
            return None
        i = empty[h % len(empty)]
        return (i // n, i % n), (4 if (h >> 24) % 10 == 0 else 2)

    @staticmethod
    def _pz_sure_moves(grid, target, k):
        """A 'sure' puzzle: the moves that make `target` within k moves
        whatever tile falls after each move (a 2 or a 4, on any empty cell)
        (= sure_moves() in tools/make_puzzles.py and pzSure in index.html)."""
        n = len(grid)
        t = target.bit_length() - 1

        def sure(b, k):
            out = []
            for d in brain.DIRS:
                nb, _ = brain.move(b, n, d)
                if nb is b:
                    continue
                if max(nb) >= t:
                    out.append(d); continue
                if k <= 1:
                    continue
                empty = [i for i, v in enumerate(nb) if v == 0]
                if empty and all(sure(nb[:i] + (r,) + nb[i + 1:], k - 1) for i in empty for r in (1, 2)):
                    out.append(d)
            return out
        return [brain.DIR_NAMES[d] for d in
                sure(tuple(v.bit_length() - 1 if v else 0 for row in grid for v in row), k)]

    def _puzzle_check(self):
        pz = self.puzzle
        p = PUZZLES[pz["i"]]
        if self.board.max_tile() >= p["target"]:
            pz["done"] = "won"
            solved = set(self.cfg.get("puzzles_solved", []))
            solved.add(p["id"])
            self.cfg["puzzles_solved"] = sorted(solved)
            save_config(self.cfg)
            self.play_sound("win")
        elif pz["left"] <= 0 or not self.board.can_move():
            pz["done"] = "lost"

    def _puzzle_hint(self):
        """The next move of the one solution - if the moves so far are its start."""
        pz = self.puzzle
        p = PUZZLES[pz["i"]]
        if p.get("sure"):           # the tiles are random: the sure move from here, worked out now
            ds = self._pz_sure_moves(self.board.grid, p["target"], pz["left"]) if pz["left"] > 0 else []
            pz["hint"] = self.L("hint_move").format(d=DIR_ARROWS[ds[0]]) if ds else self.L("hint_restart")
            return
        sol = p["solution"]
        k = len(pz["path"])
        if pz["path"] == sol[:k] and k < len(sol):
            pz["hint"] = self.L("hint_move").format(d=DIR_ARROWS[sol[k]])
        else:
            pz["hint"] = self.L("hint_restart")

    def draw_puzzle(self):
        self._sync_lang(); self.screen.fill(BG); L = self.L; rtl = self.is_rtl()
        M = 24
        pz = self.puzzle
        p = PUZZLES[pz["i"]]
        # header bar, like the settings screen
        self.screen.rect(BOARD_BG, (0, 0, self.W, 64))
        title = self.f_med.render(self.shape(L("puzzles")), True, TEXT_LIGHT)
        bw = 90
        if rtl:
            self.screen.blit(title, (self.W - M - title.get_width() / self.SS, 20))
            self.pz_back = Button((M, 16, bw, 34), L("back"), self.f_small, base=BTN_BG, text_col=TEXT_LIGHT)
        else:
            self.screen.blit(title, (M, 20))
            self.pz_back = Button((self.W - M - bw, 16, bw, 34), L("back"), self.f_small,
                                  base=BTN_BG, text_col=TEXT_LIGHT)
        self.pz_back.draw(self.screen)
        # the three levels, as tabs between the title and "back", in reading order
        lv = self._pz_level(p)
        if rtl:
            lo, hi = M + bw + 14, self.W - M - title.get_width() / self.SS - 14
        else:
            lo, hi = M + title.get_width() / self.SS + 14, self.W - M - bw - 14
        gap = 6
        tw = min(104, (hi - lo - 2 * gap) / 3)
        x0 = (lo + hi) / 2 - (3 * tw + 2 * gap) / 2
        order = self.PZ_LEVELS[::-1] if rtl else self.PZ_LEVELS
        self.pz_tabs = {}
        for j, key in enumerate(order):
            b = Button((x0 + j * (tw + gap), 16, tw, 34), L("level_" + key).capitalize(), self.f_small,
                       base=ACCENT if key == lv else BTN_BG, text_col=TEXT_LIGHT)
            b.draw(self.screen)
            self.pz_tabs[key] = b
        # which puzzle of its level, solved or not
        k = p["moves"]
        ids = self._pz_in_level(lv)
        info = L("puzzle_n").format(i=(ids.index(pz["i"]) + 1) if pz["i"] in ids else 1, n=len(ids))
        if p["id"] in self.cfg.get("puzzles_solved", []):
            info += " \u00b7 " + L("solved_mark") + " \u2713"
        t = self.f_tiny.render(self.shape(info), True, (156, 141, 126))
        self.screen.blit(t, (self.W / 2 - t.get_width() / 2 / self.SS, 74))
        goal = self.f_med.render(self.shape(L("puzzle_goal").format(t=p["target"], k=k)), True, TEXT_DARK)
        self.screen.blit(goal, (self.W / 2 - goal.get_width() / 2 / self.SS, 96))
        left = L("move_left") if pz["left"] == 1 else L("moves_left").format(k=pz["left"])
        rule = {"sure": "puzzle_rule_sure", "tiles": "puzzle_rule_tiles"}.get(self._pz_kind(p), "puzzle_rule")
        sub = pz["hint"] or (left + " \u00b7 " + L(rule))
        st = self.f_tiny.render(self.shape(sub), True, ACCENT if pz["hint"] else (156, 141, 126))
        self.screen.blit(st, (self.W / 2 - st.get_width() / 2 / self.SS, 134))
        self._draw_board_area()
        # the buttons under the board, in reading order
        _, by0, board_px, _, _ = self.board_geometry()
        y = by0 + board_px + 18
        keys = [("prev", L("prev")), ("retry", L("retry")), ("hint", L("hint")), ("next", L("next"))]
        gap = 10
        w = (self.W - 2 * M - gap * (len(keys) - 1)) / len(keys)
        if rtl:
            keys = keys[::-1]
        self.pz_buttons = {}
        for j, (key, lbl) in enumerate(keys):
            b = Button((M + j * (w + gap), y, w, 40), lbl, self.f_small,
                       base=ACCENT if key == "next" and pz["done"] == "won" else BTN_BG,
                       text_col=TEXT_LIGHT)
            b.draw(self.screen)
            self.pz_buttons[key] = b
        # a tip for puzzles, a new one with each new puzzle
        tip = self.f_tiny.render(self.shape(L("pz_tip") + ": " + self._pz_tip(p)), True, (156, 141, 126))
        self.screen.blit(tip, (self.W / 2 - tip.get_width() / 2 / self.SS, y + 50))
        # solved / not this time, on the board
        self.overlay_buttons = {}
        if pz["done"] == "won":
            self._overlay(L("puzzle_solved"), [("next", L("next")), ("retry", L("retry"))])
        elif pz["done"] == "lost":
            self._overlay(L("puzzle_failed"), [("retry", L("retry")), ("hint", L("hint"))])
        self._draw_toast()

    def _puzzle_ev(self, e):
        act = None
        if e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
            if self.pz_back.hit(e.pos):
                self.leave_puzzles(); return
            for key, b in list(getattr(self, "overlay_buttons", {}).items()) + \
                    list(getattr(self, "pz_buttons", {}).items()) + \
                    [("lvl:" + k, b) for k, b in getattr(self, "pz_tabs", {}).items()]:
                if b.hit(e.pos):
                    act = key; break
            if act is None:
                self._drag_from = e.pos
        elif e.type == pygame.MOUSEBUTTONUP and e.button == 1:
            start, self._drag_from = getattr(self, "_drag_from", None), None
            d = drag_direction(start, e.pos)
            if d:
                self.handle_move(d)
            return
        elif e.type == pygame.KEYDOWN:
            k = e.key
            if k == pygame.K_ESCAPE:
                self.leave_puzzles(); return
            if k in (pygame.K_RETURN, pygame.K_KP_ENTER):
                act = {"won": "next", "lost": "retry"}.get(self.puzzle["done"])
            elif k == pygame.K_r:
                act = "retry"
            elif k == pygame.K_h:
                act = "hint"
            else:
                d = {pygame.K_LEFT: "left", pygame.K_a: "left", pygame.K_RIGHT: "right",
                     pygame.K_d: "right", pygame.K_UP: "up", pygame.K_w: "up",
                     pygame.K_DOWN: "down", pygame.K_s: "down"}.get(k)
                if d:
                    self.handle_move(d)
                return
        if act and act.startswith("lvl:"):
            self._pz_goto_level(act[4:])
        elif act == "next":
            self._pz_step(1)
        elif act == "prev":
            self._pz_step(-1)
        elif act == "retry":
            self._load_puzzle(self.puzzle["i"])
        elif act == "hint":
            if self.puzzle["done"] == "lost":
                self._load_puzzle(self.puzzle["i"])
            self._puzzle_hint()

    def _draw_board_area(self):
        bx0, by0, board_px, gap, cell = self.board_geometry()
        self.screen.rect(BOARD_BG,
                         (bx0, by0, board_px, board_px), border_radius=10)
        n = self.board.size
        for r in range(n):
            for c in range(n):
                x, y2, _ = self.cell_rect(r, c)
                self.screen.rect(EMPTY_CELL,
                                 (x, y2, cell, cell), border_radius=6)
        if self.animating:
            self._draw_animating(cell)
        else:
            self._draw_static(cell)
        self._update_pops()

    def _overlay(self, big, buttons):
        """Board overlay (win / game over) with real buttons. The first
        button is also what Enter does."""
        bx0, by0, board_px, _, _ = self.board_geometry()
        s = pygame.Surface((round(board_px*self.SS), round(board_px*self.SS)), pygame.SRCALPHA)
        s.fill((250,248,239,228))
        self._render_surf.blit(s, (round(bx0*self.SS), round(by0*self.SS)))
        t1 = self.f_big.render(self.shape(big), True, TEXT_DARK)
        cx = bx0+board_px/2; cy = by0+board_px/2
        self.screen.blit(t1, t1.get_rect(center=(cx, cy-36)))
        widths = [self.f_small.size(lbl)[0]/self.SS + 44 for _, lbl in buttons]
        gap = 14
        total = sum(widths) + gap*(len(buttons)-1)
        x = cx - total/2
        order = list(zip(buttons, widths))
        if self.is_rtl():
            order = order[::-1]              # first button on the right in RTL
        for (key, lbl), w in order:
            primary = key == buttons[0][0]
            b = Button((x, cy+6, w, 46), lbl, self.f_small,
                       base=ACCENT if primary else BTN_BG, text_col=TEXT_LIGHT)
            b.draw(self.screen)
            self.overlay_buttons[key] = b
            x += w + gap
        if buttons[0][0] == "new":
            hint = self.f_tiny.render(self.shape(self.L("press_new")), True, BOARD_BG)
            self.screen.blit(hint, (cx - hint.get_width()/2/self.SS, cy+62))

    def _over_strip(self):
        """Game over (lost): a strip under the board, where the tip goes - the
        board stays in full view, so the last moves can be looked over.
        "New game" is a real button; Enter does the same."""
        L = self.L
        bx0, by0, board_px, _, _ = self.board_geometry()
        rtl = self.is_rtl()
        bx, by, bw, bh = bx0, by0 + board_px + 8, board_px, 50
        card = pygame.Rect(bx, by, bw, bh)
        self.screen.card(BTN_BG, card, radius=12, shadow=True)
        lbl = L("new_game")
        btn_w = self.f_small.size(lbl)[0] / self.SS + 36
        btn_x = bx + 8 if rtl else bx + bw - 8 - btn_w
        b = Button((btn_x, by + 7, btn_w, bh - 14), lbl, self.f_small, base=ACCENT, text_col=TEXT_LIGHT)
        b.draw(self.screen)
        self.overlay_buttons["new"] = b
        rec = getattr(self, "_records", {}) or {}
        parts = []
        if rec.get("score"):
            parts.append(L("over_best").format(score="{:,}".format(rec["score"])))
        if rec.get("tile"):
            parts.append(L("over_tile").format(tile=rec["tile"]))
        sub = "  \u2022  ".join(parts) if parts else L("press_new")
        t1 = self.f_small.render(self.shape(L("game_over")), True, TEXT_LIGHT)
        t2 = self.f_tiny.render(self.shape(sub), True, (255, 226, 160) if parts else (226, 214, 200))
        text_w = bw - btn_w - 40
        if t2.get_width() / self.SS > text_w:       # never runs under the button
            t2 = self.f_tiny.render(self.shape(parts[0] if parts else ""), True, (255, 226, 160))
        for surf, y in ((t1, by + 4), (t2, by + 28)):
            w = surf.get_width() / self.SS
            x = bx + bw - 16 - w if rtl else bx + 16
            self.screen.blit(surf, (x, y))

    def _draw_toast(self):
        """Transient top-center message card (supports multi-line via \\n).
        Shared by the game and settings screens; run() ticks the timer."""
        if not self.toast:
            return
        txt, _ = self.toast
        lines = txt.split("\n")
        lws = [self.f_small.size(ln)[0]/self.SS for ln in lines]
        tw = max(lws)
        th = 30*len(lines) + 12
        bx = self.W/2 - (tw+40)/2
        # on the game screen: over the top of the board, clear of the scores;
        # on the other screens: right under their header bar
        ty = self.board_geometry()[1] + 18 if self.state == "game" else 72
        self.screen.card(BTN_BG, pygame.Rect(bx, ty, tw+40, th), radius=10, shadow=True)
        for i, ln in enumerate(lines):
            tt = self.f_small.render(self.shape(ln), True, TEXT_LIGHT)
            self.screen.blit(tt, (self.W/2-tt.get_width()/2/self.SS, ty+8+i*28))

    def _seg_control(self, card, ry, row_h, options, selected_val, rtl, pad=14):
        """A segmented control (a soft track, the chosen option an accent pill)
        at the end side of one row of a settings card."""
        bh = 30; bgap = 2; tpad = 3
        by = ry + (row_h - bh) / 2
        widths = [max(58, int(self.f_small.size(text)[0]/self.SS + 24))
                  for _, text in options]
        total = sum(widths) + bgap*(len(options)-1)
        if rtl:
            x0 = card.x + pad + tpad
            seq = list(reversed(list(zip(options, widths))))   # read right-to-left
        else:
            x0 = card.right - pad - tpad - total
            seq = list(zip(options, widths))
        TRACK = (226, 214, 200)
        self.screen.rect(TRACK, (x0-tpad, by-tpad, total+2*tpad, bh+2*tpad), border_radius=10)
        result = []
        bx = x0
        for (val, text), bw in seq:
            sel = (selected_val == val)
            b = Button((bx, by, bw, bh), text, self.f_small,
                       base=ACCENT if sel else TRACK,
                       text_col=TEXT_LIGHT if sel else TEXT_DARK)
            b.draw(self.screen); result.append((val, b)); bx += bw+bgap
        return result

    def _settings_group(self, y, title, rows, rtl):
        """A small section title, then ONE card holding its rows, a hairline
        between them. rows = [(label, options, selected)]. Returns the rows'
        buttons and the y below the card."""
        M = 24; row_h = 46; pad = 16
        tt = self.f_tiny.render(self.shape(title), True, (156, 141, 126))
        tx = (self.W - M - 6 - tt.get_width()/self.SS) if rtl else (M + 6)
        self.screen.blit(tt, (tx, y))
        cy = y + 20
        card = pygame.Rect(M, cy, self.W - 2*M, row_h * len(rows))
        self.screen.card(CARD_BG, card, radius=14, shadow=True)
        out = []
        for i, (label, options, selected) in enumerate(rows):
            ry = cy + i * row_h
            if i:
                self.screen.line((224, 212, 198), (card.x + pad, ry), (card.right - pad, ry), 1)
            lab = self.f_small.render(self.shape(label), True, TEXT_DARK)
            lw = lab.get_width()/self.SS
            lx = (card.right - pad - lw) if rtl else (card.x + pad)
            self.screen.blit(lab, (lx, ry + row_h/2 - 11))
            out.append(self._seg_control(card, ry, row_h, options, selected, rtl))
        return out, card.bottom

    def draw_settings(self):
        self._sync_lang(); self.screen.fill(BG); L = self.L; rtl = self.is_rtl()
        M = 24
        # --- Header bar ---
        self.screen.rect(BOARD_BG, (0, 0, self.W, 64))
        title = self.f_med.render(self.shape(L("settings")), True, TEXT_LIGHT)
        if rtl:
            self.screen.blit(title, (self.W-M-title.get_width()/self.SS, 20))
            self.s_back = Button((M,16,90,34), L("back"), self.f_small,
                                 base=BTN_BG, text_col=TEXT_LIGHT)
        else:
            self.screen.blit(title, (M,20))
            self.s_back = Button((self.W-M-90,16,90,34), L("back"), self.f_small,
                                 base=BTN_BG, text_col=TEXT_LIGHT)
        self.s_back.draw(self.screen)

        on_off = [(True, L("on")), (False, L("off"))]
        # the general card first: the language is the first thing on the
        # screen, named in both languages, for whoever cannot read this one
        (self.s_lang, self.s_sound, self.s_tips), y = self._settings_group(
            72, L("sec_display"),
            [(L("language_both"), [("he",L("hebrew")),("en",L("english"))], self.cfg["language"]),
             (L("sound"), on_off, self.cfg["sound"]),
             (L("show_tips"), on_off, self.cfg.get("show_tips", True))], rtl)
        (self.s_grid, self.s_diff, self.s_winmode, self.s_resume), y = self._settings_group(
            y + 14, L("sec_game"),
            [(L("grid_size"), [(4,"4\u00d74"),(5,"5\u00d75"),(6,"6\u00d76")],
              self.cfg["grid_size"]),
             (L("difficulty"), [("normal",L("diff_normal")),("hard",L("diff_hard")),
                                ("evil",L("diff_evil")),("impossible",L("diff_impossible"))],
              self.cfg.get("difficulty", "normal")),
             (L("win_mode"), [(True,L("infinite")),(False,L("target"))], self.cfg["infinite"]),
             (L("resume_game"), on_off, self.cfg.get("resume_game", True))], rtl)
        y += 14

        # --- Preferences (actually the cheat config): a row like the rows
        #     above, the whole row opens it; its hint and a chevron on the far
        #     side (it used to be a button with a caption stuck under it) ---
        MUTED = (156, 141, 126)
        # the pilot: one row - its icon and name, a switch (the whole row is
        # it), and when on a small box: counted in the best. Everything else
        # is in the pilot's own window. Preferences beside it, narrower.
        pw_ = round((self.W - 2*M - 12) * 0.62)
        fw_ = self.W - 2*M - 12 - pw_
        prow = pygame.Rect((self.W - M - pw_) if rtl else M, y, pw_, 46)
        frow = pygame.Rect(M if rtl else (M + pw_ + 12), y, fw_, 46)
        on = self.cfg.get("pilot_on", False)
        glow = self._glow_pilot_until - time.monotonic()
        if glow > 0 and not on:                   # came here from the invitation: this is it
            k = 0.5 - 0.5 * math.cos(glow * 2 * math.pi / 1.3)
            self.screen.rect(ACCENT, prow.inflate(8 + 6 * k, 8 + 6 * k), 3, border_radius=18)
        self.screen.card(CARD_BG, prow, radius=14, shadow=True)
        self.s_pilot = Button(prow, "", self.f_small)
        cy = prow.centery
        ic = pygame.Rect(0, cy - 13, 26, 26)
        sw = pygame.Rect(0, cy - 13, 48, 26)
        lab = self.f_small.render(self.shape(L("pilot_row")), True, TEXT_DARK)
        lw = lab.get_width() / self.SS
        if rtl:
            ic.right = prow.right - 12; lx = ic.x - 8 - lw; sw.x = prow.x + 12
        else:
            ic.x = prow.x + 12; lx = ic.right + 8; sw.right = prow.right - 12
        self._pilot_icon(ic, False)
        self.screen.blit(lab, (lx, cy - 11))
        self.screen.rect(ACCENT if on else (200, 188, 175), sw, border_radius=13)
        knob = (sw.right - 13 if on else sw.x + 13) if not rtl else (sw.x + 13 if on else sw.right - 13)
        self.screen.circle((255, 255, 255), (knob, cy), 10)
        self.s_pilot_switch = sw
        self.s_pilot_best = None
        if on:                                    # counted in the best? a small box by the switch
            bl = self.f_tiny.render(self.shape(L("pilot_in_best_short")), True, MUTED)
            bw_ = bl.get_width() / self.SS
            box = pygame.Rect(0, cy - 10, 20, 20)
            if rtl:                               # the box first in reading order, its words after it
                bx_ = sw.right + 14; box.x = bx_ + bw_ + 6
            else:
                bx_ = sw.x - 14 - bw_; box.right = bx_ - 6
            self.screen.rect(ACCENT if self.cfg.get("pilot_in_best", False) else EMPTY_CELL, box, border_radius=5)
            if self.cfg.get("pilot_in_best", False):
                ck = self.f_tiny.render("✓", True, TEXT_LIGHT)
                self.screen.blit(ck, ck.get_rect(center=box.center))
            self.screen.blit(bl, (bx_, cy - 9))
            self.s_pilot_best = pygame.Rect(min(box.x, bx_) - 4, prow.y + 4,
                                            box.w + bw_ + 14, prow.h - 8)
        # preferences: the row opens it, a chevron on the far side
        self.screen.card(CARD_BG, frow, radius=14, shadow=True)
        self.s_prefs = Button(frow, "", self.f_small)
        lab = self.f_small.render(self.shape(L("preferences")), True, TEXT_DARK)
        lw = lab.get_width() / self.SS
        cy = frow.centery
        if rtl:
            self.screen.blit(lab, (frow.right - 16 - lw, cy - 11))
            cx = frow.x + 20
            self.screen.line(MUTED, (cx + 3, cy - 6), (cx - 3, cy), 2)
            self.screen.line(MUTED, (cx - 3, cy), (cx + 3, cy + 6), 2)
        else:
            self.screen.blit(lab, (frow.x + 16, cy - 11))
            cx = frow.right - 20
            self.screen.line(MUTED, (cx - 3, cy - 6), (cx + 3, cy), 2)
            self.screen.line(MUTED, (cx + 3, cy), (cx - 3, cy + 6), 2)
        y = prow.bottom + 14

        # --- Reset buttons (settings + best): quiet, outlined, in reading
        #     order - the same order as in the browser ---
        rbh = 32; rgap = 12
        rbw = (self.W - 2*M - rgap) / 2
        for i, (attr, key) in enumerate((("s_reset_settings", "reset_settings"),
                                         ("s_reset_score", "reset_score"))):
            slot = (1 - i) if rtl else i
            r = pygame.Rect(M + slot * (rbw + rgap), y, rbw, rbh)
            b = Button(r, L(key), self.f_tiny, base=(238, 229, 216), text_col=TEXT_DARK)
            setattr(self, attr, b)
            b.draw(self.screen)
            self.screen.rect((214, 200, 184), r, 1, border_radius=6)
        # the update card stays exactly where it always was: the clean-machine
        # update test clicks "Update now" by position, on this very version
        y = 582

        # --- About card (status + GitHub + author with avatar) ---
        card_y = y
        card_h = 140              # the same breathing room under the author row as above the pill
        acard = pygame.Rect(24, card_y, self.W-48, card_h)
        self.screen.card((245, 239, 229), acard, radius=18, shadow=True)
        iy = card_y + 12

        # status pill
        st = getattr(self, "update_status", "checking")
        pill = pygame.Rect(40, iy, self.W-80, 36)
        pill_col = (216, 236, 222) if st == "latest" else (
                   (247, 224, 208) if st in ("update", "downloading", "apply")
                   else (236, 230, 220))
        self.screen.rect(pill_col, pill, border_radius=10)
        if st in ("downloading", "apply"):
            # download progress fills the pill from the reading side
            p = max(0.02, min(1.0, getattr(self, "update_progress", 0.0)))
            fw = (pill.w - 8) * p
            fx = pill.right - 4 - fw if rtl else pill.x + 4
            self.screen.rect((240, 200, 170), (fx, pill.y + 4, fw, pill.h - 8),
                             border_radius=7)
        if st == "latest":
            msg, badge, bcol = L("up_to_date"), "\u2713", (60, 170, 110)
        elif st == "update":
            msg, badge, bcol = (L("update_ready") + " (v%s)" % self.update_available,
                                "\u2191", ACCENT)
        elif st in ("downloading", "apply"):
            msg, badge, bcol = (L("downloading") + " %d%%"
                                % round(100 * getattr(self, "update_progress", 0)),
                                "\u2193", ACCENT)
        elif st == "failed":
            msg, badge, bcol = L("update_failed"), "!", (200, 110, 90)
        elif st == "error":
            # offline (or GitHub unreachable): say so, instead of an endless
            # "checking..."
            msg, badge, bcol = L("offline"), "!", (190, 150, 120)
        else:
            msg, badge, bcol = L("checking"), None, None
        ca = self.f_tiny.render(self.shape(L("check_again")), True, ACCENT)
        # 'Check again' only where it means something: not while downloading,
        # and not after a failed update (the button below is the way on) -
        # there the long English message ran into it
        show_ca = st not in ("downloading", "apply", "failed")
        ca_w = ca.get_width()/self.SS + 28 if show_ca else 14
        mt = self._clip_text(msg, self.f_tiny, pill.w - 40 - ca_w, TEXT_DARK)
        self.a_recheck = pygame.Rect(0, 0, 0, 0)
        if rtl:
            if badge:
                bx0 = pill.right-22
                self.screen.circle(bcol, (bx0, pill.centery), 10)
                bt = self.f_tiny.render(badge, True, TEXT_LIGHT)
                self.screen.blit(bt, bt.get_rect(center=(bx0, pill.centery)))
            self.screen.blit(mt, (pill.right-40-mt.get_width()/self.SS, pill.centery-8))
            if show_ca:
                self.a_recheck = pygame.Rect(pill.x+12, pill.centery-11,
                                             ca.get_width()/self.SS+8, 22)
                self.screen.blit(ca, (pill.x+14, pill.centery-8))
        else:
            if badge:
                bx0 = pill.x+22
                self.screen.circle(bcol, (bx0, pill.centery), 10)
                bt = self.f_tiny.render(badge, True, TEXT_LIGHT)
                self.screen.blit(bt, bt.get_rect(center=(bx0, pill.centery)))
            self.screen.blit(mt, (pill.x+40, pill.centery-8))
            if show_ca:
                self.a_recheck = pygame.Rect(pill.right-14-ca.get_width()/self.SS,
                                             pill.centery-11, ca.get_width()/self.SS+8, 22)
                self.screen.blit(ca, (pill.right-14-ca.get_width()/self.SS, pill.centery-8))
        iy += 46

        # GitHub button (full-width inside card). When an update is available,
        # it becomes a "Download new version" button that opens the releases page.
        gbtn = pygame.Rect(40, iy, self.W-80, 38)
        if st == "update":
            self.s_github = Button(gbtn, L("update_now"), self.f_small,
                                   base=ACCENT, text_col=TEXT_LIGHT)
            self._github_target = "update"
        elif st in ("downloading", "apply"):
            self.s_github = Button(gbtn, L("updating"), self.f_small,
                                   base=(222, 190, 160), text_col=TEXT_LIGHT)
            self._github_target = None
        elif st == "failed":
            self.s_github = Button(gbtn, L("download_update"), self.f_small,
                                   base=ACCENT, text_col=TEXT_LIGHT)
            self._github_target = "release"
        else:
            # just links out: quiet and outlined, like the reset buttons -
            # it used to be the heaviest thing on the screen. Two halves:
            # the project page, and the article about the game (in the
            # update states above the row stays one button, where it was)
            half = (gbtn.w - 10) / 2
            gh = pygame.Rect(gbtn.x, gbtn.y, half, gbtn.h)
            ar = pygame.Rect(gbtn.right - half, gbtn.y, half, gbtn.h)
            if rtl:
                gh, ar = ar, gh
            self.s_github = Button(gh, L("visit_github"), self.f_tiny,
                                   base=(238, 229, 216), text_col=TEXT_DARK)
            self.s_article = Button(ar, L("article"), self.f_tiny,
                                    base=(238, 229, 216), text_col=TEXT_DARK)
            self._github_target = "repo"
        self.s_github.draw(self.screen)
        if self._github_target == "repo":
            self.s_article.draw(self.screen)
            self.screen.rect((214, 200, 184), self.s_github.rect, 1, border_radius=6)
            self.screen.rect((214, 200, 184), self.s_article.rect, 1, border_radius=6)
        else:
            self.s_article = None
        iy += 48

        # author row: avatar + "opened by BeniaBot"
        by_txt = self.f_tiny.render(self.shape(L("opened_by")), True, BOARD_BG)
        link_txt = self.f_tiny.render("BeniaBot", True, ACCENT)
        av = 26  # avatar diameter (logical)
        gap = 8
        by_w = by_txt.get_width()/self.SS
        link_w = link_txt.get_width()/self.SS
        block_w = av + gap + by_w + 6 + link_w
        sx = self.W/2 - block_w/2
        ry = iy
        # draw avatar circle
        if self.avatar:
            ava = pygame.transform.smoothscale(self.avatar, (round(av*self.SS), round(av*self.SS)))
            self.screen.surf.blit(ava, (int(sx*self.SS), int((ry-4)*self.SS)))
        else:
            self.screen.circle(BOARD_BG, (sx+av/2, ry+av/2-4), av/2)
        tx = sx + av + gap
        if rtl:
            # link then "opened by" reading right-to-left; keep avatar leftmost
            self.screen.blit(link_txt, (tx, ry))
            self.s_profile = pygame.Rect(tx, ry, link_w, 20)
            self.screen.blit(by_txt, (tx + link_w + 6, ry))
        else:
            self.screen.blit(by_txt, (tx, ry))
            lx0 = tx + by_w + 6
            self.screen.blit(link_txt, (lx0, ry))
            self.s_profile = pygame.Rect(lx0, ry, link_w, 20)

        # --- version at the very bottom ---
        ver = self.f_tiny.render(f"v{APP_VERSION}", True, BOARD_BG)
        self.screen.blit(ver, (self.W/2-ver.get_width()/2/self.SS, self.H-26))

        self._draw_toast()

        # confirmation dialog overlay (reset settings / reset score)
        if self._confirm:
            self._draw_confirm()

    def _detail_lines(self, text, max_w):
        """An assist's description on up to two lines (it used to be cut
        off with '...'); a third line, if any, is folded into the second."""
        lines = self._wrap(text, self.f_tiny, max_w)
        if len(lines) > 2:
            lines = [lines[0], " ".join(lines[1:])]
        out = [self.f_tiny.render(self.shape(lines[0]), True, BOARD_BG)]
        if len(lines) > 1:
            out.append(self._clip_text(lines[1], self.f_tiny, max_w, BOARD_BG))
        return out

    def _clip_text(self, text, font, max_w_logical, color):
        """Render text truncated with an ellipsis so it fits max_w_logical
        (logical px). Returns a Surface."""
        if font.size(text)[0]/self.SS <= max_w_logical:
            return font.render(self.shape(text), True, color)
        ell = "\u2026"
        s = text
        while s and font.size(s + ell)[0]/self.SS > max_w_logical:
            s = s[:-1]
        return font.render(self.shape((s + ell) if s else ell), True, color)

    def _pref_checkbox(self, y, label, on, rtl, x=24, w=None):
        """Draw a compact checkbox row; returns the clickable Rect (the
        whole row - the label too)."""
        row = pygame.Rect(x, y, w or self.W-48, 38)
        self.screen.card((243, 236, 225), row, radius=10, shadow=False)
        cb = 22
        pl = self.f_tiny.render(self.shape(label), True, TEXT_DARK)
        if rtl:
            box = pygame.Rect(row.x+12, y+8, cb, cb)
            self.screen.blit(pl, (row.right-14-pl.get_width()/self.SS, y+12))
        else:
            box = pygame.Rect(row.right-12-cb, y+8, cb, cb)
            self.screen.blit(pl, (row.x+14, y+12))
        self.screen.rect(ACCENT if on else EMPTY_CELL, box, border_radius=5)
        if on:
            ck = self.f_tiny.render("\u2713", True, TEXT_LIGHT)
            self.screen.blit(ck, ck.get_rect(center=box.center))
        return row

    def _draw_live_card(self, y, row_h, rtl):
        """The live-record assist: one card, a key box for each slot, and
        over each box its target between two arrows that change it."""
        L = self.L
        row = pygame.Rect(24, y, self.W-48, row_h)
        self.screen.card((243, 236, 225), row, radius=12, shadow=True)
        bw, gap = 74, 8
        self.p_live_arrows = []
        boxes_w = len(LIVE_ACTIONS) * bw + (len(LIVE_ACTIONS) - 1) * gap
        bx0 = 34 if rtl else self.W - 40 - boxes_w
        avail = self.W - 40 - boxes_w - 24 - 16
        order = LIVE_ACTIONS[::-1] if rtl else LIVE_ACTIONS   # smallest first, in reading order
        by = y + row_h - 32 - 6
        for i, action in enumerate(order):
            box = pygame.Rect(bx0 + i * (bw + gap), by, bw, 32)
            code = self.profile()["map"].get(action)
            listening = (self.capturing_action == action)
            nm = key_display_name(code) if isinstance(code, int) else None
            disp = L("press_key") if listening else (nm or L("none"))
            self.screen.rect(ACCENT if listening else EMPTY_CELL, box, border_radius=8)
            col = TEXT_LIGHT if listening else (TEXT_DARK if nm else BOARD_BG)
            kt = self._clip_text(disp, self.f_tiny, bw - 6, col)
            self.screen.blit(kt, kt.get_rect(center=box.center))
            tg = self.f_tiny.render(str(self.live_target_of(action)), True, TEXT_DARK)
            tw, th = tg.get_width()/self.SS, tg.get_height()/self.SS
            # (a Rect to blit means its centre - so the corner, in logical px)
            self.screen.blit(tg, (box.centerx - tw/2, by - 1 - th))
            # drawn chevrons (text ones get mirrored in Hebrew): right = bigger
            cy = by - 1 - th/2
            for d in (-1, 1):
                cx = box.centerx + d * (tw/2 + 8)
                self.screen.polygon(TEXT_DARK, [(cx - 4*d, cy - 6), (cx + 4*d, cy),
                                                (cx - 4*d, cy + 6)])
                hit = pygame.Rect(0, 0, 20, 16); hit.center = (cx, cy)
                self.p_live_arrows.append((action, d, hit))
            self.p_rows.append((action, box))
        tt = self.f_small.render(self.shape(L("live_title")), True, TEXT_DARK)
        tg = self.f_tiny.render(self.shape(L("tap")), True, (110, 155, 110))
        lines = self._detail_lines(L("live_detail"), avail)
        if rtl:
            right = self.W - 40
            self.screen.blit(tt, (right - tt.get_width()/self.SS, y + 5))
            self.screen.blit(tg, (right - tt.get_width()/self.SS - 10 - tg.get_width()/self.SS, y + 7))
            for i, d in enumerate(lines):
                self.screen.blit(d, (right - d.get_width()/self.SS, y + 26 + 16*i))
        else:
            self.screen.blit(tt, (40, y + 5))
            self.screen.blit(tg, (40 + tt.get_width()/self.SS + 10, y + 7))
            for i, d in enumerate(lines):
                self.screen.blit(d, (40, y + 26 + 16*i))

    # ---- Cheaters' Refuge: the hidden assist configuration ----
    def draw_preferences(self):
        self._sync_lang(); self.screen.fill(BG); L = self.L; rtl = self.is_rtl()
        M = 24
        # header bar with cheeky title
        self.screen.rect(BOARD_BG, (0, 0, self.W, 64))
        title = self.f_med.render(self.shape(L("prefs_title")), True, TEXT_LIGHT)
        if rtl:
            self.screen.blit(title, (self.W-M-title.get_width()/self.SS, 18))
            self.p_back = Button((M,16,90,34), L("back"), self.f_small,
                                 base=BTN_BG, text_col=TEXT_LIGHT)
        else:
            self.screen.blit(title, (M,18))
            self.p_back = Button((self.W-M-90,16,90,34), L("back"), self.f_small,
                                 base=BTN_BG, text_col=TEXT_LIGHT)
        self.p_back.draw(self.screen)
        def lx(w): return (self.W-24-w/self.SS) if rtl else 24

        # cheeky subtitle under the header
        subt = self.f_tiny.render(self.shape(L("prefs_sub")), True, BOARD_BG)
        self.screen.blit(subt, (self.W/2-subt.get_width()/2/self.SS, 74))

        y = 104
        # Game mode (profile) selector — bigger, card-like
        # label and selector share the row without ever overlapping (the
        # label used to hide under the selector in Hebrew)
        lab = self.f_small.render(self.shape(L("game_mode")), True, TEXT_DARK)
        lw = lab.get_width()/self.SS
        self.screen.blit(lab, (lx(lab.get_width()), y+9))
        if rtl:
            sx0, sx1 = M, self.W - M - lw - 16
        else:
            sx0, sx1 = M + lw + 16, self.W - M
        self.p_prev = Button((sx0,y,42,40), "", self.f_small)
        self.p_next = Button((sx1-42,y,42,40), "", self.f_small)
        self.p_prev.draw(self.screen); self.p_next.draw(self.screen)
        # drawn chevrons: text '<' '>' get mirrored by Hebrew shaping
        for btn, d in ((self.p_prev, -1), (self.p_next, 1)):
            cx, cy = btn.rect.center
            self.screen.polygon(TEXT_LIGHT, [(cx - 4*d, cy - 8), (cx + 5*d, cy),
                                             (cx - 4*d, cy + 8)])
        namebox = pygame.Rect(sx0+48,y,sx1-sx0-96,40)
        self.screen.card(EMPTY_CELL, namebox, radius=10, shadow=False)
        nt = self.f_small.render(self.shape(self.mode_name()), True, TEXT_DARK)
        self.screen.blit(nt, nt.get_rect(center=namebox.center))
        y += 58
        # two checkboxes, side by side: keep cheats between sessions / count
        # cheats in best (in reading order)
        half = (self.W - 48 - 8) // 2
        first, second = (24 + half + 8, 24) if rtl else (24, 24 + half + 8)
        self.p_persist = self._pref_checkbox(
            y, L("persist_cheats"), self.cfg.get("persist_cheats", False), rtl,
            first, half)
        self.p_countbest = self._pref_checkbox(
            y, L("count_best"), self.cfg.get("count_cheats_in_best", False), rtl,
            second, half)
        y += 50
        lab = self.f_small.render(self.shape(L("assist_keys")), True, TEXT_DARK)
        self.screen.blit(lab, (lx(lab.get_width()), y)); y += 30

        # spread the assist rows over the remaining vertical space
        self.p_rows = []; acts = self.L("actions"); details = self.L("action_detail")
        remaining = self.H - y - 40
        cards = [a for a in ACTION_KEYS if a not in LIVE_ACTIONS] + ["live"]
        row_step = max(54, remaining // len(cards))
        row_h = min(68, row_step - 7)
        for action in cards:
            if action == "live":
                self._draw_live_card(y, row_h, rtl); y += row_step
                continue
            row = pygame.Rect(24, y, self.W-48, row_h)
            self.screen.card((243, 236, 225), row, radius=12, shadow=True)
            desc = acts[action]
            detail = details.get(action, "")
            tag = L("hold") if action in HOLD_ACTIONS else L("tap")
            tagcol = ACCENT if action in HOLD_ACTIONS else (110, 155, 110)
            code = self.profile()["map"].get(action)
            listening = (self.capturing_action == action)
            if listening:
                cur_disp = L("press_key")
            else:
                nm = key_display_name(code) if isinstance(code, int) else None
                cur_disp = nm if nm else L("none")
            has_key = isinstance(code, int)
            kbw = 118
            keybox = pygame.Rect(0, y+(row_h-34)//2, kbw, 34)
            # the text column must never run under the key box
            text_pad = 16
            title_y = y + 5          # two lines of detail fit a 64 px row
            detail_y = y + 26
            # available width for the text column (between edge and key box)
            avail = self.W - 40 - kbw - 24 - text_pad
            if rtl:
                keybox.x = 34
                text_right = self.W - 40
                # title
                tt = self.f_small.render(self.shape(desc), True, TEXT_DARK)
                self.screen.blit(tt, (text_right-tt.get_width()/self.SS, title_y))
                # tag pill just left of the title
                tg = self.f_tiny.render(self.shape(tag), True, tagcol)
                tgx = text_right - tt.get_width()/self.SS - 10 - tg.get_width()/self.SS
                self.screen.blit(tg, (tgx, title_y+2))
                # detail (clipped to avail width)
                for i, dsurf in enumerate(self._detail_lines(detail, avail)):
                    self.screen.blit(dsurf, (text_right-dsurf.get_width()/self.SS, detail_y + 16*i))
            else:
                keybox.x = self.W-40-kbw
                tt = self.f_small.render(self.shape(desc), True, TEXT_DARK)
                self.screen.blit(tt, (40, title_y))
                tg = self.f_tiny.render(self.shape(tag), True, tagcol)
                self.screen.blit(tg, (40+tt.get_width()/self.SS+10, title_y+2))
                for i, dsurf in enumerate(self._detail_lines(detail, avail)):
                    self.screen.blit(dsurf, (40, detail_y + 16*i))
            box_col = ACCENT if listening else EMPTY_CELL
            self.screen.rect(box_col, keybox, border_radius=8)
            txt_col = (TEXT_LIGHT if listening else
                       (TEXT_DARK if has_key else BOARD_BG))
            kt = self.f_tiny.render(self.shape(cur_disp), True, txt_col)
            self.screen.blit(kt, kt.get_rect(center=keybox.center))
            self.p_rows.append((action, keybox)); y += row_step
        note = self.f_tiny.render(self.shape(L("click_to_set")), True, BOARD_BG)
        self.screen.blit(note, (self.W/2-note.get_width()/2/self.SS, self.H-28))

        # --- Confession dialog overlay ---
        if self.confessing:
            self._draw_confession()
        # --- Praise dialog overlay (chose to stop cheating) ---
        if self.praising:
            self._draw_praise()

    def _draw_confession(self):
        L = self.L
        # dim the screen
        dim = pygame.Surface(self._render_surf.get_size(), pygame.SRCALPHA)
        dim.fill((30, 26, 22, 180))
        self.screen.surf.blit(dim, (0, 0))
        # dialog box
        dw, dh = 400, 240
        dx, dy = (self.W-dw)//2, (self.H-dh)//2
        self.screen.rect(BG, (dx, dy, dw, dh), border_radius=16)
        self.screen.rect(ACCENT, (dx, dy, dw, 6), border_radius=6)
        cx = self.W//2
        t = self.f_med.render(self.shape(L("confess_title")), True, TEXT_DARK)
        self.screen.blit(t, (cx-t.get_width()/2/self.SS, dy+22))
        b = self.f_small.render(self.shape(L("confess_body")), True, TEXT_DARK)
        self.screen.blit(b, (cx-b.get_width()/2/self.SS, dy+64))
        ln = self.f_small.render(self.shape(L("confess_line")), True, ACCENT)
        self.screen.blit(ln, (cx-ln.get_width()/2/self.SS, dy+96))
        # buttons
        yesw = self.f_small.size(L("confess_yes"))[0]/self.SS + 40
        now  = self.f_small.size(L("confess_no"))[0]/self.SS + 40
        gap = 16
        total = yesw + now + gap
        bx = cx - total/2
        by = dy + dh - 64
        yx, nx = (bx+now+gap, bx) if self.is_rtl() else (bx, bx+yesw+gap)   # reading order
        self.cf_yes = Button((yx, by, yesw, 46), L("confess_yes"),
                             self.f_small, base=BTN_BG, text_col=TEXT_LIGHT)
        self.cf_no = Button((nx, by, now, 46), L("confess_no"),
                            self.f_small, base=ACCENT, text_col=TEXT_LIGHT)
        self.cf_yes.draw(self.screen); self.cf_no.draw(self.screen)

    def _draw_praise(self):
        L = self.L
        GREEN = (60, 170, 110)
        dim = pygame.Surface(self._render_surf.get_size(), pygame.SRCALPHA)
        dim.fill((22, 34, 26, 180))
        self.screen.surf.blit(dim, (0, 0))
        dw = 420
        # the body wraps inside the box (the English one ran out of it)
        body = self._wrap(L("praise_body"), self.f_small, dw - 48)
        body2 = self._wrap(L("praise_body2"), self.f_tiny, dw - 48)
        dh = 250 + 26 * (len(body) - 1) + 20 * (len(body2) - 1)
        dx, dy = (self.W-dw)//2, (self.H-dh)//2
        self.screen.rect(BG, (dx, dy, dw, dh), border_radius=16)
        self.screen.rect(GREEN, (dx, dy, dw, 6), border_radius=6)
        cx = self.W//2
        # green check circle
        self.screen.circle(GREEN, (cx, dy+46), 22)
        ck = self.f_med.render("\u2713", True, TEXT_LIGHT)
        self.screen.blit(ck, ck.get_rect(center=(cx, dy+46)))
        t = self.f_med.render(self.shape(L("praise_title")), True, GREEN)
        self.screen.blit(t, (cx-t.get_width()/2/self.SS, dy+78))
        y = dy + 118
        for ln in body:
            b = self.f_small.render(self.shape(ln), True, TEXT_DARK)
            self.screen.blit(b, (cx-b.get_width()/2/self.SS, y)); y += 26
        y += 2
        for ln in body2:
            b2 = self.f_tiny.render(self.shape(ln), True, BOARD_BG)
            self.screen.blit(b2, (cx-b2.get_width()/2/self.SS, y)); y += 20
        okw = self.f_small.size(L("praise_ok"))[0]/self.SS + 60
        self.pr_ok = Button((cx-okw/2, dy+dh-58, okw, 46), L("praise_ok"),
                            self.f_small, base=GREEN, text_col=TEXT_LIGHT)
        self.pr_ok.draw(self.screen)

    def start_key_capture(self, action):
        """Enter listening mode: the next key pressed becomes this action's key."""
        self.capturing_action = action

    def assign_captured_key(self, keycode):
        """Assign a captured key to the action currently being configured."""
        action = self.capturing_action
        self.capturing_action = None
        if action is None:
            return
        if keycode == pygame.K_ESCAPE:
            return  # cancel, keep existing
        if keycode == pygame.K_BACKSPACE or keycode == pygame.K_DELETE:
            self.profile()["map"].pop(action, None)  # clear binding
            self.cheat_dirty = True; return
        if keycode in RESERVED_KEYS:
            return  # can't bind gameplay keys
        # remove this key from any other action in this profile (no duplicates)
        for a in list(self.profile()["map"].keys()):
            if self.profile()["map"].get(a) == keycode:
                self.profile()["map"].pop(a, None)
        self.profile()["map"][action] = keycode
        # NOTE: not saved to disk yet - requires "confession" on leaving.
        self.cheat_dirty = True

    def handle_event(self, e):
        self._force_draw = True            # any input (or a window uncovered): redraw
        if _TRACE_INPUT and e.type == pygame.KEYDOWN:
            _trace("keydown %s" % pygame.key.name(e.key))
        if e.type==pygame.QUIT: self.running = False; return
        if e.type == getattr(pygame, "WINDOWFOCUSGAINED", -1):
            self.hotkeys.suppress(); return
        if e.type == getattr(pygame, "WINDOWFOCUSLOST", -1):
            self.hotkeys.restore(); return
        if e.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP,
                      pygame.MOUSEMOTION) and self.view_scale != 1.0:
            # the UI is laid out in logical units; the window is scaled
            d = dict(e.dict)
            d["pos"] = (e.pos[0] / self.view_scale, e.pos[1] / self.view_scale)
            e = pygame.event.Event(e.type, d)
        if self.state=="game": self._game_ev(e)
        elif self.state=="settings": self._settings_ev(e)
        elif self.state=="preferences": self._preferences_ev(e)
        elif self.state=="puzzle": self._puzzle_ev(e)
        elif self.state=="pilot_task": self._task_ev(e)
        elif self.state=="pilot": self._pilot_panel_ev(e)
    def _game_ev(self, e):
        if self._confirm:                     # the pilot's invitation
            self._confirm_ev(e); return
        if self._link_flying:
            # the pilot's window flies: a click on the board, a move key or
            # Esc takes the wheel (and is not a move); a click on the plane
            # brings its window back; any other button takes the wheel and
            # does its own thing
            if e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                if self.pilot_box.collidepoint(e.pos):
                    self.open_pilot(); return
                self._link_take_wheel()
                if self._on_board(e.pos):
                    return
            elif e.type == pygame.KEYDOWN:
                if e.key in (pygame.K_ESCAPE, pygame.K_LEFT, pygame.K_RIGHT, pygame.K_UP,
                             pygame.K_DOWN, pygame.K_a, pygame.K_d, pygame.K_w, pygame.K_s):
                    self._link_take_wheel(); return
                if self.taps_for_key(e.key):
                    self._link_take_wheel()
            elif e.type == pygame.MOUSEBUTTONUP:
                self._drag_from = None
                return
        if self.pilot.running:
            # the player takes the wheel: a click on the pilot or its stop
            # button, a move key or Esc stops it (and is not a move); any
            # other button stops it and does its own thing
            if e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                pace_btn = getattr(self, "pilot_pace_btn", None)
                if pace_btn and pace_btn.collidepoint(e.pos):
                    self._cycle_pace(+1); return       # faster/slower - it flies on
                stop_btn = getattr(self, "pilot_stop_btn", None)
                if self.pilot_box.collidepoint(e.pos) or (stop_btn and stop_btn.collidepoint(e.pos)):
                    self.pilot_stop(); return
                self.pilot_stop()
                if self._on_board(e.pos):
                    return
            elif e.type == pygame.KEYDOWN:
                if e.key in (pygame.K_ESCAPE, pygame.K_LEFT, pygame.K_RIGHT, pygame.K_UP,
                             pygame.K_DOWN, pygame.K_a, pygame.K_d, pygame.K_w, pygame.K_s):
                    self.pilot_stop(); return
                if self.taps_for_key(e.key):
                    self.pilot_stop()
                elif e.key in (pygame.K_PLUS, pygame.K_KP_PLUS, pygame.K_EQUALS):
                    self._cycle_pace(+1, wrap=False); return
                elif e.key in (pygame.K_MINUS, pygame.K_KP_MINUS):
                    self._cycle_pace(-1, wrap=False); return
            elif e.type == pygame.MOUSEBUTTONUP:
                self._drag_from = None
                return
        if e.type==pygame.MOUSEBUTTONDOWN and e.button==1:
            if getattr(self, "pilot_box", None) and self.pilot_box.collidepoint(e.pos):
                self.open_pilot(); return
            ob = self.overlay_buttons
            if "keep" in ob and ob["keep"].hit(e.pos):
                self.keep_going = True; self._save_game(force=True); return
            if "new" in ob and ob["new"].hit(e.pos):
                self.new_game(); return
            if self.game_buttons["settings"].hit(e.pos): self.state="settings"; return
            if self.game_buttons["puzzles"].hit(e.pos): self.enter_puzzles(); return
            if getattr(self,"update_badge",None) and self.update_badge.collidepoint(e.pos):
                self.state="settings"; return
            if self.refresh_box.collidepoint(e.pos): self.new_game(); return
            if self.sel_up.collidepoint(e.pos):
                self._change_grid(+1); return
            if self.sel_down.collidepoint(e.pos):
                self._change_grid(-1); return
            if self.sel_box.collidepoint(e.pos):
                self._change_grid(+1); return
            if self.icon_sound.collidepoint(e.pos):
                self.cfg["sound"] = not self.cfg["sound"]; save_config(self.cfg); return
            if self.icon_mode.collidepoint(e.pos):
                self.cfg["infinite"] = not self.cfg["infinite"]
                save_config(self.cfg)
                if self.cfg["infinite"]: self.keep_going = True
                return
            # not on a button: maybe the start of a drag. A mouse drag plays
            # like a swipe - and so does a finger on a touch screen, which
            # Windows hands over as the very same mouse events
            self._drag_from = e.pos
        elif e.type==pygame.MOUSEBUTTONUP and e.button==1:
            start, self._drag_from = getattr(self, "_drag_from", None), None
            d = drag_direction(start, e.pos)
            if d:
                self.handle_move(d)
        elif e.type==pygame.KEYDOWN:
            taps = self.taps_for_key(e.key)
            if taps:
                for a in taps: self.do_tap_action(a)
                return
            # Game over -> Enter starts a fresh game
            if not self.board.can_move() and e.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.new_game(); return
            # Win screen (non-infinite) -> Enter keeps going
            if self.won and not self.keep_going and e.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
                self.keep_going = True; self._save_game(force=True); return
            if e.key in (pygame.K_LEFT,pygame.K_a): self.handle_move("left")
            elif e.key in (pygame.K_RIGHT,pygame.K_d): self.handle_move("right")
            elif e.key in (pygame.K_UP,pygame.K_w): self.handle_move("up")
            elif e.key in (pygame.K_DOWN,pygame.K_s): self.handle_move("down")

    # ==================================================================
    #  The pilot (pilot2049): an icon on the game screen opens its panel -
    #  autopilot, one move, moving a tile (a sketch of the board: drag a
    #  tile to its target), and its settings. It decides; the game moves.
    # ==================================================================
    def _pilot_opts(self):
        c = self.cfg
        return {"mode": c.get("pilot_mode", "auto"), "corner": c.get("pilot_corner", "bottom_right"),
                "chain": c.get("pilot_chain", "any"), "guard": c.get("pilot_guard", True),
                "relocate": c.get("pilot_relocate", True)}

    def _pilot_pace(self):
        return pilotmod.PACES.get(self.cfg.get("pilot_pace", "normal"), 0.18)

    def task_possible(self):
        return pilotmod.engine_ok(self.board.grid) and self.board.can_move()

    def pilot_auto(self, limit=None):
        """The autopilot: until stopped, or `limit` moves (pilot_one)."""
        if not self.board.can_move():
            return
        if self.won and not self.keep_going:
            self.keep_going = True             # it plays on past 2048
        self.pilot.start_auto(self._pilot_opts(), limit=limit)
        self._pilot_ready_at = time.monotonic() + (0.05 if limit else 0.25)
        self._drag_from = None

    def pilot_one(self):
        """One move by the pilot; the wheel stays with the player."""
        self.pilot_auto(limit=1)

    def pilot_stop(self):
        """The player took the wheel."""
        n, kind = self.pilot.moves, self.pilot.kind
        self.pilot.stop("stopped")
        if kind == "auto" and n >= 5:
            self.toast = [self.L("pilot_stopped").format(n=n), 140]
        self._drag_from = None

    def _pilot_step(self):
        p = self.pilot
        if not p.running:
            if self._link_flying:
                return                    # the pilot's window flies: the coach waits as well
            if self._coach_behind and not self.animating:
                self._coach_behind = False
                self._board_changed("resync")      # the coach looks again
            return
        if self.state != "game":
            p.stop("left"); return             # leaving the game screen lands it
        if not self.board.can_move():
            p.stop("over"); return             # the game-over strip says the rest
        if self.won and not self.keep_going:
            p.stop("won"); return
        now = time.monotonic()
        if self.animating:
            self._pilot_ready_at = now + self._pilot_pace()
            return
        if now < self._pilot_ready_at:
            return
        t0 = time.perf_counter()
        r = p.tick(self.board.grid)
        if _TRACE_INPUT and time.perf_counter() - t0 > 0.02:
            _trace("pilot tick %.0f ms" % ((time.perf_counter() - t0) * 1000))
        if r is None:
            return
        if r[0] == "move":
            t0 = time.perf_counter()
            self.handle_move(brain.DIR_NAMES[r[1]], by_pilot=True)
            if _TRACE_INPUT and time.perf_counter() - t0 > 0.02:
                _trace("pilot move %.0f ms" % ((time.perf_counter() - t0) * 1000))
            if not self.animating:             # it did not move: never loop on it
                p.stop("error"); self._pilot_said("error")
        else:
            self._pilot_said(r[1])

    def _pilot_said(self, status):
        """How a run ended, in a word to the player."""
        if self.pilot.status is None:
            self.pilot.status = status
        v = self.pilot.value
        msg = {"done": "task_done", "unsafe": "task_unsafe", "stuck": "task_stuck",
               "lost": "task_lost", "error": "task_error"}.get(status)
        if msg:
            self.toast = [self.L(msg).format(v=v), 200]

    # ---- the pilot's own window: "2049 Pilot.exe", driven over a pipe ----
    def open_pilot(self):
        """The plane: the pilot's own window - opened, or brought back. On a
        bigger board, or without the pilot's file, the panel in the game."""
        if self.board.size == 4:
            lk = self.plink
            if lk is not None and lk.alive:
                lk.send("show"); return
            exe = pilotlink.find_exe(getattr(sys, "_MEIPASS", None), app_dir())
            if exe:
                try:
                    hwnd = pygame.display.get_wm_info().get("window")
                    self.plink = pilotlink.PilotLink(exe, hwnd, font=resource_path("Rubik-Bold.ttf"),
                                                     env=independent_env(), wake=self._wake_loop,
                                                     lang=self.cfg.get("language", "he"))
                except Exception:
                    self.plink = None
                if self.plink is not None:
                    self._link_sig = self._link_cfg_sent = self._link_move = None
                    self._link_flying = False
                    return
        self.enter_pilot_panel("game")

    @staticmethod
    def _wake_loop():
        """From the link's reader: a line came in - the loop looks now."""
        try:
            pygame.event.post(pygame.event.Event(pygame.USEREVENT, {"pilot_link": True}))
        except Exception:
            pass

    def _link_close(self):
        lk, self.plink = self.plink, None
        self._link_flying = self._link_landing = False
        self._link_move = None
        if lk is not None:
            lk.close()

    def _link_state(self):
        if self.board.size != 4:
            return "small"
        if self.state != "game":
            return "away"                 # the settings, a puzzle...: it waits
        if not self.board.can_move():
            return "over"
        if self.won and not self.keep_going:
            return "won"
        return "play"

    def _link_cfg_line(self):
        c = self.cfg
        return "cfg mode=%s corner=%s chain=%s pace=%s lang=%s" % (
            c.get("pilot_mode", "auto"), c.get("pilot_corner", "bottom_right"),
            c.get("pilot_chain", "any"), c.get("pilot_pace", "normal"), c.get("language", "he"))

    def _link_apply_cfg(self, words):
        """Its settings changed in its window: the game keeps them."""
        known = {"mode": ("pilot_mode", pilotmod.MODES), "corner": ("pilot_corner", pilotmod.CORNERS),
                 "chain": ("pilot_chain", pilotmod.CHAINS), "pace": ("pilot_pace", tuple(pilotmod.PACES))}
        changed = False
        for w in words:
            k, _, v = w.partition("=")
            if k == "mode":
                v = pilotmod.OLD_MODES.get(v, v)         # a pilot from before: its four modes
            if k in known and v in known[k][1] and self.cfg.get(known[k][0]) != v:
                self.cfg[known[k][0]] = v
                changed = True
        if changed:
            save_config(self.cfg)
        self._link_cfg_sent = self._link_cfg_line()

    def _link_take_wheel(self):
        """The player plays: the pilot stops, quietly (no word on the screen -
        it may be flying while someone watches)."""
        if self.plink is not None:
            self.plink.send("stop")
        self._link_flying = self._link_landing = False
        self._link_move = None
        self._drag_from = None

    def _link_msg(self, m):
        k = m[0]
        if k == "move" and len(m) >= 3:
            try:
                seq = int(m[1])
            except ValueError:
                return
            if seq == self._link_seq and m[2] in brain.DIR_NAMES:
                self._link_move = (seq, m[2])
        elif k == "flying":
            on = len(m) > 1 and m[1] == "1"
            if not on and len(m) > 2 and m[2] == "done" and self._link_flying and self._link_move is not None:
                # "one move": its move came a moment before this - it is made
                # at the pace, and only then does the pilot land
                self._link_landing = True
                self._force_draw = True
                return
            self._link_flying, self._link_move, self._link_landing = on, None, False
            if on:
                self._drag_from = None
                if self.state == "game" and self.won and not self.keep_going:
                    self.keep_going = True        # it plays on past 2048
                    self._save_game(force=True)
                self._link_ready_at = time.monotonic() + 0.05
        elif k == "cfg":
            self._link_apply_cfg(m[1:])
        elif k == "task":
            if self.state == "game":
                self.enter_task()
        elif k == "newgame":
            if self.state == "game":
                self.new_game()
        elif k == "bye":
            self._link_flying = self._link_landing = False
        elif k == "ready":
            # a test with no mouse (the weak computer): with TWENTY49_PILOT_FLY
            # the game opens it by itself, and it flies once it has the board
            self._link_fly_asked = bool(os.environ.get("TWENTY49_PILOT_FLY"))
        self._force_draw = True

    def _link_step(self):
        """Every frame: what the pilot said, the board when it settles, and
        its move when the pace allows."""
        lk = self.plink
        if lk is None:
            if (not self._link_env_opened and self.state == "game"
                    and os.environ.get("TWENTY49_PILOT_FLY")):
                # a test with no mouse asks for it by name (a clean config has it
                # off): open it once, it flies
                self._link_env_opened = True
                self.open_pilot()
            return
        for m in lk.poll():
            self._link_msg(m)
        if not lk.alive:
            self.plink = None
            self._link_flying = self._link_landing = False
            self._link_move = None
            return
        cl = self._link_cfg_line()
        if cl != self._link_cfg_sent:             # changed here (the settings page)
            lk.send(cl)
            self._link_cfg_sent = cl
        if not self.animating:
            st = self._link_state()
            sig = (st, tuple(map(tuple, self.board.grid)), self.board.score)
            if sig != self._link_sig:
                self._link_sig = sig
                self._link_seq += 1
                self._link_move = None
                vals = ",".join(str(v) for row in self.board.grid for v in row)
                lk.send("board %d %s %d %s" % (self._link_seq, vals, self.board.score, st))
        if self._link_fly_asked and self._link_sig is not None:
            self._link_fly_asked = False
            lk.send("fly")
        if not self._link_flying:
            return
        if self._link_landing and self._link_move is None and not self.animating:
            self._link_flying = self._link_landing = False      # "one move" made: landed
            return
        now = time.monotonic()
        if self.animating:
            self._link_ready_at = now + self._pilot_pace()
            return
        mv = self._link_move
        if mv is None or now < self._link_ready_at:
            return
        self._link_move = None
        if mv[0] != self._link_seq or self._link_state() != "play":
            return
        self.handle_move(mv[1], by_pilot=True)
        if not self.animating:                    # it did not move: never loop on it
            self._link_take_wheel()

    def _on_board(self, pos):
        bx, by, bp, _, _ = self.board_geometry()
        return pygame.Rect(bx, by, bp, bp).collidepoint(pos)

    # ---- the icon: a sunset square with a spark - the AI's mark ----
    _PILOT_TOP, _PILOT_BOT = (255, 150, 84), (126, 92, 236)

    def _pilot_square(self, w, h, radius):
        """A gradient tile (cached per size): soft orange into violet."""
        key = (round(w * self.SS), round(h * self.SS), radius)
        cache = self.__dict__.setdefault("_pilot_sq", {})
        surf = cache.get(key)
        if surf is None:
            W_, H_ = key[0], key[1]
            g = pygame.Surface((2, 2), pygame.SRCALPHA)
            a, b = self._PILOT_TOP, self._PILOT_BOT
            mid = tuple((x + y) // 2 for x, y in zip(a, b))
            g.set_at((0, 0), a); g.set_at((1, 0), mid); g.set_at((0, 1), mid); g.set_at((1, 1), b)
            surf = pygame.transform.smoothscale(g, (W_, H_)).convert_alpha()
            mask = pygame.Surface((W_, H_), pygame.SRCALPHA)
            pygame.draw.rect(mask, (255, 255, 255, 255), (0, 0, W_, H_),
                             border_radius=int(radius * self.SS))
            surf.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
            cache[key] = surf
        return surf

    def _spark(self, cx, cy, R, col, turn=0.0, waist=0.3):
        """A four-point spark (the AI mark): long points, a thin waist."""
        pts = []
        for i in range(8):
            ang = turn + math.pi / 4 * i - math.pi / 2
            r = R if i % 2 == 0 else R * waist
            pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
        self.screen.polygon(col, pts)

    PLANE_BG, PLANE_BG_H = (143, 122, 102), (124, 104, 86)

    def _plane(self, rect, sparkle=True):
        """A paper plane, flying up to the reading end, and (small, by its
        tail) a little spark - the clever part, not the main thing."""
        x, y, w, h = rect.x, rect.y, rect.w, rect.h
        flip = self.is_rtl()

        def P(u, v):
            return (x + w * ((1 - u) if flip else u), y + h * v)
        nose, wing, fold = P(.90, .14), P(.08, .46), P(.40, .58)
        self.screen.polygon((255, 255, 255), [nose, wing, fold])
        self.screen.polygon((226, 216, 204), [nose, fold, P(.60, .90)])
        self.screen.polygon((190, 175, 158), [fold, P(.42, .80), P(.52, .70)])
        if sparkle:
            cx, cy = P(.20, .20)
            self._spark(cx, cy, w * 0.13, (237, 194, 46), 0.0, 0.32)

    def _pilot_png(self, w, h, dark=False):
        """The pilot's icon (pilot_icon.png - drawn large and smooth by
        tools/make_pilot_icon.py), shrunk to the screen's own pixels, the
        plane flying to the reading end. None if the file is missing."""
        key = (round(w * self.SS), round(h * self.SS), self.is_rtl(), dark)
        cache = self.__dict__.setdefault("_pilot_png_cache", {})
        if key not in cache:
            src = self.__dict__.get("_pilot_png_src")
            if src is None:
                try:
                    src = pygame.image.load(resource_path("pilot_icon.png")).convert_alpha()
                except Exception:
                    src = False
                self._pilot_png_src = src
            if not src:
                cache[key] = None
            else:
                im = pygame.transform.smoothscale(src, (max(1, key[0]), max(1, key[1])))
                if key[2]:
                    im = pygame.transform.flip(im, True, False)
                if dark:
                    im = im.copy()
                    im.fill((222, 222, 222), special_flags=pygame.BLEND_RGB_MULT)
                cache[key] = im
        return cache[key]

    def _pilot_icon(self, rect, running, hover=False):
        if running:                                   # the in-game pilot flies: a soft halo
            k = 0.5 + 0.5 * math.sin(time.monotonic() * 4)
            self.screen.rect((214, 196, 168), rect.inflate(6 + 3 * k, 6 + 3 * k), 2, border_radius=12)
        mp = None if (self._behind or not hover) else self._mouse_logical()
        hot = mp is not None and rect.collidepoint(mp)
        im = self._pilot_png(rect.w, rect.h, dark=hot)
        if im is not None:
            self.screen.blit_topleft_scaled(im, (rect.x, rect.y))
            return
        self.screen.rect(self.PLANE_BG_H if hot else self.PLANE_BG, rect, border_radius=max(6, rect.w // 5))
        self._plane(rect.inflate(-rect.w * 0.12, -rect.h * 0.12))

    # ---- while it flies: a strip where the tip goes - what it does, its
    #      pace (a click changes it on the fly) and a stop ----
    def _draw_pilot_chip(self):
        L = self.L; rtl = self.is_rtl()
        bx0, by0, board_px, _, _ = self.board_geometry()
        p = self.pilot
        txt = (L("pilot_moving").format(v=p.value, n=p.moves) if p.kind == "task"
               else L("pilot_playing").format(n=p.moves))
        tt = self.f_tiny.render(self.shape(txt), True, TEXT_DARK)
        st = self.f_tiny.render(self.shape(L("pilot_stop")), True, TEXT_LIGHT)
        tw, sw = tt.get_width() / self.SS, st.get_width() / self.SS
        pw = 44
        bw = min(self.W - 48, 10 + 22 + 10 + tw + 14 + pw + 6 + sw + 24 + 8)
        bh = 36
        x = self.W / 2 - bw / 2
        y = by0 + board_px + 8
        card = pygame.Rect(x, y, bw, bh)
        self.screen.card((243, 238, 252), card, radius=10, shadow=True)
        self.screen.rect((190, 172, 240), card, 1.5, border_radius=10)
        stop = pygame.Rect(0, y + 5, sw + 24, bh - 10)
        pace = pygame.Rect(0, y + 5, pw, bh - 10)
        badge = pygame.Rect(0, y + 7, 22, 22)
        if rtl:
            badge.right = card.right - 10; stop.x = card.x + 5; pace.x = stop.right + 6
            self.screen.blit(tt, (badge.x - 10 - tw, y + 9))
        else:
            badge.x = card.x + 10; stop.right = card.right - 5; pace.right = stop.x - 6
            self.screen.blit(tt, (badge.right + 10, y + 9))
        im = self._pilot_png(badge.w, badge.h)
        if im is not None:
            self.screen.blit_topleft_scaled(im, (badge.x, badge.y))
        else:
            self.screen.rect(self.PLANE_BG, badge, border_radius=6)
            self._plane(badge.inflate(-4, -4), sparkle=False)
        mp = None if self._behind else self._mouse_logical()
        on = lambda r: mp is not None and r.collidepoint(mp)
        # the pace: one, two or three chevrons
        self.screen.rect((220, 210, 248) if on(pace) else (232, 225, 250), pace, border_radius=6)
        n = {"calm": 1, "normal": 2, "fast": 3}.get(self.cfg.get("pilot_pace", "normal"), 2)
        for k in range(3):
            cx = pace.centerx - 9 + 9 * k
            col = (126, 92, 236) if k < n else (200, 190, 238)
            self.screen.line(col, (cx - 3, pace.centery - 5), (cx + 2, pace.centery), 2.5)
            self.screen.line(col, (cx + 2, pace.centery), (cx - 3, pace.centery + 5), 2.5)
        self.screen.rect((120, 101, 84) if on(stop) else BTN_BG, stop, border_radius=6)
        self.screen.blit(st, (stop.centerx - sw / 2, stop.y + 4))
        self.pilot_stop_btn = stop
        self.pilot_pace_btn = pace
        self._chip_live = (stop, pace)            # for the hover, this frame

    def _cycle_pace(self, step, wrap=True):
        """The pilot's pace, one step: the chip's button goes round, the
        + and - keys stop at the ends. It takes effect at the next move."""
        order = self.PP_PACES
        cur = self.cfg.get("pilot_pace", "normal")
        i = order.index(cur) if cur in order else 1
        j = (i + step) % len(order) if wrap else max(0, min(len(order) - 1, i + step))
        if order[j] != cur:
            self.cfg["pilot_pace"] = order[j]; save_config(self.cfg)

    def _pilot_hover(self):
        """On the game screen, under the mouse: the pilot's icon says what it
        is (or that a click stops it), the pace button what it does; the hand
        over both and over the stop."""
        live, self._chip_live = getattr(self, "_chip_live", None), None
        if self._behind:
            return
        mp = self._mouse_logical()
        box = getattr(self, "pilot_box", None)
        if mp is None or getattr(self, "_drag_from", None) is not None:
            self._set_hand(False); return
        hand = False
        if box is not None and box.collidepoint(mp):
            hand = True
            self._bubble(self.L("pilot_tip_stop" if self.pilot.running else "pilot_tip"),
                         box.centerx, box.bottom)
        elif live:
            stop, pace = live
            hand = stop.collidepoint(mp) or pace.collidepoint(mp)
            if pace.collidepoint(mp):
                lab = {"calm": "ps_calm", "fast": "ps_quick"}.get(self.cfg.get("pilot_pace"), "ps_normal")
                self._bubble(self.L("pilot_pace_tip").format(p=self.L(lab)), pace.centerx, pace.y, above=True)
        self._set_hand(hand)

    # ---- the task window: a sketch of the board, drag a tile to its target ----
    def enter_task(self):
        if not self.task_possible():
            return
        self._finish_now()
        self._task_src = self._task_dst = None
        self._task_drag = None
        self._task_corner = False
        self.state = "pilot_task"

    def _task_geometry(self):
        card = pygame.Rect(40, 118, self.W - 80, 530)
        side = 300
        gap = 10
        cell = (side - 5 * gap) / 4
        bx = self.W / 2 - side / 2
        by = card.y + 96
        return card, bx, by, side, gap, cell

    def _task_cell_rect(self, i):
        _, bx, by, side, gap, cell = self._task_geometry()
        r, c = divmod(i, 4)
        return pygame.Rect(bx + gap + c * (cell + gap), by + gap + r * (cell + gap), cell, cell)

    def _task_cell_at(self, pos):
        for i in range(16):
            if self._task_cell_rect(i).inflate(8, 8).collidepoint(pos):
                return i
        return None

    def _veil_screen(self):
        surf = self._render_surf
        if self._veil is None or self._veil.get_size() != surf.get_size():
            self._veil = pygame.Surface(surf.get_size(), pygame.SRCALPHA)
            self._veil.fill((70, 58, 46, 120))
        surf.blit(self._veil, (0, 0))

    def _sketch_tile(self, value, rect, lifted=False):
        """A tile as the board shows it - its own colour and number colour
        (a pale 'pencil' tint made the sketch look like another board)."""
        if value:
            if lifted:
                self.screen.rect((150, 130, 110), rect.move(2, 3), border_radius=9)
            self.screen.rect(tile_color(value), rect, border_radius=9)
            f = self.f_med if value < 1000 else self.f_small if value < 10000 else self.f_tiny
            t = f.render(str(value), True, tile_text_color(value))
            self.screen.blit(t, (rect.centerx - t.get_width() / 2 / self.SS,
                                 rect.centery - t.get_height() / 2 / self.SS))
        else:
            self.screen.rect((206, 196, 184), rect, 1.5, border_radius=9)

    def _arrow(self, a, b, col):
        """A curved arrow from a to b (the way the tile goes)."""
        ax, ay = a; bx, by = b
        d0 = max(1.0, math.hypot(bx - ax, by - ay))
        bx, by = bx - (bx - ax) / d0 * 16, by - (by - ay) / d0 * 16
        mx, my = (ax + bx) / 2, (ay + by) / 2
        dx, dy = bx - ax, by - ay
        L_ = max(1.0, math.hypot(dx, dy))
        cx, cy = mx - dy / L_ * min(40, L_ * 0.25), my + dx / L_ * min(40, L_ * 0.25)
        pts = []
        for i in range(21):
            t = i / 20
            x = (1 - t) ** 2 * ax + 2 * (1 - t) * t * cx + t * t * bx
            y = (1 - t) ** 2 * ay + 2 * (1 - t) * t * cy + t * t * by
            pts.append((x, y))
        for p0, p1 in zip(pts[:-3], pts[1:-2]):
            self.screen.line(col, p0, p1, 4)
        ex, ey = pts[-1]; px, py = pts[-4]
        ang = math.atan2(ey - py, ex - px)
        head = [(ex, ey), (ex - 15 * math.cos(ang - 0.45), ey - 15 * math.sin(ang - 0.45)),
                (ex - 15 * math.cos(ang + 0.45), ey - 15 * math.sin(ang + 0.45))]
        self.screen.polygon(col, head)

    def draw_task(self):
        if self.state != "pilot_task":
            return
        self.state = "game"                   # the game behind, as it is
        self._behind = True
        try:
            self.draw_game()
        finally:
            self.state = "pilot_task"
            self._behind = False
        self._veil_screen()
        L = self.L; rtl = self.is_rtl()
        MUTED = (156, 141, 126)
        card, bx, by, side, gap, cell = self._task_geometry()
        mp = self._mouse_logical()
        hot = []
        self.screen.card((251, 248, 241), card, radius=20, shadow=True)
        # title, with the pilot's mark
        t = self.f_med.render(self.shape(L("task_title")), True, TEXT_DARK)
        tw = t.get_width() / self.SS
        ic = pygame.Rect(0, card.y + 22, 30, 30)
        total = tw + 10 + 30
        x0 = self.W / 2 - total / 2
        if rtl:
            ic.x = x0 + tw + 10; self.screen.blit(t, (x0, card.y + 22))
        else:
            ic.x = x0; self.screen.blit(t, (x0 + 40, card.y + 22))
        self._pilot_icon(ic, False)
        src, dst = self._task_src, self._task_dst
        hint = (L("task_hint") if src is None else L("task_pick_to") if dst is None
                else L("task_ready").format(v=self.board.grid[src // 4][src % 4]))
        h = self.f_tiny.render(self.shape(hint), True, MUTED)
        self.screen.blit(h, (self.W / 2 - h.get_width() / 2 / self.SS, card.y + 62))
        # the sketch: paper, pencil lines, the board as it is now
        paper = pygame.Rect(bx, by, side, side)
        self.screen.rect((244, 238, 226), paper, border_radius=14)
        self.screen.rect((196, 184, 170), paper, 2, border_radius=14)
        drag = self._task_drag
        g = self.board.grid
        for i in range(16):
            r = self._task_cell_rect(i)
            v = g[i // 4][i % 4]
            if drag and drag[0] == i:
                self.screen.rect((206, 196, 184), r, 1.5, border_radius=9)   # where it was lifted from
                continue
            self._sketch_tile(v, r)
        hov = self._task_cell_at(drag[1]) if drag else None
        if not drag:
            # under the mouse: a tile that can be picked up, or - with one
            # picked - the cell it would go to
            choosing = src is not None and dst is None
            for i in range(16):
                r = self._task_cell_rect(i)
                if choosing and i != src:
                    hot.append(r)
                    if mp is not None and r.inflate(8, 8).collidepoint(mp):
                        self.screen.rect((186, 168, 242), r.inflate(6, 6), 2, border_radius=11)
                elif not choosing and g[i // 4][i % 4]:
                    hot.append(r)
                    if mp is not None and r.inflate(8, 8).collidepoint(mp) and i != src:
                        self.screen.rect((244, 178, 130), r.inflate(6, 6), 2, border_radius=11)
        if src is not None:
            self.screen.rect(ACCENT, self._task_cell_rect(src).inflate(6, 6), 3, border_radius=11)
        for target in (dst, hov if hov != (drag[0] if drag else None) else None):
            if target is not None:
                tr = self._task_cell_rect(target).inflate(6, 6)
                self.screen.rect((126, 92, 236), tr, 3, border_radius=11)
        if src is not None and dst is not None and not drag:
            self._arrow(self._task_cell_rect(src).center, self._task_cell_rect(dst).center, (126, 92, 236))
        if drag:                                       # the tile, in hand
            v = g[drag[0] // 4][drag[0] % 4]
            r = self._task_cell_rect(drag[0])
            r.center = drag[1]
            self._sketch_tile(v, r, lifted=True)
        # "make this my preferred corner" - when the target is a corner
        y = paper.bottom + 18
        self.task_corner_box = None
        corner = pilotmod.corner_of(dst) if dst is not None else None
        if corner and corner != self.cfg.get("pilot_corner") and src is not None \
                and g[src // 4][src % 4] == self.board.max_tile():
            self.task_corner_box = self._pref_checkbox(y, L("task_make_corner"), self._task_corner,
                                                       rtl, x=card.x + 30, w=card.w - 60)
        # buttons
        ready = src is not None and dst is not None
        bw_ = 150
        go = pygame.Rect(0, card.bottom - 66, bw_, 46)
        no = pygame.Rect(0, card.bottom - 66, bw_, 46)
        if rtl:
            go.right = self.W / 2 + bw_ + 6; no.right = self.W / 2 - 6
            go.x = self.W / 2 + 6; no.right = self.W / 2 - 6
        else:
            no.x = self.W / 2 + 6; go.right = self.W / 2 - 6
        on = lambda r: mp is not None and r.collidepoint(mp)
        self.task_go = Button(go, L("task_go"), self.f_small,
                              base=(self.ACCENT_H if on(go) else ACCENT) if ready else (222, 212, 200),
                              text_col=TEXT_LIGHT if ready else (170, 158, 146))
        self.task_cancel = Button(no, L("task_cancel"), self.f_small,
                                  base=(222, 211, 196) if on(no) else (232, 223, 211), text_col=TEXT_DARK)
        self.task_go.draw(self.screen); self.task_cancel.draw(self.screen)
        hot += [no] + ([go] if ready else []) + ([self.task_corner_box] if self.task_corner_box else [])
        self._set_hand(not drag and any(on(r) for r in hot))

    def _task_ev(self, e):
        if e.type == pygame.KEYDOWN:
            if e.key == pygame.K_ESCAPE:
                self.state = "game"; self._set_hand(False)
            elif e.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.task_start()
            return
        if e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
            if not hasattr(self, "task_go"):
                return                                 # not drawn yet
            if self.task_cancel.hit(e.pos):
                self.state = "game"; self._set_hand(False); return
            if self.task_go.hit(e.pos):
                self.task_start(); return
            box = getattr(self, "task_corner_box", None)
            if box is not None and box.collidepoint(e.pos):
                self._task_corner = not self._task_corner; return
            i = self._task_cell_at(e.pos)
            if i is None:
                return
            g = self.board.grid
            if g[i // 4][i % 4] and (self._task_src is None or self._task_dst is not None
                                     or i == self._task_src):
                self._task_drag = (i, e.pos)          # pick a tile up
            elif self._task_src is not None and i != self._task_src:
                self._task_dst = i                    # a tap on the target
        elif e.type == pygame.MOUSEMOTION and self._task_drag:
            self._task_drag = (self._task_drag[0], e.pos)
        elif e.type == pygame.MOUSEBUTTONUP and e.button == 1 and self._task_drag:
            i0, _ = self._task_drag
            self._task_drag = None
            i = self._task_cell_at(e.pos)
            if i is not None and i != i0:              # dropped on a cell: from -> to
                self._task_src, self._task_dst = i0, i
            elif i == i0:                              # a tap: the tile is picked
                if self._task_src != i0:
                    self._task_src, self._task_dst = i0, None
            self._task_corner = False

    def task_start(self):
        src, dst = self._task_src, self._task_dst
        if src is None or dst is None:
            return
        if self._task_corner:
            corner = pilotmod.corner_of(dst)
            if corner:
                self.cfg["pilot_corner"] = corner; save_config(self.cfg)
        self.state = "game"; self._set_hand(False)
        if self.pilot.start_task(self.board.grid, src, dst, self._pilot_opts()):
            self._pilot_ready_at = time.monotonic() + 0.2
        else:
            self.toast = [self.L("task_error"), 160]

    # ---- the pilot's panel: start it and set it up, in one card over the
    #      game (modeled on the standalone pilot - one look, no sub-screens)
    PP_MODES = pilotmod.MODES
    PP_PACES = ("calm", "normal", "fast")
    PP_H = 596              # the card on a 4x4 board; its top is the same on
                            # every board, so the big button never moves (the
                            # weak-computer probe clicks it at (280, 202))
    SOFT, SOFT_H = (236, 226, 212), (226, 213, 195)        # a soft button, under the mouse
    ACCENT_H = (222, 106, 50)
    _behind = False         # the game drawn behind a card: no hover marks there

    def enter_pilot_panel(self, back):
        self._pilot_back = back
        self.state = "pilot"

    def _leave_pilot_panel(self, to):
        self.state = to
        self._set_hand(False)

    def _mouse_logical(self):
        """The mouse in logical units, or None when it is not over the window."""
        try:
            if not pygame.mouse.get_focused():
                return None
            x, y = pygame.mouse.get_pos()
        except pygame.error:
            return None
        return (x / self.view_scale, y / self.view_scale)

    def _set_hand(self, on):
        """The hand cursor over what a click does something with."""
        if on != getattr(self, "_hand_on", False):
            self._hand_on = on
            try:
                pygame.mouse.set_cursor(pygame.SYSTEM_CURSOR_HAND if on
                                        else pygame.SYSTEM_CURSOR_ARROW)
            except (pygame.error, AttributeError, TypeError):
                pass

    def _bubble(self, text, cx, y, above=False):
        """A small dark label pointing at (cx, y): under it, or above it."""
        t = self.f_tiny.render(self.shape(text), True, TEXT_LIGHT)
        w, h = t.get_width() / self.SS + 20, t.get_height() / self.SS + 8
        x = max(8, min(self.W - 8 - w, cx - w / 2))
        r = pygame.Rect(x, (y - h - 8) if above else (y + 8), w, h)
        col = (96, 84, 74)
        tip_y, d = (r.bottom, 5) if above else (r.top, -5)
        self.screen.polygon(col, [(cx - 6, tip_y), (cx + 6, tip_y), (cx, tip_y + d)])
        self.screen.rect(col, r, border_radius=7)
        self.screen.blit(t, (r.x + 10, r.y + 4))

    def _pp_small(self):
        """A 5x5 or 6x6 board: the coach's brain flies it - the thinking and
        the corner are not asked there, so the panel does not show them
        (from the settings it shows them all: they are the pilot's)."""
        return self.board.size != 4 and getattr(self, "_pilot_back", "game") != "settings"

    def _pp_settings(self):
        """Opened from the settings: the pilot's settings, its on/off first."""
        return getattr(self, "_pilot_back", "game") == "settings"

    def _pp_small_lines(self):
        n = self.board.size
        return self._wrap(self.L("pp_small").format(n="%d×%d" % (n, n)), self.f_tiny, 440 - 44 - 28)

    def _pp_rows(self):
        """Where the rows below the buttons go (from the card's top) and the
        card's height."""
        if not self._pp_small():
            return {"pace": 330, "best": 538, "h": self.PP_H}
        note_h = 20 * len(self._pp_small_lines()) + 18
        pace = 214 + note_h + 18
        return {"note": 214, "note_h": note_h, "pace": pace, "best": pace + 54, "h": pace + 54 + 38 + 22}

    def _pilot_panel_rect(self):
        return pygame.Rect(60, (self.H - self.PP_H) // 2, 440, self._pp_rows()["h"])

    @staticmethod
    def _pp_neighbours(corner):
        """The cells beside a corner: (same column, same row); -1 for "any"."""
        ci = pilotmod.CORNER_CELLS.get(corner)
        if ci is None:
            return -1, -1
        col = ci - 4 if corner.startswith("bottom") else ci + 4
        row = ci - 1 if corner.endswith("right") else ci + 1
        return col, row

    def _pp_chain_name(self, corner, chain):
        L = self.L
        if corner not in pilotmod.CORNER_CELLS:
            return L("pp_ch_none")
        if chain == "column":
            return L("pp_ch_above") if corner.startswith("bottom") else L("pp_ch_below")
        if chain == "row":
            return L("pp_ch_left") if corner.endswith("right") else L("pp_ch_right")
        return L("pp_ch_auto")

    def _pp_glyph(self, kind, cx, cy, col):
        """The small marks on the panel's buttons."""
        if kind == "auto":                                   # play
            self.screen.polygon(col, [(cx - 6, cy - 9), (cx - 6, cy + 9), (cx + 9, cy)])
        elif kind == "one":                                  # play, then a bar
            self.screen.polygon(col, [(cx - 7, cy - 7), (cx - 7, cy + 7), (cx + 4, cy)])
            self.screen.rect(col, (cx + 5, cy - 7, 3, 14), border_radius=1)
        else:                                                # a tile and its target
            self.screen.rect(col, (cx - 8, cy + 1, 8, 8), 2, border_radius=2)
            self.screen.line(col, (cx - 2, cy - 1), (cx + 4, cy - 6), 2)
            self.screen.polygon(col, [(cx + 7, cy - 9), (cx + 1, cy - 8), (cx + 5, cy - 3)])

    def _pp_label(self, rect, kind, text, col, font):
        """A button's mark and its words, centred together, in reading order."""
        SS = self.SS
        t = font.render(self.shape(text), True, col)
        tw, th = t.get_width() / SS, t.get_height() / SS
        gx = rect.centerx - (tw + 26) / 2
        if self.is_rtl():
            self.screen.blit(t, (gx, rect.centery - th / 2))
            self._pp_glyph(kind, gx + tw + 18, rect.centery, col)
        else:
            self._pp_glyph(kind, gx + 8, rect.centery, col)
            self.screen.blit(t, (gx + 26, rect.centery - th / 2))

    def draw_pilot_panel(self):
        if self.state != "pilot":
            return
        self.state = "game"                   # the game behind, as it is
        self._behind = True
        try:
            self.draw_game()
        finally:
            self.state = "pilot"
            self._behind = False
        self._veil_screen()
        L = self.L; rtl = self.is_rtl(); c = self.cfg; SS = self.SS
        MUTED = (156, 141, 126); OFF = (170, 158, 146); SOFT = self.SOFT
        card = self._pilot_panel_rect()
        X0, X1, Y = card.x + 22, card.right - 22, card.y
        rows = self._pp_rows()
        self.screen.card((251, 248, 241), card, radius=20, shadow=True)
        mp = self._mouse_logical()
        hot = []                              # what a click here does something with

        def hv(r):
            return mp is not None and r.collidepoint(mp)

        def soft(r):
            return self.SOFT_H if hv(r) else SOFT

        def put(s, y, a=X0, b=X1):
            """At the reading start of [a, b]."""
            self.screen.blit(s, ((b - s.get_width() / SS) if rtl else a, y))

        def centre(s, cx, cy):
            self.screen.blit(s, (cx - s.get_width() / SS / 2, cy - s.get_height() / SS / 2))

        def fit(text, w, col, fonts=None):
            for f in fonts or (self.f_small, self.f_tiny):
                if f.size(text)[0] / SS <= w:
                    return f.render(self.shape(text), True, col)
            return self._clip_text(text, self.f_tiny, w, col)

        # the header: the pilot's mark, its name and what it does; a close
        ic = pygame.Rect(0, Y + 20, 44, 44)
        if rtl: ic.right = X1
        else: ic.x = X0
        self._pilot_icon(ic, False)
        tx = (X0, ic.x - 12) if rtl else (ic.right + 12, X1)
        put(self.f_big.render(self.shape(L("pilot")), True, TEXT_DARK), Y + 12, *tx)
        put(self._clip_text(L("pp_sub"), self.f_tiny, 280, MUTED), Y + 50, *tx)
        cl = pygame.Rect(X0 if rtl else X1 - 32, Y + 18, 32, 32)
        self.screen.rect(soft(cl), cl, border_radius=8)
        self.screen.line(TEXT_DARK, (cl.centerx - 6, cl.centery - 6), (cl.centerx + 6, cl.centery + 6), 2)
        self.screen.line(TEXT_DARK, (cl.centerx - 6, cl.centery + 6), (cl.centerx + 6, cl.centery - 6), 2)
        self.pp_close = cl
        hot.append(cl)

        if self._pp_settings():
            self._pp_switch_row(X0, X1, Y, rtl, hv, hot)
            self.pp_actions = {}
        else:
            self._pp_buttons(X0, X1, Y, rtl, hv, soft, hot)
        pilot_on = c.get("pilot_on", False) or not self._pp_settings()
        # off: only the close and the switch do anything
        self._pp_rest(card, X0, X1, Y, rows, rtl, hv, soft, hot if pilot_on else [],
                      put, centre, fit, MUTED, OFF, pilot_on)
        mp = self._mouse_logical()
        self._set_hand(any(mp is not None and r.collidepoint(mp) for r in hot))

    def _pp_switch_row(self, X0, X1, Y, rtl, hv, hot):
        """The pilot at all: a row with a switch (and a line on what it means)."""
        L = self.L; SS = self.SS; MUTED = (156, 141, 126)
        on = self.cfg.get("pilot_on", False)
        row = pygame.Rect(X0, Y + 80, X1 - X0, 66)
        self.screen.rect(self.SOFT_H if hv(row) else self.SOFT, row, border_radius=12)
        sw = pygame.Rect(0, row.centery - 15, 54, 30)
        if rtl: sw.x = row.x + 16
        else: sw.right = row.right - 16
        self.screen.rect(ACCENT if on else (200, 188, 175), sw, border_radius=15)
        knob_x = (sw.x + 15 if on else sw.right - 15) if rtl else (sw.right - 15 if on else sw.x + 15)
        self.screen.circle((255, 255, 255), (knob_x, sw.centery), 11)
        ta, tb = (sw.right + 14, row.right - 18) if rtl else (row.x + 18, sw.x - 14)

        def put(s, yy):
            self.screen.blit(s, ((tb - s.get_width() / SS) if rtl else ta, yy))
        put(self.f_small.render(self.shape(L("pp_on")), True, TEXT_DARK), row.y + 9)
        put(self._clip_text(L("pp_on_d"), self.f_tiny, tb - ta, MUTED), row.y + 38)
        note = L("pp_on_note") if on else L("pp_off_note")
        put(self._clip_text(note, self.f_tiny, X1 - X0, TEXT_DARK if not on else MUTED), Y + 160)
        self.screen.line((228, 217, 203), (X0 + 6, Y + 200), (X1 - 6, Y + 200), 1.5)
        self.pp_switch = row
        hot.append(row)

    def _pp_buttons(self, X0, X1, Y, rtl, hv, soft, hot):
        """The panel in the game: start, one move, move a tile."""
        L = self.L; SS = self.SS; OFF = (170, 158, 146)
        # the big button - on a lost game it starts a new one, flown
        can = self.board.can_move()
        task_ok = self.task_possible()
        st = pygame.Rect(X0, Y + 80, X1 - X0, 60)
        self.screen.rect(self.ACCENT_H if hv(st) else ACCENT, st, border_radius=12)
        big = L("pp_start") if can else L("pp_new")
        font = self.f_med if self.f_med.size(big)[0] / SS <= st.w - 60 else self.f_small
        self._pp_label(st, "auto", big, (255, 255, 255), font)
        self.pp_actions = {"auto": (st, True)}
        hot.append(st)
        # one move and moving a tile, side by side
        w2 = (X1 - X0 - 10) / 2
        for i, (key, label, ok) in enumerate((("one", L("pilot_one"), can),
                                              ("task", L("pilot_task"), task_ok))):
            x = (X1 - w2 - i * (w2 + 10)) if rtl else (X0 + i * (w2 + 10))
            b = pygame.Rect(x, Y + 152, w2, 44)
            self.screen.rect(soft(b) if ok else (243, 238, 231), b, border_radius=10)
            self._pp_label(b, key, label, TEXT_DARK if ok else OFF, self.f_small)
            self.pp_actions[key] = (b, ok)
            if ok:
                hot.append(b)

    def _pp_rest(self, card, X0, X1, Y, rows, rtl, hv, soft, hot, put, centre, fit, MUTED, OFF, pilot_on):
        """The pilot's settings: thinking, pace, the corner, the best. When
        the pilot is off they are there, greyed - nothing in them works."""
        L = self.L; c = self.cfg; SS = self.SS; SOFT = self.SOFT
        if not pilot_on:
            hv = lambda r: False
            soft = lambda r: SOFT
        top = Y + 200
        self.pp_modes, self.pp_cells = [], []
        if self._pp_small():
            # a bigger board: what is different there, instead of the choices
            # it does not use
            note = pygame.Rect(X0, Y + rows["note"], X1 - X0, rows["note_h"])
            self.screen.rect((243, 236, 225), note, border_radius=10)
            for k, ln in enumerate(self._pp_small_lines()):
                put(self.f_tiny.render(self.shape(ln), True, TEXT_DARK), note.y + 9 + 20 * k,
                    X0 + 14, X1 - 14)
        else:
            # thinking: the choices, and one line on the chosen one (or on the
            # one under the mouse - what a click would pick)
            mode = c.get("pilot_mode", "auto")
            put(self.f_tiny.render(self.shape(L("ps_mode")), True, MUTED), Y + 220)
            nm = len(self.PP_MODES)
            bw = (X1 - X0 - (nm - 1) * 8) / nm
            mf = self.f_small if all(self.f_small.size(L("ps_" + m))[0] / SS <= bw - 10
                                     for m in self.PP_MODES) else self.f_tiny     # one size for all
            shown = mode
            for i, m in enumerate(self.PP_MODES):
                x = (X1 - bw - i * (bw + 8)) if rtl else (X0 + i * (bw + 8))
                r = pygame.Rect(x, Y + 244, bw, 44)
                sel = m == mode
                self.screen.rect(BTN_BG if sel else soft(r), r, border_radius=10)
                centre(fit(L("ps_" + m), bw - 10, TEXT_LIGHT if sel else TEXT_DARK, (mf,)), r.centerx, r.centery)
                self.pp_modes.append((m, r))
                if not sel:
                    hot.append(r)
                    if hv(r):
                        shown = m
            put(self._clip_text(L("pp_hint_" + shown), self.f_tiny, X1 - X0,
                                TEXT_DARK if shown == mode else MUTED), Y + 296)

        # pace: a small row
        pace = c.get("pilot_pace", "normal")
        yp = Y + rows["pace"]
        pt = self.f_tiny.render(self.shape(L("ps_pace")), True, MUTED)
        pw = 76
        self.pp_paces = []
        for i, (p, lab) in enumerate(zip(self.PP_PACES, ("ps_calm", "ps_normal", "ps_quick"))):
            x = (X0 + (2 - i) * (pw + 6)) if rtl else (X1 - (3 - i) * pw - (2 - i) * 6)
            r = pygame.Rect(x, yp, pw, 32)
            sel = p == pace
            self.screen.rect(BTN_BG if sel else soft(r), r, border_radius=8)
            centre(fit(L(lab), pw - 8, TEXT_LIGHT if sel else TEXT_DARK, (self.f_tiny,)), r.centerx, r.centery)
            self.pp_paces.append((p, r))
            if not sel:
                hot.append(r)
        put(pt, yp + 7)

        if not self._pp_small():
            # the corner: a little board - a corner = that corner, the centre =
            # any corner, a dotted cell beside the corner = where the second
            # biggest sits (a second click there: back to "by the board")
            corner = c.get("pilot_corner", "bottom_right")
            chain = c.get("pilot_chain", "any")
            BS, G = 140, 6
            cs = (BS - 5 * G) / 4
            bd = pygame.Rect(X1 - BS if rtl else X0, Y + 380, BS, BS)
            self.screen.rect(BOARD_BG, bd, border_radius=8)
            ci = pilotmod.CORNER_CELLS.get(corner, -1)
            ncol, nrow = self._pp_neighbours(corner)
            chain_cell = ncol if chain == "column" else nrow if chain == "row" else -1
            GOLD, SOFT_GOLD, CHAIN = (237, 194, 46), (237, 207, 114), (242, 177, 121)
            for i in range(16):
                r_, c_ = divmod(i, 4)
                cell = pygame.Rect(bd.x + G + c_ * (cs + G), bd.y + G + r_ * (cs + G), cs, cs)
                is_corner = i in (0, 3, 12, 15)
                col = EMPTY_CELL
                if i == ci:
                    col = GOLD
                elif ci < 0 and is_corner:
                    col = SOFT_GOLD
                elif i == chain_cell:
                    col = CHAIN
                self.screen.rect(col, cell, border_radius=4)
                if is_corner and i != ci and ci >= 0:
                    self.screen.rect((150, 132, 114), cell.inflate(-12, -12), 1.5, border_radius=3)
                if i in (ncol, nrow) and i != chain_cell:
                    self.screen.circle((143, 122, 102), cell.center, 2.6)
                self.pp_cells.append(cell)
                live = is_corner or i in (5, 6, 9, 10) or i in (ncol, nrow)
                if live and i != ci:
                    hot.append(cell)
                    if hv(cell.inflate(4, 4)):
                        self.screen.rect((255, 255, 255), cell.inflate(2, 2), 2, border_radius=5)
            tx = (X0, bd.x - 16) if rtl else (bd.right + 16, X1)
            room = tx[1] - tx[0]
            put(fit(L("pp_corner"), room, TEXT_DARK), Y + 384, *tx)
            put(self._clip_text(L("pp_c_" + (corner if ci >= 0 else "any")), self.f_tiny, room, TEXT_DARK), Y + 418, *tx)
            put(self._clip_text(self._pp_chain_name(corner, chain), self.f_tiny, room, TEXT_DARK), Y + 440, *tx)
            put(self._clip_text(L("pp_help1"), self.f_tiny, room, MUTED), Y + 476, *tx)
            put(self._clip_text(L("pp_help2"), self.f_tiny, room, MUTED), Y + 496, *tx)

        # counted in the best?
        on = c.get("pilot_in_best", False)
        self.pp_in_best = self._pref_checkbox(Y + rows["best"], L("ps_in_best_d"), on, rtl, x=X0, w=X1 - X0)
        if pilot_on:
            hot.append(self.pp_in_best)
        else:
            # greyed: the card's own colour, most of the way over all of it
            veil = pygame.Rect(card.x + 4, top, card.w - 8, card.bottom - 6 - top)
            self._with_alpha(veil, 0.72, lambda: self.screen.rect((251, 248, 241), veil, border_radius=12))

    def _pp_cell(self, i):
        c = self.cfg
        corner = c.get("pilot_corner", "bottom_right")
        names = {v: k for k, v in pilotmod.CORNER_CELLS.items()}
        ncol, nrow = self._pp_neighbours(corner)
        if i in names:
            if names[i] != corner:
                c["pilot_chain"] = "any"
            c["pilot_corner"] = names[i]
        elif i in (5, 6, 9, 10):
            c["pilot_corner"] = "any"; c["pilot_chain"] = "any"
        elif i == ncol:
            c["pilot_chain"] = "any" if c.get("pilot_chain") == "column" else "column"
        elif i == nrow:
            c["pilot_chain"] = "any" if c.get("pilot_chain") == "row" else "row"
        else:
            return
        save_config(c)

    def _pp_go(self, key):
        self._leave_pilot_panel("game")
        if key == "auto":
            if not self.board.can_move():
                self.new_game()               # the game is lost: a new one, flown
            self.pilot_auto()
        elif key == "one":
            self.pilot_one()
        else:
            self.enter_task()

    def _pilot_panel_ev(self, e):
        if e.type == pygame.KEYDOWN:
            if e.key == pygame.K_ESCAPE:
                self._leave_pilot_panel(self._pilot_back)
            elif e.key in (pygame.K_RETURN, pygame.K_KP_ENTER) and not self._pp_settings():
                self._pp_go("auto")
            return
        if e.type != pygame.MOUSEBUTTONDOWN or e.button != 1:
            return
        pos = e.pos
        if not self._pilot_panel_rect().collidepoint(pos) or self.pp_close.collidepoint(pos):
            self._leave_pilot_panel(self._pilot_back); return
        if self._pp_settings():
            if getattr(self, "pp_switch", None) is not None and self.pp_switch.collidepoint(pos):
                on = not self.cfg.get("pilot_on", False)
                self.cfg["pilot_on"] = on
                save_config(self.cfg)
                if not on:                         # off: whatever flies lands
                    self.pilot.stop(None)
                    self._link_close()
                return
            if not self.cfg.get("pilot_on", False):
                return
        for key, (r, ok) in self.pp_actions.items():
            if r.collidepoint(pos):
                if ok:
                    self._pp_go(key)
                return
        for key, opts in (("pilot_mode", self.pp_modes), ("pilot_pace", self.pp_paces)):
            for val, r in opts:
                if r.collidepoint(pos):
                    self.cfg[key] = val; save_config(self.cfg); return
        if self.pp_in_best.collidepoint(pos):
            self.cfg["pilot_in_best"] = not self.cfg.get("pilot_in_best", False)
            save_config(self.cfg); return
        for i, r in enumerate(self.pp_cells):
            if r.inflate(4, 4).collidepoint(pos):
                self._pp_cell(i); return

    def live_target_of(self, action):
        """The tile a live-record slot makes (picked on the refuge screen)."""
        return self.cfg["live_targets"][LIVE_ACTIONS.index(action)]

    def shift_live_target(self, action, delta):
        """The refuge screen's arrows: the slot's next / previous number."""
        i = LIVE_ACTIONS.index(action)
        k = LIVE_CHOICES.index(self.cfg["live_targets"][i])
        self.cfg["live_targets"][i] = LIVE_CHOICES[(k + delta) % len(LIVE_CHOICES)]
        self.cheat_dirty = True          # saved on leaving, like the keys

    def live_record(self, target):
        """The 'live record' assist: this board is swapped for one a few
        moves before `target` (see live_record_board). A cheat like any
        other - the best is not saved from it unless 'count cheats in best'."""
        grid, score, moves = live_record_board(self.board.size, target)
        b = Board(self.board.size)
        b.grid, b.score = grid, score
        self.board = b
        self.history = []
        self.anim_tiles = []; self.animating = False; self.pending_spawn = None
        self.pop_tiles = {}
        self.won = self.keep_going = b.max_tile() >= 2048   # 2048 is behind us
        self.cheat_used_this_game = True
        self._armed_clean = None
        self._move_no = moves
        self._live_target = target       # until it is made (see handle_move)
        self.update_highscore()
        self._board_changed("new")
        self._save_game(force=True)
        self._signal(True)

    def _change_grid(self, delta):
        sizes = [4,5,6]
        i = sizes.index(self.cfg["grid_size"]) if self.cfg["grid_size"] in sizes else 0
        i = (i + delta) % len(sizes)
        self.cfg["grid_size"] = sizes[i]
        save_config(self.cfg)
        self.new_game()
    def _do_confirmed_action(self):
        which = self._confirm[1] if self._confirm else None
        self._confirm = None
        if which == "reset_settings":
            hs = self.cfg["highscores"]         # keep the bests
            bt = self.cfg.get("best_tiles")
            self.cfg = default_config()
            self.cfg["highscores"] = hs
            if isinstance(bt, dict):
                self.cfg["best_tiles"] = bt
            save_config(self.cfg); self._sync_lang(); self.new_game()
            self.toast = [self.L("done_reset"), 150]
        elif which == "reset_score":
            self.cfg["highscores"][str(self.board.size)] = 0    # this board's only
            self.cfg.setdefault("best_tiles", {})[str(self.board.size)] = 0
            save_config(self.cfg)
            self.toast = [self.L("done_reset"), 150]
        elif which == "pilot_on":                  # read the warning once, then on
            self.cfg["pilot_on"] = self.cfg["pilot_warned"] = True
            save_config(self.cfg)
        elif which == "pilot_invite":              # to the settings, its row lit up
            self.state = "settings"
            self._glow_pilot_until = time.monotonic() + 4.0

    def _pilot_switch(self):
        """The settings' pilot switch. Off by default; the first time it is
        turned on, a word of warning first (a player who has watched it play
        may not enjoy playing alone again)."""
        on = not self.cfg.get("pilot_on", False)
        if on and not self.cfg.get("pilot_warned", False):
            self._confirm = (self.L("pilot_warn_q"), "pilot_on", self.L("pilot_warn_body"))
            return
        self.cfg["pilot_on"] = on
        save_config(self.cfg)
        if not on:                                   # off: whatever flies lands
            self.pilot.stop(None)
            self._link_close()

    def _draw_confirm(self):
        L = self.L
        q, which = self._confirm[0], self._confirm[1]
        body = self._confirm[2] if len(self._confirm) > 2 else None
        dim = pygame.Surface(self._render_surf.get_size(), pygame.SRCALPHA)
        dim.fill((30, 26, 22, 180)); self.screen.surf.blit(dim, (0, 0))
        dw = 400 if body is None else 440
        lines = self._wrap(body, self.f_tiny, dw - 70) if body else []
        lh = 23
        top = 54 if which == "pilot_invite" else 0     # the pilot's own icon above it
        dh = (180 if body is None else 172 + lh * len(lines)) + top
        dx, dy = (self.W-dw)//2, (self.H-dh)//2
        # an orange edge along the top that follows the card's round corners
        # (a strip drawn over it stuck out past them)
        self.screen.rect(ACCENT, (dx, dy, dw, dh), border_radius=16)
        self.screen.rect(BG, (dx, dy + 6, dw, dh - 6), border_radius=16)
        cx = self.W//2
        if top:
            self._pilot_icon(pygame.Rect(cx - 22, dy + 26, 44, 44), False)
        qt = self.f_small.render(self.shape(q), True, TEXT_DARK)
        self.screen.blit(qt, (cx-qt.get_width()/2/self.SS, dy+(50 if body is None else 34)+top))
        for i, ln in enumerate(lines):            # the warning, softer, under the question
            t = self.f_tiny.render(self.shape(ln), True, (138, 124, 110))
            self.screen.blit(t, (cx - t.get_width()/2/self.SS, dy + 74 + top + i*lh))
        yes, no = {"pilot_on": (L("pilot_warn_yes"), L("pilot_warn_no")),
                   "pilot_invite": (L("pilot_invite_yes"), L("pilot_invite_no"))
                   }.get(which, (L("yes"), L("no")))
        yesw = self.f_small.size(yes)[0]/self.SS + 50
        now = self.f_small.size(no)[0]/self.SS + 50
        gap = 16; total = yesw+now+gap; bx = cx-total/2; by = dy+dh-58
        # reading order: 'yes' first - on the right in Hebrew, as in the browser
        yx, nx = (bx+now+gap, bx) if self.is_rtl() else (bx, bx+yesw+gap)
        self.cfm_yes = Button((yx, by, yesw, 44), yes, self.f_small,
                              base=ACCENT, text_col=TEXT_LIGHT)
        self.cfm_no = Button((nx, by, now, 44), no, self.f_small,
                             base=BTN_BG, text_col=TEXT_LIGHT)
        self.cfm_yes.draw(self.screen); self.cfm_no.draw(self.screen)

    def _confirm_ev(self, e):
        """A question on the screen takes all input: Esc is "no"."""
        if e.type==pygame.KEYDOWN and e.key==pygame.K_ESCAPE:
            self._confirm = None
        elif e.type==pygame.MOUSEBUTTONDOWN and e.button==1:
            if getattr(self, "cfm_yes", None) and self.cfm_yes.hit(e.pos):
                self._do_confirmed_action()
            elif getattr(self, "cfm_no", None) and self.cfm_no.hit(e.pos):
                self._confirm = None

    def _settings_ev(self, e):
        if self._confirm:
            self._confirm_ev(e); return
        if e.type==pygame.KEYDOWN and e.key==pygame.K_ESCAPE:
            self.state="game"; return                    # Esc = back
        if e.type==pygame.MOUSEBUTTONDOWN and e.button==1:
            if self.s_back.hit(e.pos): self.state="game"; return
            for sz,b in self.s_grid:
                if b.hit(e.pos):
                    if self.cfg["grid_size"]!=sz:
                        self.cfg["grid_size"]=sz; save_config(self.cfg); self.new_game()
                    return
            for val,b in self.s_diff:
                if b.hit(e.pos):
                    # applies immediately - next spawn already rolls the new odds
                    self.cfg["difficulty"]=val; save_config(self.cfg); return
            for code,b in self.s_lang:
                if b.hit(e.pos):
                    self.cfg["language"]=code; save_config(self.cfg); return
            for val,b in self.s_sound:
                if b.hit(e.pos):
                    self.cfg["sound"]=val; save_config(self.cfg); return
            for val,b in self.s_winmode:
                if b.hit(e.pos):
                    self.cfg["infinite"]=val; save_config(self.cfg)
                    if val: self.keep_going = True
                    return
            for val,b in self.s_tips:
                if b.hit(e.pos):
                    was = self.cfg.get("show_tips", True)
                    self.cfg["show_tips"]=val; save_config(self.cfg)
                    if val and not was:
                        self._board_changed("resync")    # the coach catches up
                    return
            for val,b in self.s_resume:
                if b.hit(e.pos):
                    self.cfg["resume_game"]=val; save_config(self.cfg)
                    return
            if hasattr(self,"s_reset_settings") and self.s_reset_settings.hit(e.pos):
                self._confirm = (self.L("reset_settings_q"), "reset_settings"); return
            if hasattr(self,"s_reset_score") and self.s_reset_score.hit(e.pos):
                n = self.board.size             # say WHICH best goes
                self._confirm = (self.L("reset_score_q").format(n="%d\u00d7%d" % (n, n)),
                                 "reset_score"); return
            if self.s_prefs.hit(e.pos):
                self.enter_preferences(); return
            if getattr(self, "s_pilot_best", None) is not None and self.s_pilot_best.collidepoint(e.pos):
                self.cfg["pilot_in_best"] = not self.cfg.get("pilot_in_best", False)
                save_config(self.cfg); return
            if hasattr(self, "s_pilot") and self.s_pilot.hit(e.pos):
                self._pilot_switch(); return                 # the whole row is its switch
            if hasattr(self,"a_recheck") and self.a_recheck.collidepoint(e.pos):
                self._start_update_check(); return
            if getattr(self, "s_article", None) is not None and self.s_article.hit(e.pos):
                self.open_article(); return
            if hasattr(self,"s_github") and self.s_github.hit(e.pos):
                target = getattr(self, "_github_target", "repo")
                if target == "update":
                    self.start_update()
                elif target == "release":
                    self.open_releases()
                elif target == "repo":
                    self.open_github()
                return
            if hasattr(self,"s_profile") and self.s_profile.collidepoint(e.pos):
                self.open_profile(); return

    def enter_preferences(self):
        """Open the Cheaters' Refuge, snapshotting current cheat state so we can
        tell on exit whether the player ENABLED or DISABLED cheating - by any
        means (editing a key OR switching to a cheat profile)."""
        self._profiles_snapshot = copy.deepcopy(self.cfg["profiles"])
        self._entry_profile = self.cfg["active_profile"]
        self._entry_cheat_on = self._active_cheat_on()
        # the refuge's toggles must also roll back on a refused confession
        self._entry_persist = self.cfg.get("persist_cheats", False)
        self._entry_countbest = self.cfg.get("count_cheats_in_best", False)
        self.cheat_dirty = False
        self.confessing = False
        self.praising = False
        self.state = "preferences"

    def _active_cheat_on(self):
        """True if the currently active profile has at least one cheat key."""
        m = self.profile().get("map", {})
        return any(isinstance(v, int) for v in m.values())

    def _count_cheat_keys(self, profiles):
        """Total number of assigned cheat keys across all profiles."""
        n = 0
        for p in profiles:
            m = p.get("map", {})
            n += sum(1 for v in m.values() if isinstance(v, int))
        return n

    def leave_preferences(self):
        """On exit: compare whether cheating is ON now vs when we entered.
        - was OFF, now ON  -> enabling cheats -> demand confession.
        - was ON,  now OFF -> disabling cheats -> praise + save.
        - unchanged on/off -> save any profile switch and just leave."""
        now_on = self._active_cheat_on()
        was_on = getattr(self, "_entry_cheat_on", False)
        profile_changed = (self.cfg["active_profile"] != getattr(self, "_entry_profile", self.cfg["active_profile"]))
        if (not was_on) and now_on:
            # cheating turned on (by editing keys or switching to a cheat mode)
            self.confessing = True
        elif was_on and (not now_on):
            # cheating turned off -> reward, save immediately
            save_config(self.cfg)
            self.cheat_dirty = False
            self.praising = True
        else:
            # no change in cheat on/off; persist edits/switches and leave
            if self.cheat_dirty or profile_changed:
                save_config(self.cfg)
                self.cheat_dirty = False
            self.state = "settings"

    def confess_yes(self):
        # They admitted it -> persist the cheat settings.
        save_config(self.cfg)
        self.cheat_dirty = False
        self.confessing = False
        self.state = "settings"

    def confess_no(self):
        # They refused -> discard cheat changes, send them back to practice.
        if self._profiles_snapshot is not None:
            self.cfg["profiles"] = copy.deepcopy(self._profiles_snapshot)
        # also revert the active profile selection to what it was on entry
        if hasattr(self, "_entry_profile"):
            self.cfg["active_profile"] = self._entry_profile
        # ...and the refuge toggles, so nothing sneaks past the refusal
        if hasattr(self, "_entry_persist"):
            self.cfg["persist_cheats"] = self._entry_persist
        if hasattr(self, "_entry_countbest"):
            self.cfg["count_cheats_in_best"] = self._entry_countbest
        self.cheat_dirty = False
        self.confessing = False
        self.toast = [self.L("confess_rejected"), 180]
        self.state = "settings"

    def praise_ok(self):
        # Acknowledge the praise and return to settings.
        self.praising = False
        self.toast = [self.L("praise_toast"), 200]
        self.state = "settings"

    def _preferences_ev(self, e):
        # Praise dialog takes over input while shown
        if self.praising:
            if e.type==pygame.KEYDOWN and e.key in (pygame.K_ESCAPE, pygame.K_RETURN):
                self.praise_ok(); return
            if e.type==pygame.MOUSEBUTTONDOWN and e.button==1:
                if hasattr(self,"pr_ok") and self.pr_ok.hit(e.pos):
                    self.praise_ok(); return
            return
        # Confession dialog takes over input while shown
        if self.confessing:
            if e.type==pygame.KEYDOWN and e.key==pygame.K_ESCAPE:
                self.confess_no(); return                 # Esc = "never!"
            if e.type==pygame.MOUSEBUTTONDOWN and e.button==1:
                if hasattr(self,"cf_yes") and self.cf_yes.hit(e.pos):
                    self.confess_yes(); return
                if hasattr(self,"cf_no") and self.cf_no.hit(e.pos):
                    self.confess_no(); return
            return
        # If we're waiting for a key, capture the next keypress
        if self.capturing_action is not None:
            if e.type == pygame.KEYDOWN:
                self.assign_captured_key(e.key)
                return
            if e.type == pygame.MOUSEBUTTONDOWN:
                self.capturing_action = None
        if e.type==pygame.KEYDOWN and e.key==pygame.K_ESCAPE:
            self.leave_preferences(); return             # Esc = back
        if e.type==pygame.MOUSEBUTTONDOWN and e.button==1:
            if self.p_back.hit(e.pos): self.leave_preferences(); return
            if self.p_prev.hit(e.pos):
                self.cfg["active_profile"]=(self.cfg["active_profile"]-1)%len(self.cfg["profiles"])
                self._enforce_mode1_clean(); return
            if self.p_next.hit(e.pos):
                self.cfg["active_profile"]=(self.cfg["active_profile"]+1)%len(self.cfg["profiles"])
                self._enforce_mode1_clean(); return
            if hasattr(self,"p_persist") and self.p_persist.collidepoint(e.pos):
                self.cfg["persist_cheats"] = not self.cfg.get("persist_cheats", False)
                self.cheat_dirty = True
                return
            if hasattr(self,"p_countbest") and self.p_countbest.collidepoint(e.pos):
                self.cfg["count_cheats_in_best"] = not self.cfg.get("count_cheats_in_best", False)
                self.cheat_dirty = True
                return
            for action, d, hit in getattr(self, "p_live_arrows", []):
                if hit.collidepoint(e.pos):
                    self.shift_live_target(action, d); return
            for action,box in self.p_rows:
                if box.collidepoint(e.pos):
                    self.start_key_capture(action); return

    def _enforce_mode1_clean(self):
        """Mode 1 is always the honest mode: clear any cheats from profile 0
        whenever it becomes active."""
        if self.cfg["active_profile"] == 0:
            if self.cfg["profiles"][0].get("map"):
                self.cfg["profiles"][0]["map"] = {}
                self.cheat_dirty = True

    def _is_installed(self):
        """Is this copy running from where the installer puts it (Program
        Files, or the per-user Programs folder) - as opposed to a portable
        exe sitting in Downloads/Desktop? Decides how an update is applied."""
        try:
            if not getattr(sys, "frozen", False):
                return False  # running from source -> treat as portable
            exe_dir = os.path.dirname(sys.executable).lower()
            # the installer drops its uninstaller next to the game
            if os.path.exists(os.path.join(exe_dir, "unins000.exe")):
                return True
            markers = []
            for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
                v = os.environ.get(env)
                if v:
                    markers.append(v.lower())
            if any(exe_dir.startswith(m) for m in markers if m):
                if "programs" in exe_dir or "program files" in exe_dir:
                    return True
            return False
        except Exception:
            return False

    # ------------------------------------------------------------------
    #  Updates: check GitHub, then - one click - download the right file
    #  inside the game, verify it, and put it in place:
    #    installed copy -> run the new installer silently; it relaunches us
    #    portable copy  -> swap the exe next to itself and relaunch
    #  Anything unexpected -> fall back to opening the download page.
    #  TWENTY49_UPDATE_API (tests only) points the check at another URL.
    # ------------------------------------------------------------------
    def _update_api(self):
        return os.environ.get("TWENTY49_UPDATE_API") or \
            f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"

    def _start_update_check(self):
        """Ask GitHub for the latest release in a background thread, so it
        never blocks the game or breaks offline use."""
        self.update_status = "checking"   # checking|latest|update|error|downloading|failed
        self.update_progress = 0.0
        def worker():
            try:
                import urllib.request, json as _json
                req = urllib.request.Request(self._update_api(),
                                             headers={"User-Agent": APP_NAME})
                with urllib.request.urlopen(req, timeout=6) as r:
                    data = _json.loads(r.read().decode("utf-8"))
                raw_tag = data.get("tag_name") or ""
                tag = raw_tag.lstrip("vV")
                if not (tag and self._version_gt(tag, APP_VERSION)):
                    self.update_status = "latest"
                    return
                installer = standalone = None
                for a in data.get("assets") or []:
                    name = (a.get("name") or "").lower()
                    if not name.endswith(".exe") or not a.get("browser_download_url"):
                        continue
                    info = (a["browser_download_url"], int(a.get("size") or 0))
                    if "setup" in name or "install" in name:
                        installer = installer or info
                    else:
                        standalone = standalone or info
                installed = self._is_installed()
                pick = (installer or standalone) if installed else (standalone or installer)
                if pick is None and raw_tag:
                    fallback = "2049_Setup.exe" if installed else "2049.exe"
                    pick = (f"https://github.com/{GITHUB_REPO}/releases/"
                            f"download/{raw_tag}/{fallback}", 0)
                self.update_download_url, self.update_size = pick
                self.update_kind = ("installer" if pick is installer or
                                    (installed and pick is not standalone) else "exe")
                self.update_available = tag
                self.update_status = "update"
            except Exception:
                self.update_status = "error"  # offline, rate-limited, no release
        threading.Thread(target=worker, name="2049-update", daemon=True).start()

    def start_update(self):
        """'Update now': download in the background; apply when complete."""
        if getattr(self, "update_status", "") not in ("update", "failed"):
            return
        url = getattr(self, "update_download_url", None)
        if not url:
            self.open_releases(); return
        self.update_status = "downloading"
        self.update_progress = 0.0
        def worker():
            try:
                import urllib.request, tempfile
                folder = os.path.join(tempfile.gettempdir(), "2049-update")
                os.makedirs(folder, exist_ok=True)
                target = os.path.join(folder, "2049_Setup.exe" if self.update_kind
                                      == "installer" else "2049.exe")
                req = urllib.request.Request(url, headers={"User-Agent": APP_NAME})
                with urllib.request.urlopen(req, timeout=20) as r, \
                        open(target + ".part", "wb") as f:
                    total = int(r.headers.get("Content-Length") or self.update_size or 0)
                    got = 0
                    while True:
                        chunk = r.read(256 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        got += len(chunk)
                        if total:
                            self.update_progress = min(1.0, got / total)
                expect = self.update_size or total
                with open(target + ".part", "rb") as f:
                    head = f.read(2)
                if head != b"MZ" or (expect and got != expect) or got < 100000:
                    raise ValueError("download is not the expected program")
                os.replace(target + ".part", target)
                self._update_file = target
                self.update_status = "apply"          # the main loop applies it
            except Exception:
                self.update_status = "failed"
        threading.Thread(target=worker, name="2049-download", daemon=True).start()

    def _apply_update(self):
        """Put the downloaded version in place and hand over to it. Runs on
        the main thread; on success the game exits."""
        import subprocess
        path = self._update_file
        env = independent_env()
        self._link_close()                     # the pilot must not outlive us: it runs from our folder
        try:
            if self.update_kind == "installer":
                release_single_instance()      # the installer checks our mutex
                log = os.path.join(os.path.dirname(path), "setup.log")
                subprocess.Popen([path, "/SILENT", "/SUPPRESSMSGBOXES",
                                  "/NORESTART", "/CLOSEAPPLICATIONS",
                                  "/UPDATE=1", "/FROM=" + APP_VERSION,
                                  "/LOG=" + log],
                                 close_fds=True, env=env)
            else:
                exe = sys.executable if getattr(sys, "frozen", False) else None
                if not exe:
                    raise RuntimeError("not a packaged exe")
                old = exe + ".old"
                if os.path.exists(old):
                    os.remove(old)
                os.replace(exe, old)           # a running exe may be renamed
                try:
                    import shutil
                    shutil.copy2(path, exe)
                except Exception:
                    os.replace(old, exe)       # put ourselves back
                    raise
                release_single_instance()
                subprocess.Popen([exe, "--updated-from=" + APP_VERSION],
                                 cwd=os.path.dirname(exe), close_fds=True, env=env)
            self.running = False               # leave: the new version takes over
        except Exception:
            self.update_status = "failed"

    def open_article(self):
        """The long article about 2048 and how 2049 thinks, in the game's
        language: one HTML file (the English one: tools/article_en.py),
        everything inside it (font too), so it reads offline on any computer.
        Copied out of the exe first - the unpacked folder goes away when the
        game closes, and the browser still needs the file."""
        try:
            name = "article_en.html" if self.cfg.get("language") == "en" else "article.html"
            dst = os.path.join(user_data_dir(), name)
            import shutil
            shutil.copyfile(resource_path(name), dst)
        except Exception:
            self.toast = [self.L("article_failed"), 160]
            return
        # its own window first (the pilot's exe, with Windows' web engine): it
        # opens on a computer whose browser is blocked too, and if that engine
        # is missing it hands the file to the browser itself
        exe = pilotlink.find_exe(getattr(sys, "_MEIPASS", None), app_dir()) if os.name == "nt" else None
        if exe:
            try:
                import subprocess
                p = subprocess.Popen([exe, "--article", dst, "--icon", resource_path("icon.ico")],
                                     env=independent_env(), close_fds=True)
                # it closes with the game: a packed game's folder (where the exe runs from) goes away
                self._article_jobs = getattr(self, "_article_jobs", []) + [pilotlink._dies_with_us(p)]
                return
            except Exception:
                pass
        try:
            os.startfile(dst)                      # the default browser
            return
        except Exception:
            pass
        try:
            import webbrowser
            import pathlib
            if webbrowser.open(pathlib.Path(dst).as_uri()):
                return
        except Exception:
            pass
        self.toast = [self.L("article_failed"), 160]

    def open_github(self):
        try:
            import webbrowser
            webbrowser.open(f"https://github.com/{GITHUB_REPO}")
        except Exception:
            pass

    def open_releases(self):
        # Prefer a direct .exe download; fall back to the releases page.
        try:
            import webbrowser
            url = getattr(self, "update_download_url", None)
            if not url:
                url = f"https://github.com/{GITHUB_REPO}/releases/latest"
            webbrowser.open(url)
        except Exception:
            pass

    def open_profile(self):
        try:
            import webbrowser
            owner = GITHUB_REPO.split("/")[0]
            webbrowser.open(f"https://github.com/{owner}")
        except Exception:
            pass

    @staticmethod
    def _version_gt(a, b):
        """True if version a > b ('1.2.0' > '1.1.9'; '1.0' == '1.0.0')."""
        def parts(v):
            out = []
            for p in v.split("."):
                try: out.append(int(p))
                except Exception: out.append(0)
            while out and out[-1] == 0:
                out.pop()
            return out
        return parts(a) > parts(b)

    def _moving(self):
        """Is anything on screen moving or counting down (60 frames a second)?"""
        return bool(self.animating or self.pop_tiles or self.toast
                    or self.flash or self._score_pops
                    or self.capturing_action is not None or self._fx_alive()
                    or time.monotonic() < self._glow_pilot_until)

    def _busy(self):
        """Should the loop run at frame rate (the pilot flying counts too)?"""
        return self._moving() or self.pilot.running or self._link_flying

    def frame(self, dt):
        """One frame: input already handled; advance, think, draw."""
        self._dt = dt
        self._draw_secs, self._draw_noted = 0.0, False
        pc = time.perf_counter
        t_ = [pc()]                         # where a slow frame went (the input trace)
        if self.animating:
            self.anim_time += dt
            if self.anim_time >= self.anim_dur: self.finish_move()
        t_.append(pc())
        # the brain thinks only while nothing moves on screen
        self.analyst.set_ui_busy(bool(self.animating or self.pop_tiles))
        if self.toast:
            self.toast[1] -= 1
            if self.toast[1] <= 0: self.toast = None
        self._poll_brain()
        t_.append(pc())
        self._tick_tip()
        t_.append(pc())
        self._pilot_step()
        self._link_step()
        t_.append(pc())
        if getattr(self, "update_status", "") == "apply":
            self._apply_update()
        self._flush_saves()
        t_.append(pc())
        self._frame_parts = [(n, t_[i + 1] - t_[i]) for i, n in
                             enumerate(("slide end", "coach", "tip", "pilot", "saves"))]
        # Draw only when something on screen can have changed. A full frame is
        # a hi-res render plus a smooth downscale; idle, the game used to do
        # it 20 times a second for nothing (measured: ~18% of a core at rest -
        # the battery drain). Input, motion and any change of what is shown
        # redraw at once; a redraw a second covers anything else.
        now = time.monotonic()
        sig = self._scene_sig()
        # while the pilot only thinks, nothing moves but the spark on its
        # chip: 30 frames a second is plenty, and on a weak computer the
        # thinking gets the rest of the core
        if not (self._moving() or self._force_draw or sig != self._last_sig
                or now - self._last_draw >= (1 / 30 if self.pilot.running else 1.0)):
            return
        self._force_draw = False
        self._last_sig, self._last_draw = sig, now
        t0 = time.perf_counter()
        if self.state=="game": self.draw_game()
        elif self.state=="settings": self.draw_settings()
        elif self.state=="preferences": self.draw_preferences()
        elif self.state=="puzzle": self.draw_puzzle()
        elif self.state=="pilot_task": self.draw_task()
        elif self.state=="pilot": self.draw_pilot_panel()
        if self._render_surf.get_size() == (self.win_w, self.win_h):
            self.window.blit(self._render_surf, (0, 0))      # lowest quality: no shrink
        else:
            # smooth-downscale the hi-res render surface onto the window
            pygame.transform.smoothscale(self._render_surf, (self.win_w, self.win_h),
                                         self.window)
        pygame.display.flip()
        self._draw_secs = time.perf_counter() - t0
        if self.animating:
            self._draw_noted = True
            self._note_frame_time(self._draw_secs)
        if self._busy():
            self._note_stall_window(self._draw_secs)

    def _note_frame_time(self, secs):
        """Frames while tiles slide are the ones that must keep up. If they
        typically take longer than SLOW_FRAME, this computer draws at a lower
        quality from now on (and next time - it is saved). On a fast machine
        a frame is ~9 ms at the top quality (measured 3.12.2026), so only a
        slow one ever steps down. A new start tries the top quality again
        until it stepped down on QUALITY_TRIES starts: a busy moment (a
        build, an update) does not blur the game for good."""
        ft = self._frame_times
        ft.append(secs)
        if len(ft) < 30:
            return
        slow = sorted(ft)[len(ft) // 2] > SLOW_FRAME
        ft.clear()
        if slow:
            self._step_quality_down()

    def _note_stall_window(self, secs):
        """A computer can draw a typical frame fast and still stall now and
        then, when the drawing uses up its share of the processor (measured
        on a capped one-core machine: frames of 300 ms every second pilot
        move while the median was 5 ms - and none at all at the lower
        quality). Every frame drawn while something moves counts here, the
        pilot's thinking frames too. Stalls in two windows of 30 running
        step the quality down; one window can be another program's hiccup."""
        st = self._stall_times
        st.append(secs)
        if len(st) < 30:
            return
        hitchy = sum(1 for x in st if x > HITCH_FRAME) >= 2
        st.clear()
        self._hitchy_runs = self._hitchy_runs + 1 if hitchy else 0
        if self._hitchy_runs >= 2:
            self._step_quality_down()

    def _step_quality_down(self):
        self._hitchy_runs = 0
        lower = [q for q in RENDER_QUALITIES if q < self._quality]
        if lower:
            self._set_quality(lower[0])
            self.cfg["render_quality"] = self._quality
            self.cfg["quality_drops"] = self.cfg.get("quality_drops", 0) + 1
            self._cfg_dirty = True

    def _set_quality(self, q):
        self._quality = q
        self.SS = q * self.win_w / self.W
        self._render_surf = pygame.Surface((round(q * self.win_w),
                                            round(q * self.win_h))).convert_alpha()
        self.screen = ScaledScreen(self._render_surf, self.SS)
        self.__dict__.pop("_glow_cache", None)     # sized for the old scale
        self.__dict__.pop("_pilot_png_cache", None)
        self._load_fonts()
        self._force_draw = True

    _force_draw = True
    _coach_behind = False
    # the pilot's own window (pilotlink): the game hands it each settled
    # board (a number for each), it answers with a move for that number
    plink = None
    _link_flying = False
    _link_landing = False      # "one move": its move still to make, then it lands
    _link_move = None          # (number, direction) - its answer, made at the pace
    _link_seq = 0
    _link_sig = None           # what the last board it was told looked like
    _link_cfg_sent = None
    _link_ready_at = 0.0
    _link_fly_asked = False    # TWENTY49_PILOT_FLY: fly as soon as it opens (tests without a mouse)
    _link_env_opened = False   # ... and the game opened it by itself, once
    _hitchy_runs = 0
    _last_sig = None
    _last_draw = 0.0

    def _scene_sig(self):
        """What the screen shows, cheaply - a change means a redraw."""
        b = self.board
        return (self.state, id(b), tuple(map(tuple, b.grid)), b.score, b.size,
                id(self._tip), self._confirm, self.confessing, self.praising,
                getattr(self, "update_status", None),
                round(getattr(self, "update_progress", 0) or 0, 2),
                getattr(self, "update_available", None), self.won, self.keep_going,
                self._armed_clean, getattr(self, "_drag_from", None) is not None,
                self._task_src, self._task_dst, self._task_corner)

    def run(self):
        self.running = True
        try:
            while self.running:
                if self._busy():
                    dt = self.clock.tick(60)/1000.0
                    events = pygame.event.get()
                else:
                    # nothing moves: sleep until input arrives (instantly)
                    # or 100 ms pass (frame() draws only on a change)
                    first = pygame.event.wait(100 if self.analyst.idle() else 8)
                    events = ([first] if first.type != pygame.NOEVENT else []) \
                        + pygame.event.get()
                    dt = self.clock.tick()/1000.0
                for e in events: self.handle_event(e)
                if not self.running:
                    break
                t_frame = time.perf_counter()
                self.frame(min(dt, 0.1))
                if _TRACE_INPUT:
                    ms = (time.perf_counter() - t_frame) * 1000
                    if ms > 40:
                        # where it went: the drawing (and whether it counted
                        # for the quality), or something else in the frame
                        parts = "".join(", %s %.0f" % (n, v * 1000) for n, v in
                                        getattr(self, "_frame_parts", ()) if v >= 0.005)
                        _trace("slow frame %.0f ms (draw %.0f%s%s, quality %.1f, stall runs %d)"
                               % (ms, self._draw_secs * 1000,
                                  " counted" if self._draw_noted else "", parts,
                                  self._quality, self._hitchy_runs))
                if not getattr(self, "_first_frame", False):
                    self._first_frame = True
                    _trace("first frame on screen")
        finally:
            self.shutdown()

    def shutdown(self):
        self._link_close()                 # the pilot's window goes with the game
        self.hotkeys.restore()
        self._finish_now()
        save_game_state(self._game_state())
        # On quit: don't persist unconfessed cheat changes.
        if self.cheat_dirty and self._profiles_snapshot is not None:
            self.cfg["profiles"] = self._profiles_snapshot
        # Restore built-in modes (never wipe them!) unless cheats are kept.
        self.cfg = finalize_config_for_quit(self.cfg)
        save_config(self.cfg)
        # if audio is still trying to open (no device: it can take seconds),
        # don't tear SDL down under it - the process is ending anyway
        t = getattr(self, "_audio_thread", None)
        if t is None or not t.is_alive():
            pygame.quit()


def main():
    updated_from = next((a.split("=", 1)[1] for a in sys.argv[1:]
                         if a.startswith("--updated-from=")), None)
    # right after an update the previous copy may still be closing: wait
    if not acquire_single_instance(wait=8.0 if updated_from is not None else 0.0):
        return          # another copy is running: it was brought to the front
    _cleanup_after_update()
    game = Game()
    if updated_from is not None:
        game.toast = [game.L("updated_to").format(v=APP_VERSION), 240]
    game.run()


def _crash_report(text, show=True):
    """The game fell over: keep what happened in crash.log (next to the
    settings - the newest at the end, the file kept small) and say so in a
    plain box, in the player's language - a windowed exe would otherwise just
    vanish, and a report "it doesn't run" would come with nothing to go on."""
    path = os.path.join(os.path.dirname(CONFIG_PATH), "crash.log")   # next to the settings
    try:
        old = ""
        if os.path.exists(path):
            with open(path, encoding="utf-8", errors="replace") as f:
                old = f.read()[-60000:]          # the last few reports are enough
        head = "=== %s  2049 %s  %s  python %s\n" % (
            time.strftime("%Y-%m-%d %H:%M:%S"), APP_VERSION, sys.platform, sys.version.split()[0])
        with open(path, "w", encoding="utf-8") as f:
            f.write(old + head + text.rstrip() + "\n\n")
    except Exception:
        pass
    if not show or sys.platform != "win32":
        return path
    try:
        lang = "he"
        try:
            lang = load_config().get("language", "he")
        except Exception:
            lang = _system_language()
        import ctypes
        if lang == "he":
            msg = ("המשחק נתקל בבעיה ונסגר.\n\nפרטי התקלה נשמרו בקובץ:\n%s\n\n"
                   "אפשר לפתוח את המשחק שוב. אם זה חוזר - שלחו את הקובץ למפתח." % path)
            flags = 0x10 | 0x80000 | 0x100000      # error icon, right-aligned, RTL reading
        else:
            msg = ("The game hit a problem and closed.\n\nThe details were saved in:\n%s\n\n"
                   "You can open the game again. If it keeps happening, send that file to the developer." % path)
            flags = 0x10
        ctypes.windll.user32.MessageBoxW(None, msg, "2049", flags)
    except Exception:
        pass
    return path


def _thread_crash(args):
    # a background helper (the brain, the update check) failing: logged, no box
    import traceback
    _crash_report("".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)),
                  show=False)


if __name__ == "__main__":
    threading.excepthook = _thread_crash
    try:
        main()
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException:
        import traceback
        _crash_report(traceback.format_exc())
        sys.exit(1)
