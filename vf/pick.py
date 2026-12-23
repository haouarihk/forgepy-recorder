"""Stage 1: choose the best attempt per take (tool's own selection, 0-based) and clean it."""
import difflib
import json
import os

import soundfile as sf

from . import audio_clean, stt


def run(ch, log):
    cfg, rec = ch.cfg["pick"], ch.cfg["recording"]["recorder_dir"]
    sess = ch.session_dir()
    man = json.load(open(os.path.join(sess, "manifest.json")))
    os.makedirs(ch.p("cleaned"), exist_ok=True)
    cache_p = ch.p("attempt_scores.json")
    cache = json.load(open(cache_p)) if os.path.exists(cache_p) else {}
    out, notes = {}, []

    def score(take, k):
        a = take["attempts"][k]
        path = os.path.join(sess, a["file"])
        key = f"{sess}|{a['file']}|{os.path.getsize(path)}"
        if key not in cache:
            heard = stt.norm(stt.transcribe(path, rec))
            exp = stt.norm(take["text"])
            m = difflib.SequenceMatcher(None, exp, heard)
            cache[key] = sum(b.size for b in m.get_matching_blocks()) / max(1, len(exp))
        return cache[key]

    def truncated(take, k):
        """True if the recording stopped while you were still speaking (loud right up to the last sample)."""
        a = take["attempts"][k]
        path = os.path.join(sess, a["file"])
        key = f"trunc|{sess}|{a['file']}|{os.path.getsize(path)}"
        if key not in cache:
            x, sr = sf.read(path, dtype="float64")
            db = audio_clean._env_db(x, sr)
            tail = int(0.15 / audio_clean.HOP)
            cache[key] = bool(len(db) > tail and db[-tail:].max() > db.max() - cfg.get("truncated_db", 22.0))
        return cache[key]

    ovr = {int(k): v for k, v in cfg["overrides"].items()}
    for t in man["takes"]:
        i = t["index"]
        if not t["attempts"]:
            raise SystemExit(f"take {i} has no recording: {t['text'][:50]!r}")
        latest = cfg.get("latest", True)
        if latest:
            k, why = ovr.get(i, len(t["attempts"]) - 1), ("override" if i in ovr else "latest attempt")
        else:
            k = ovr.get(i, t["selected"] if t["selected"] is not None else len(t["attempts"]) - 1)
            why = "override" if i in ovr else "tool selection"
        if latest and len(t["attempts"]) > 1:       # never swap: only warn
            if truncated(t, k):
                notes.append(f"warning: take {i} latest attempt {k + 1} may end while you are still speaking - check it")
            elif score(t, k) < cfg["min_cov"]:
                notes.append(f"warning: take {i} latest attempt {k + 1} looks incomplete (coverage {score(t, k):.2f}) - check it")
        elif cfg["auto"] and i not in ovr and len(t["attempts"]) > 1:
            cov = score(t, k)
            if truncated(t, k):
                ok = [j for j in range(len(t["attempts"])) if not truncated(t, j)]
                best = max(ok, key=lambda j: (round(score(t, j), 2), j)) if ok else None
                if best is not None and score(t, best) >= cov - 0.05:
                    notes.append(f"take {i}: selected attempt {k + 1} was cut off while you were still speaking "
                                 f"-> used attempt {best + 1} ({score(t, best):.2f})")
                    k, why = best, "auto-swapped (cut off)"
            elif cov < cfg["min_cov"]:
                best = max(range(len(t["attempts"])), key=lambda j: score(t, j))
                if score(t, best) > cov + cfg["margin"]:
                    notes.append(f"take {i}: selected attempt {k + 1} looked incomplete "
                                 f"(coverage {cov:.2f}) -> used attempt {best + 1} ({score(t, best):.2f})")
                    k, why = best, "auto-swapped (incomplete)"
        a = t["attempts"][k]
        x, sr = sf.read(os.path.join(sess, a["file"]), dtype="float64")
        c = ch.cfg["clean"]
        words = None
        if c.get("use_words", True):
            wk = f"words|{sess}|{a['file']}|{os.path.getsize(os.path.join(sess, a['file']))}"
            if wk not in cache:
                try:
                    cache[wk] = stt.word_span(os.path.join(sess, a["file"]), rec)
                except Exception:
                    cache[wk] = None
            words = cache[wk]
        y, info = audio_clean.clean(x, sr, c["lead"], c["tail"], c["rise_db"], c["noise_drop_db"], words)
        if y is None:
            raise SystemExit(f"take {i}: no speech found in {a['file']}")
        sf.write(ch.p("cleaned", f"take_{i:03d}.wav"), y, sr, subtype=man.get("subtype", "PCM_24"))
        if info.get("refined"):
            notes.append(f"take {i}: trimmed noise before the first word / after the last ({', '.join(info['refined'])})")
        out[str(i)] = dict(info, text=t["text"], source=a["file"], attempt=k + 1, why=why, sr=sr,
                           duration=len(y) / sr)
    json.dump(cache, open(cache_p, "w"), indent=0)
    json.dump(out, open(ch.p("takes.json"), "w"), indent=1)
    for n in notes:
        log("note: " + n)
    log(f"{len(out)} takes cleaned from {os.path.basename(sess)} "
        f"({sum(v['edge_cuts'] for v in out.values())} edge clicks removed)")
    return out
