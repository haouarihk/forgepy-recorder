"""End-to-end test of continuous mode (offscreen GUI, no microphone).

Synthesises CONTINUOUS speech with espeak-ng for 5 lines with gaps of 0.0 s / 0.2 s / 0.6 s between the lines,
feeds it in real time through MicStream.process_block (the same path the sounddevice callback uses) after
pressing "record from here" once, and checks the saved attempts against the known layout of the stream:
  - every line is its own attempt in the right take, exactly one each, cut sample-accurately from the stream
  - no attempt is missing its first or last word (the attempt covers the whole speech of the line)
  - the last 0.15 s of every attempt is quiet room tone (the downstream tool's own truncation test)
  - each attempt transcribes (vosk) to its own line
  - the manifest is valid and `selected` is 0-based
Extra cases: a misread last word (tracker never sees the end of line 3 but must still advance), words with NO
pause at all (only checks that nothing is clipped), and automatic retake detection (false start + whole line
redone + a previous line redone later) without clicking anything.
"""
import difflib, json, os, subprocess, sys, tempfile, time
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ.update(QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME=tmp)
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np, soundfile as sf, vosk
from scipy.signal import fftconvolve, resample_poly
from PyQt6.QtWidgets import QApplication
import app as A
import continuous, segment
from stt import find_model

SR = 48000
A.REC_DIR = Path(tmp) / "rec"
A.audio.list_input_devices = lambda: []     # never open the real microphone
qa = QApplication([]); qa.setStyleSheet(A.STYLE)
w = A.Main(); w.resize(1280, 860); w.show()
if w.mic.stream is None:
    w.mic.stream = object()          # no microphone here: blocks are fed by hand
w.autobox.setChecked(True)

LINES = ["Use a strong password for every account.",
         "The router is the first line of defense.",
         "Open the file and read the first page.",
         "Turn on automatic updates for everything.",
         "Always lock the door when you leave home."]
fails = []
ONLY = sys.argv[1] if len(sys.argv) > 1 else ""     # run one case: e2e_continuous.py retake


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def pump(sec):
    t = time.time()
    while time.time() - t < sec:
        qa.processEvents(); time.sleep(0.005)


def synth(text, speed=130):
    p = Path(tmp) / "s.wav"
    subprocess.run(["espeak-ng", "-s", str(speed), "-v", "en-us", "-w", str(p), text], check=True)
    x, sr = sf.read(str(p), dtype="float32")
    return (resample_poly(x, SR, sr) * 0.6).astype("float32")


def edges(x, thr=0.003):
    nz = np.nonzero(np.abs(x) > thr)[0]
    return int(nz[0]), int(nz[-1]) + 1


def trim(x, keep=0.02):
    a, b = edges(x)
    return x[max(0, a - int(keep * SR)): b + int(keep * SR)]


def build(pieces, lead=0.6, tail=3.0):
    """pieces: list of (audio | float seconds of silence, label). Returns stream and {label: (start, end)} of speech."""
    out, spans, pos = [np.zeros(int(lead * SR), "float32")], {}, int(lead * SR)
    for p, label in pieces:
        if isinstance(p, float):
            p = np.zeros(int(p * SR), "float32")
        elif label:
            a, b = edges(p)
            spans[label] = (pos + a, pos + b)
        out.append(p); pos += len(p)
    out.append(np.zeros(int(tail * SR), "float32"))
    return np.concatenate(out), spans


def feed_realtime(x):
    t0 = time.time()
    for k, i in enumerate(range(0, len(x), 480)):
        w.mic.process_block(x[i:i + 480].copy())
        while time.time() - t0 < (k + 1) * 0.01:
            qa.processEvents(); time.sleep(0.002)


vosk.SetLogLevel(-1); _model = vosk.Model(str(find_model()))


def transcribe(y):
    r = vosk.KaldiRecognizer(_model, 16000)
    z = resample_poly(np.concatenate([y, np.zeros(SR, "float32")]), 1, 3)
    r.AcceptWaveform((np.clip(z, -1, 1) * 32767).astype("<i2").tobytes())
    return json.loads(r.FinalResult())["text"]


def sim(a, b):
    return difflib.SequenceMatcher(None, a.lower().strip(". "), b).ratio()


def locate(stream, y, hint=None):
    """Sample offset of attempt y inside the stream; must be an exact slice (24-bit quantisation only).
    hint=(lo, hi): only look for it around that span (lines read twice are identical audio)."""
    base = 0
    if hint:
        base = max(0, hint[0] - 3 * SR)
        stream = stream[base:hint[1] + 3 * SR]
    c = fftconvolve(stream, y[::-1], mode="valid")
    e = np.concatenate([[0.0], np.cumsum(stream.astype("float64") ** 2)])
    win = np.sqrt(np.maximum(e[len(y):] - e[:-len(y)], 1e-12))[:len(c)]
    off = int(np.argmax(c / win))                      # normalised cross-correlation
    exact = len(y) + off <= len(stream) and float(np.max(np.abs(stream[off:off + len(y)] - y))) < 3e-7
    return off + base, exact


def run_case(name, lines, pieces, expect, tail_quiet=True, lead_pad=True, patch=None, start_from=None):
    """expect: {line_index: [label, ...]}  -> attempts of that take, in order, and the truth span of each."""
    if ONLY and ONLY not in name:
        return None
    print(f"\n== {name}")
    t0 = time.time()
    w.load_text("\n".join(lines), name.replace(" ", "-").replace("/", "-"))
    while not w.stt.ready.is_set() and time.time() - t0 < 90:
        pump(0.1)
    stream, spans = build(pieces)
    w.record_from_line(0)
    assert w.recording and w.mode == "stream", "did not start a continuous recording"
    if patch:
        patch()
    feed_realtime(stream)
    t1 = time.time()
    while w.recording and time.time() - t1 < 8:
        pump(0.1)
    auto = not w.recording
    if w.recording:
        w.stop_record()
    check(auto, "recording stopped by itself after the last line was read")
    w.grab().save(str(ROOT / "tests" / f"screenshot_{name.split()[0]}.png"))
    s = w.session
    man = json.loads((s.dir / "manifest.json").read_text())
    check(man["sample_rate"] == 48000 and man["channels"] == 1 and man["subtype"] == "PCM_24", "manifest header ok (48 kHz mono PCM_24)")
    check(len(list(s.dir.glob("stream_*.wav"))) == 1, "uncut raw stream kept next to the attempts")
    for i, labels in expect.items():
        t = man["takes"][i]
        check(len(t["attempts"]) == len(labels), f"take {i + 1}: {len(t['attempts'])} attempt(s), expected {len(labels)}")
        check(t["selected"] == len(t["attempts"]) - 1, f"take {i + 1}: selected={t['selected']} is 0-based newest")
        for k, a in enumerate(t["attempts"][:len(labels)]):
            y, sr = sf.read(str(s.dir / a["file"]), dtype="float32")
            check(sr == 48000 and abs(a["duration_s"] - len(y) / SR) < 1e-3, f"  {a['file']}: format/duration ok")
            off, exact = locate(stream, y, spans[labels[k]])
            check(exact, f"  {a['file']}: exact sample slice of the stream (no processing)")
            sp0, sp1 = spans[labels[k]]
            lead, tail = (sp0 - off) / SR, (off + len(y) - sp1) / SR
            check(lead >= 0 and tail >= 0, f"  {a['file']}: whole line inside (first word kept, last word kept)  lead {lead:.2f}s tail {tail:.2f}s")
            if tail_quiet:
                check(tail >= 0.15 and segment.tail_is_quiet(y, SR), f"  {a['file']}: last 0.15 s quiet (tail {tail:.2f}s)")
            if lead_pad:
                check(lead >= 0.09, f"  {a['file']}: >= 0.09 s of lead before the first word")
            txt = transcribe(y)
            best = max(range(len(LINES)), key=lambda j: sim(LINES[j], txt)) if lines is LINES else i
            check(best == i and sim(lines[i], txt) >= 0.6, f"  {a['file']}: transcribes to its own line ({sim(lines[i], txt):.2f}) '{txt}'")
    extra = [i for i in range(len(lines)) if i not in expect and man["takes"][i]["attempts"]]
    check(not extra, f"no attempts in unexpected takes {extra}")
    return man, stream, spans


def main():
    L = [synth(t) for t in LINES]
    print("natural silence around espeak lines (lead, tail):",
          [(round(edges(x)[0] / SR, 2), round((len(x) - edges(x)[1]) / SR, 2)) for x in L])

    # 1. gaps of 0.0 / 0.2 / 0.6 / 0.0 s between 5 lines (on top of the synthesiser's own silence)
    pieces = []
    for i, x in enumerate(L):
        pieces.append((x, f"L{i}"))
        pieces.append(([0.0, 0.2, 0.6, 0.0][i] if i < 4 else 0.0, None))
    run_case("gaps 0.0-0.2-0.6", LINES, pieces, {i: [f"L{i}"] for i in range(5)})

    # 2. the tracker never sees the end of line 3 (last word misread): must still advance
    orig = continuous.StreamFollower.feed_words
    def misread():
        def bad(self, words, final):
            return orig(self, [("blah" if t == "page" else t, s, e) for t, s, e in words], final)
        continuous.StreamFollower.feed_words = bad
    try:
        run_case("misread last word", LINES, pieces, {i: [f"L{i}"] for i in range(5)}, patch=misread)
    finally:
        continuous.StreamFollower.feed_words = orig

    tl = [LINES[0], LINES[2], LINES[3], LINES[4]]
    # 3. almost no pause: only ~40 ms between the speech of two lines (espeak's own silence removed). Nothing may be
    #    clipped. (Uses the four lines the small vosk model hears reliably when there is no pause between them.)
    pieces = []
    for j, i in enumerate((0, 2, 3, 4)):
        pieces += [(trim(L[i], 0.02), f"L{j}"), (0.0, None)]
    run_case("tight 40ms-pause", tl, pieces, {j: [f"L{j}"] for j in range(4)}, tail_quiet=False, lead_pad=False)

    # 4. automatic retake detection, nothing clicked: false start on line 2 (restart), then line 2 read once more
    #    after line 3 has been read. Expected: take 2 gets two attempts, neither contains the false start.
    sil = 0.5
    B = L[2]
    frag = B[:edges(B)[0] + int(1.4 * SR)]                    # first ~1.4 s of line 2, then it stops mid-line
    pieces = [(L[0], "L0"), (sil, None), (frag, "frag"), (sil, None), (B, "L1a"), (sil, None), (L[3], "L2"),
              (sil, None), (B, "L1b"), (sil, None), (L[4], "L3")]
    res = run_case("retake auto-detected", tl, pieces, {0: ["L0"], 1: ["L1a", "L1b"], 2: ["L2"], 3: ["L3"]})
    if res:
        man, stream, spans = res
        y, _ = sf.read(str(w.session.dir / man["takes"][1]["attempts"][0]["file"]), dtype="float32")
        off, _ = locate(stream, y, spans["L1a"])
        check(off >= spans["frag"][1], f"first attempt of line 2 does not contain the false start (starts {off / SR:.2f}s, "
                                       f"false start ends {spans['frag'][1] / SR:.2f}s)")

    print("\nFAILED:" if fails else "\nALL OK", *fails, sep="\n  " if fails else "")
    w.close()
    sys.exit(1 if fails else 0)


main()
