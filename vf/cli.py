"""forge: build narrated chapter videos.   forge --help"""
import argparse
import json
import os
import shutil
import subprocess
import sys

from . import pipeline, render
from .config import FORGE, Chapter
from .timewarp import Warp


def cmd_new(a):
    dst = os.path.abspath(a.path)
    os.makedirs(dst, exist_ok=True)
    cid = a.id or os.path.basename(dst)
    for f in ("chapter.toml", "scenes.py", "script.txt"):
        if os.path.exists(os.path.join(dst, f)):
            print("exists, skipped:", f)
            continue
        txt = open(os.path.join(FORGE, "templates", f)).read().replace("{{ID}}", cid).replace("{{TITLE}}", a.title or cid)
        open(os.path.join(dst, f), "w").write(txt)
    print(f"scaffolded {dst}\nnext: edit script.txt, then `forge record {dst}`, then edit `events` (top of chapter.toml) and scenes.py, then `forge build {dst}`")


def cmd_takes(a):
    ch = Chapter(a.chapter)
    sys.path.insert(0, ch.cfg["recording"]["recorder_dir"])
    from scripttext import split_takes
    for i, t in enumerate(split_takes(open(ch.script).read()), 1):
        print(f"{i:2d}  {t}")


def cmd_record(a):
    ch = Chapter(a.chapter)
    rd = ch.cfg["recording"]["recorder_dir"]
    dst = ch.p(f"{ch.id}.txt")           # recorder names the session after the file, so it becomes "<id>-<time>"
    shutil.copy(ch.script, dst)
    subprocess.Popen([os.path.join(rd, "run.sh"), dst], start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("recorder started; recordings land in", os.path.join(rd, "recordings"))


def cmd_build(a):
    ch = Chapter(a.chapter)
    ran = pipeline.build(ch, force=a.force, from_stage=a.from_stage)
    ok, lines = pipeline.verify(ch)
    print("\n".join(lines))
    if a.open:
        cmd_open(a)
    print("\nOK" if ok else "\nCHECKS FAILED", "->", ch.p("chapter.mp4"))
    return 0 if ok else 1


def cmd_stills(a):
    ch = Chapter(a.chapter)
    tlp = ch.p("timeline.json")      # no recording yet -> design timeline (times are design seconds)
    warp = Warp(json.load(open(tlp))["anchors"]) if os.path.exists(tlp) and not a.design else Warp()
    for p in render.stills(ch, warp, a.times):
        print(p)


def cmd_preview(a):
    ch = Chapter(a.chapter)
    mod = ch.load_scenes()
    out = ch.p("preview.mp4")
    render.video(ch, Warp(), mod.DESIGN_DUR, print, out=out)
    print("preview (silent, design timing):", out)
    if a.open:
        subprocess.Popen(["mpv", "--force-window=yes", out], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def cmd_join(a):
    parts = [Chapter(c).p("chapter.mp4") for c in a.chapters]
    for p in parts:
        if not os.path.exists(p):
            raise SystemExit(f"not built yet: {p}")
    lst = os.path.join(os.path.dirname(os.path.abspath(a.out)), ".join_list.txt")
    open(lst, "w").write("".join(f"file '{p}'\n" for p in parts))
    target = a.out if not a.music else a.out + ".nomusic.mp4"
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst,
                    "-c", "copy", "-movflags", "+faststart", target], check=True)
    os.remove(lst)
    if a.music:
        from . import music
        music.add_music(target, a.music, a.out, a.music_db, a.duck_db, log=print)
        os.remove(target)
    print("joined", len(parts), "parts ->", a.out)


def cmd_status(a):
    ch = Chapter(a.chapter)
    k = pipeline.keys(ch)
    st = json.load(open(ch.p("state.json"))) if os.path.exists(ch.p("state.json")) else {}
    for s in pipeline.STAGES:
        print(f"{s:10s} {'up to date' if st.get(s) == k[s] else 'needs run'}")


def cmd_open(a):
    ch = Chapter(a.chapter)
    subprocess.Popen(["mpv", "--force-window=yes", ch.p("chapter.mp4")], start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    p = argparse.ArgumentParser(prog="forge", description=__doc__)
    sp = p.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("new", help="scaffold a chapter folder"); s.add_argument("path"); s.add_argument("--id"); s.add_argument("--title"); s.set_defaults(f=cmd_new)
    s = sp.add_parser("takes", help="list the numbered takes of the script"); s.add_argument("chapter"); s.set_defaults(f=cmd_takes)
    s = sp.add_parser("record", help="open the voiceover recorder with this chapter's script"); s.add_argument("chapter"); s.set_defaults(f=cmd_record)
    s = sp.add_parser("build", help="clean, sync, render, mix, mux and verify (cached)"); s.add_argument("chapter")
    s.add_argument("--force", nargs="+", choices=pipeline.STAGES); s.add_argument("--from", dest="from_stage", choices=pipeline.STAGES)
    s.add_argument("--open", action="store_true"); s.set_defaults(f=cmd_build)
    s = sp.add_parser("stills", help="render still frames at real times (seconds)"); s.add_argument("chapter"); s.add_argument("times", nargs="+", type=float); s.add_argument("--design", action="store_true", help="times are design-timeline seconds"); s.set_defaults(f=cmd_stills)
    s = sp.add_parser("preview", help="silent preview at design timing (no recording needed)"); s.add_argument("chapter"); s.add_argument("--open", action="store_true"); s.set_defaults(f=cmd_preview)
    s = sp.add_parser("join", help="concatenate built chapters into one video"); s.add_argument("out"); s.add_argument("chapters", nargs="+"); s.add_argument("--music", help="audio file to run under the whole video"); s.add_argument("--music-db", type=float, default=-34.0, help="loudness of the music bed in LUFS (default -34; narration is -18)"); s.add_argument("--duck-db", type=float, default=4.0, help="how much the music dips under speech"); s.set_defaults(f=cmd_join)
    s = sp.add_parser("status", help="which stages need to run"); s.add_argument("chapter"); s.set_defaults(f=cmd_status)
    s = sp.add_parser("open", help="play the built chapter"); s.add_argument("chapter"); s.set_defaults(f=cmd_open)
    a = p.parse_args()
    sys.exit(a.f(a) or 0)


if __name__ == "__main__":
    main()
