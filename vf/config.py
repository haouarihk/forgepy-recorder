"""Chapter config (chapter.toml) + path conventions."""
import glob
import importlib.util
import os
import sys
import tomllib

FORGE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULTS = {
    "video": {"fps": 60, "crf": 15},
    "recording": {"recorder_dir": os.path.join(FORGE, "recorder"), "session": "latest",
                  "session_glob": ""},
    "clean": {"lead": 0.15, "tail": 0.35, "rise_db": 12, "noise_drop_db": 10, "use_words": True},
    "pick": {"latest": True, "auto": True, "min_cov": 0.5, "margin": 0.2, "overrides": {}},
    "narration": {"first_start": 0.6, "min_gap": 0.3, "default_gap": 0.3, "gaps": {}, "starts": {},
                  "max_level_adjust_db": 4.0},
    "audio": {"video_lufs": -18.0, "true_peak": -1.5, "highpass": 75,
              "gate": {"threshold": 0.01, "ratio": 4, "range": 0.05, "attack": 5, "release": 200},
              "compressor": {"threshold": 0.06, "ratio": 3, "attack": 8, "release": 160, "makeup": 3},
              "sfx_dir": os.path.join(FORGE, "sfx"), "sfx_trim_db": -7.0},
    "events": [],
}


def _merge(base, over):
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


class Chapter:
    def __init__(self, path):
        path = os.path.abspath(path)
        self.dir = path if os.path.isdir(path) else os.path.dirname(path)
        with open(os.path.join(self.dir, "chapter.toml"), "rb") as f:
            raw = tomllib.load(f)
        for sec, val in raw.items():
            if isinstance(val, dict) and "events" in val:
                raise SystemExit(f"chapter.toml: `events` is inside [{sec}]. In TOML keys after a [section] header belong "
                                 f"to it, so put `events = [...]` at the very top of the file, before any [section].")
        self.cfg = _merge(DEFAULTS, raw)
        self.id = self.cfg.get("chapter", {}).get("id", os.path.basename(self.dir))
        self.build = os.path.join(self.dir, "build")
        os.makedirs(self.build, exist_ok=True)

    def p(self, *a):
        return os.path.join(self.build, *a)

    @property
    def script(self):
        return os.path.join(self.dir, self.cfg.get("chapter", {}).get("script", "script.txt"))

    @property
    def scenes_path(self):
        return os.path.join(self.dir, self.cfg.get("chapter", {}).get("scenes", "scenes.py"))

    def load_scenes(self):
        sys.path.insert(0, FORGE)
        spec = importlib.util.spec_from_file_location(f"scenes_{self.id}", self.scenes_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def session_dir(self):
        rec = self.cfg["recording"]
        root = os.path.join(rec["recorder_dir"], "recordings")
        if rec["session"] not in ("latest", ""):
            return rec["session"] if os.path.isabs(rec["session"]) else os.path.join(root, rec["session"])
        pat = rec.get("session_glob") or f"{self.id}-*"
        found = sorted(glob.glob(os.path.join(root, pat)), key=os.path.getmtime)
        if not found:
            raise SystemExit(f"no recording session matching {pat!r} in {root} (run: forge record <chapter-dir>)")
        return found[-1]
