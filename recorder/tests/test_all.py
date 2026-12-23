import json, os, subprocess, sys, tempfile, time, queue
from pathlib import Path
import numpy as np, soundfile as sf
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripttext import split_takes, tokenize
from tracker import ScriptTracker
import audio

EXAMPLE = "# Title\n\n[intro]\n" + "\n".join(["The safest service is the one nobody can reach."] + [f"This is line number {i}." for i in range(2, 10)])

def test_split():
    t = split_takes(EXAMPLE); assert len(t) == 9 and t[0].startswith("The safest")
    assert split_takes("# T\nHello there. This is e.g. fine! Really?\n\n[pause]\nNext line") == \
        ["Hello there.", "This is e.g. fine!", "Really?", "Next line"]
    assert split_takes("- **Bold** [link](http://x.y) text.") == ["Bold link text."]

def test_tokenize():
    assert [t.norm for t in tokenize("Port-forwarding, WireGuard!")] == ["port", "forwarding", "wireguard"]

S = "Never expose the admin web interface on port 8006 to the internet."
def test_tracker_exact():
    t = ScriptTracker(S); t.feed(S.lower(), final=True); assert t.finished and t.end_reached()

def test_tracker_misreads_and_numbers():
    t = ScriptTracker(S)
    t.feed("never expose the prox mocks web interface on port eight thousand and six to the internet", final=True)
    assert t.finished

def test_tracker_skip_and_adlib():
    t = ScriptTracker(S)
    t.feed("um so never expose the web interface you know on port", final=True)
    assert 7 <= t.pos <= 10, t.pos      # skipped 'admin', ignored ad-libs

def test_tracker_partials_hold_last_word():
    t = ScriptTracker(S)
    t.feed("never expose the", final=False); assert t.pos == 2
    t.feed("never expose the admin web", final=False); assert t.pos == 4
    t.feed("never expose the admin web interface", final=True); assert t.pos == 6

def test_tracker_revision_and_repeat():
    t = ScriptTracker(S)
    t.feed("never expose a the", False); t.feed("never expose the admin", False)
    p = t.pos; t.feed("never expose", True); assert t.pos >= p   # repeating earlier words never moves back

def test_tracker_wireguard_split_and_end():
    t = ScriptTracker("use WireGuard or Tailscale today.")
    t.feed("use wire guard or tail scale", True)
    assert t.pos >= 4 and t.end_reached(True)

def test_wav_format_and_no_dropped_frames():
    d = tempfile.mkdtemp()
    for sub, bits in (("PCM_24", "PCM_24"), ("FLOAT", "FLOAT")):
        m = audio.MicStream(); p = Path(d) / f"{sub}.wav"
        stt_q = queue.Queue(maxsize=2)           # tiny queue: STT must drop, WAV must not
        m.start_recording(p, sub, stt_q)
        sig = (0.5 * np.sin(2*np.pi*440*np.arange(48000*3)/48000)).astype("float32")
        for i in range(0, len(sig), 480): m.process_block(sig[i:i+480].copy())
        frames, peak = m.stop_recording()
        info = sf.info(str(p))
        assert info.samplerate == 48000 and info.channels == 1 and info.subtype == bits
        assert frames == len(sig) == info.frames
        out, _ = sf.read(str(p), dtype="float32")
        assert np.max(np.abs(out - sig)) < (1e-6 if sub == "FLOAT" else 2e-7), np.max(np.abs(out-sig))
        assert abs(peak - 0.5) < 1e-3

def test_session_manifest_keeps_attempts_and_combines():
    d = Path(tempfile.mkdtemp()); s = audio.Session(d, "my script", ["A one.", "B two."])
    for i, n in ((0, 2), (1, 1)):
        for _ in range(n):
            p = s.next_attempt_path(i); x = np.full(48000, 0.1, "float32"); sf.write(p, x, 48000, subtype="PCM_24")
            s.commit(i, p, 48000, 0.1)
    assert len(list(d.glob("*/take_001_a0*.wav"))) == 2          # both attempts kept
    out = s.export_combined(gap=0.5)
    assert sf.info(str(out)).frames == 48000*2 + 24000 and sf.info(str(out)).subtype == "PCM_24"
    m = json.loads((s.dir / "manifest.json").read_text())
    assert m["takes"][0]["selected"] == 1 and len(m["takes"][0]["attempts"]) == 2 and m["combined"]["duration_s"] == 2.5
    s.select(0, 0); assert s.selected_file(0).name.endswith("a01.wav")

def test_stt_follows_espeak():
    from stt import SttWorker, find_model
    assert find_model() is not None
    w = Path(tempfile.mkdtemp()) / "t.wav"
    subprocess.run(["espeak-ng", "-s", "150", "-w", str(w), S.replace("8006", "eighty zero zero six")], check=True)
    x, sr = sf.read(str(w), dtype="float32")
    from scipy.signal import resample_poly
    x = resample_poly(x, 48000 // 1, sr) if sr != 48000 else x   # sr is 22050 -> fractional below
    stt = SttWorker(48000); stt.start()
    t0 = time.time()
    while not stt.ready.is_set() and time.time() - t0 < 60: time.sleep(0.1)
    assert stt.ready.is_set()
    x = np.concatenate([x, np.zeros(48000, "float32")])
    tr = ScriptTracker(S); heard = []
    for i in range(0, len(x), 4800):
        stt.in_q.put(x[i:i+4800].copy())
    deadline = time.time() + 20
    while time.time() < deadline and not tr.finished and not tr.end_reached(True):
        try: k, v = stt.out_q.get(timeout=0.5)[:2]
        except queue.Empty: continue
        if k in ("partial", "final"): heard.append(v); tr.feed(v, k == "final")
    stt.stop()
    print("heard:", [h for h in heard if h][-6:], "pos", tr.pos, "/", tr.n)
    assert tr.pos >= tr.n - 2

if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("ok", n)
