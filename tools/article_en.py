# -*- coding: utf-8 -*-
"""The English article, made from the Hebrew one.

    python tools/article_en.py            writes article_en.html
    python tools/article_en.py --check    changes nothing; fails when it is out of date

article.html is the source: its look, its demos and its numbers are shared.
tools/article_en.txt holds the words - blocks of two lines, a Hebrew line of
article.html and the same line in English. After any change to article.html,
run this: a line that has no English yet is named, so nothing is left behind.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HEBREW = re.compile("[֐-׿]")

# what is laid out for right-to-left by physical sides, turned around
LTR = """
/* ---------- English: left to right ---------- */
.progress { right: auto; left: 0; background: linear-gradient(to right, var(--t2), var(--t8), var(--t32), var(--t128), var(--t2048)); }
.toc a { padding: 4px 14px 4px 6px; }
.stat .n, th, td, td.num { text-align: left; }
.tl::before { right: auto; left: 33px; }
.tl .yr { right: auto; left: 0; }
.live .go span { padding: 14px 26px 14px 22px; }
.live .bar i { background-image: linear-gradient(to right, var(--t8), var(--t32), var(--t2048), var(--t4096), var(--t8192), var(--t16384), var(--t131072)); background-position: left; }
.live .ways .s { text-align: right; }
"""


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def pairs():
    out = {}
    for block in read(os.path.join("tools", "article_en.txt")).strip().split("\n\n"):
        he, en = block.split("\n")
        out[he] = en
    return out


def build():
    """(the English page, the Hebrew lines that have no English yet)"""
    words, out, missing = pairs(), [], []
    for line in read("article.html").split("\n"):
        he = line.strip()
        if HEBREW.search(he):
            if he in words:
                line = line.replace(he, words[he])
            else:
                missing.append(he)
        out.append(line)
    page = "\n".join(out)
    for old, new in (('<html lang="he" dir="rtl">', '<html lang="en" dir="ltr">'), ("</style>", LTR + "</style>")):
        if page.count(old) != 1:
            raise SystemExit("article.html: expected one %r" % old)
        page = page.replace(old, new)
    return page, missing


def main():
    page, missing = build()
    for he in missing:
        sys.stdout.buffer.write(("no English yet: %s\n" % he).encode("utf-8"))
    if missing:
        return 1
    path = os.path.join(ROOT, "article_en.html")
    if "--check" in sys.argv:
        ok = os.path.exists(path) and read("article_en.html") == page
        print("up to date" if ok else "out of date: run tools/article_en.py")
        return 0 if ok else 1
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(page)
    print("article_en.html written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
