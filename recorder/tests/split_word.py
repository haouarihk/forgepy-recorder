"""A script word heard as two words ("TeamViewer" -> "team viewer") must not end the line early."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from continuous import StreamFollower


def run(lines, heard, gap=0.2):
    f, t, evs = StreamFollower(lines), 1.0, []
    for w in heard.split():
        if w.startswith("+"):                 # "+word": runs straight on from the one before
            w, t = w[1:], t - gap
        evs += f.feed_words([(w, t, t + 0.3)], True)
        t += 0.3 + gap
    return [(e.kind, e.line, round(e.a, 2)) for e in evs]


L = ["Similar to Parsec or TeamViewer.", "You type the PC ID."]
full = run(L, "similar to parsec or team viewer you type")
assert full == [("boundary", 0, 3.8)], full              # cut after "viewer", not after "team"
assert run(L, "similar to parsec or team +you're you")[0][2] == 3.6        # second half misheard
assert run(L, "similar to parsec or teamviewer you") == [("boundary", 0, 3.3)]
assert run(L, "similar to parsec or team you type") == [("boundary", 0, 3.3)]   # second half never heard
assert run(L, "similar to parsec or team +of +your you type")[0][2] == 3.9      # second half heard as two words
r = run(["So there's this tool called RustDesk.", "It lets you control it."], "so there's this tool called rust desk it lets")
assert r == [("boundary", 0, 4.3)], r              # "desk" ends at 4.3 s
print("split word ok")
