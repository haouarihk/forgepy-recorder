"""Continuous recording: follow the reader through the script and cut the single raw stream into per-line
attempts.

StreamFollower  - pure logic. Eats recogniser words (with stream timestamps), keeps track of which line is being
                  read and emits events: 'boundary' (line N ended, line N+1 began), 'close' (a line ended with
                  nothing following yet), 'retake' (the reader started a line again), 'discard'.
StreamCutter    - glue. On each event it cuts the raw stream (segment.py), writes the attempt WAV through the
                  Session and keeps memory trimmed. No Qt in here, so it is easy to test.
"""
from dataclasses import dataclass

import numpy as np

import segment
from tracker import NUMWORDS, ScriptTracker, similarity

# silence (s) after the last matched word before a line is closed without waiting for the next one
HOLD_DONE = 0.6        # every word of the line was heard
HOLD_ONE_SHORT = 1.4   # last word missing (misread / out of vocabulary)
HOLD_MOSTLY = 2.5      # >= 70 % of the line heard


@dataclass
class Event:
    kind: str                 # boundary | close | retake | discard
    line: int
    a: float | None = None    # stream time the last word of `line` ends
    b: float | None = None    # stream time the first word of the next line starts (boundary only)
    fs: float | None = None   # stream time the first word of `line` starts
    from_line: int | None = None


def _sim(a, b):
    return a == b or similarity(a, b) >= 0.8


class StreamFollower:
    def __init__(self, lines, start_line=0, stop_after=False):
        self.lines = lines
        self.stop_after = stop_after
        self.cur = start_line
        self.tr = ScriptTracker(lines[start_line])
        self.first_start = None
        self.last_end = None
        self._glue = 0              # words still allowed to belong to a split last word
        self.stray = []             # (start, end) of unmatched words heard since the last matched one
        self.resume = None          # line to continue with after a retake of an earlier line
        self.done = False
        self.want_flush = False
        self._t_done = 0.0          # stream time up to which words have been processed
        self._lw = []               # every word heard in the current line [(w, s, e)]
        self._probe = None          # tracker on the NEXT line, to notice a line whose end was never recognised
        self._probe_hits = []
        self._probe_skip = 0
        self._bprobes = {}          # trackers on the previous lines: has the reader gone back to redo one?
        self._hist = []             # last words heard in the current line (for retake detection)

    # ---- helpers -----------------------------------------------------
    def _next_idx(self):
        if self.stop_after:
            return None
        if self.resume is not None:
            return self.resume
        return self.cur + 1 if self.cur + 1 < len(self.lines) else None

    def _go(self, nx, tracker=None):
        self.cur = nx
        self.tr = tracker or ScriptTracker(self.lines[nx])
        self._glue = 0
        self.first_start = None
        self.last_end = None
        self.stray = []
        self._hist = []
        self._lw, self._probe, self._probe_hits = [], None, []
        self._bprobes = {}
        if self.resume == nx:
            self.resume = None

    def _near_end(self):
        t = self.tr
        return t.pos >= max(1, t.n - 2) or t.pos >= 0.85 * t.n

    def complete(self):
        t = self.tr
        return t.pos >= t.n or (t.n >= 3 and t.pos >= t.n - 1)

    # ---- words in ----------------------------------------------------
    def feed_words(self, words, final):
        """words: [(text, start_s, end_s)] of the current utterance so far (partials hold back the last,
        still forming, word)."""
        stable = list(words) if final else list(words)[:-1]
        # partials get revised, so select by time (not by position): only words that start after what was handled
        new = [x for x in stable if x[1] >= self._t_done - 0.02]
        evs = []
        for w, s, e in new:
            self._t_done = max(self._t_done, e)
            w = "".join(c for c in w.lower() if c.isalnum() or c == "'")
            if w:
                evs += self._word(w, s, e)
        return evs

    def _word(self, w, s, e):
        if self.done:
            return []
        self.want_flush = False
        self._hist = (self._hist + [(w, s, e)])[-3:]
        r = self._maybe_retake()
        if r:
            return [r]
        tr = self.tr
        if self.first_start is None:
            self.first_start = s
        nx = self._next_idx()
        self._lw.append((w, s, e))
        if not self.stop_after and tr.pos <= 1:
            ev = self._back_probe(w)
            if ev:
                return [ev]
        if tr.pos < tr.n:
            if tr._match_word(w):
                self.last_end = e
                self.stray = []
                return []
            if nx is not None and self.last_end is not None and self._near_end():
                nt = ScriptTracker(self.lines[nx])
                if nt._match_word(w) and nt.pos == 1:     # an unmatched word that is the first word of the next line
                    return [self._boundary(nx, s, e, nt)]
            self.stray.append((s, e))                       # ad-lib / misread: not trusted, but remembered
            self._probe_feed(nx, w)
            return self._resync(nx) if self._probe_ready() else []
        # line fully heard
        if tr.tail:
            self._glue = 3                                  # the rest may come back as up to 3 odd words
        if self._glue and self.last_end is not None:
            matched = bool(tr.tail) and tr._match_word(w)
            if matched or s - self.last_end < 0.12:         # no pause: still that word, even if misheard
                self._glue = 0 if matched else self._glue - 1
                self.last_end = e
                return []
            self._glue = 0
        if w in NUMWORDS and tr._after_digit:             # tail of a spoken number ("eighty oh oh six")
            self.last_end = e
            return []
        if nx is not None and self.last_end is not None:
            return [self._boundary(nx, s, e, None)]
        return []                                          # trailing ad-lib after the last line

    def _back_probe(self, w):
        """Line just started (barely anything of it matched) but the words heard match the OPENING of one of the
        last three lines, even with misheard words between: the reader went back to redo that line."""
        for L in range(self.cur - 1, max(-1, self.cur - 4), -1):
            nt, hits, skip = self._bprobes.setdefault(L, [ScriptTracker(self.lines[L]), [], 0])
            if nt.n < 3:
                continue
            idx = len(self._lw) - 1
            if nt._match_word(w):
                if not hits and nt.pos > 2:
                    self._bprobes[L] = [ScriptTracker(self.lines[L]), [], 0]
                    continue
                if not hits:
                    self._bprobes[L][2] = nt.pos - 1
                hits.append(idx)
            if hits and idx - hits[-1] > 4:
                self._bprobes[L] = [ScriptTracker(self.lines[L]), [], 0]
                continue
            if len(hits) >= 3 and hits[-1] - hits[0] <= 6 and nt.pos <= len(hits) + 3:
                k = max(0, hits[0] - self._bprobes[L][2])
                old = self.cur
                if self.resume is None:
                    self.resume = old
                self.cur, self.tr = L, nt
                self.first_start, self.last_end = self._lw[k][1], self._lw[-1][2]
                self.stray, self._hist = [], self._lw[k:][-3:]
                self._lw, self._probe, self._probe_hits, self._bprobes = self._lw[k:], None, [], {}
                return Event("retake", L, from_line=old)
        return None

    def _probe_feed(self, nx, w):
        if nx is None:
            return
        if self._probe is None:
            self._probe, self._probe_hits = ScriptTracker(self.lines[nx]), []
        if self._probe._match_word(w):
            if not self._probe_hits and self._probe.pos > 2:       # must start at the opening words
                self._probe, self._probe_hits = ScriptTracker(self.lines[nx]), []
            else:
                if not self._probe_hits:
                    self._probe_skip = self._probe.pos - 1        # opening words that were misheard (not matched)
                self._probe_hits.append(len(self._lw) - 1)
        if self._probe_hits and len(self._lw) - 1 - self._probe_hits[-1] > 4:
            self._probe, self._probe_hits = ScriptTracker(self.lines[nx]), []

    def _probe_ready(self):
        h = self._probe_hits
        return (len(h) >= 3 and h[-1] - h[0] <= 6 and self._probe.pos <= len(h) + 2
                and self.last_end is not None and self.tr.pos >= 1)

    def _resync(self, nx):
        """The end of this line was never recognised but the next line's opening words were: cut before them."""
        k = max(0, self._probe_hits[0] - self._probe_skip)   # the misheard opening word(s) belong to the new line
        first_hit = self._probe_hits[0]
        b = self._lw[k][1]
        a = self._lw[k - 1][2] if k > 0 else self.last_end
        a = max(a, self.first_start or 0)
        ev = Event("boundary", self.cur, a=a, b=b, fs=self.first_start)
        probe, first, last = self._probe, self._lw[k], self._lw[-1]
        self._go(nx, probe)
        self.first_start, self.last_end, self._hist = first[1], last[2], self._lw_tail(first, last)
        return [ev]

    def _lw_tail(self, first, last):
        return [first, last][-3:]

    def _boundary(self, nx, s, e, nt):
        a, b = self._best_gap(s)
        ev = Event("boundary", self.cur, a=a, b=b, fs=self.first_start)
        w = self._hist[-1]
        self._go(nx, nt)
        self._hist = [w]
        if nt is None:
            self.tr._match_word(w[0])
        self.first_start = s
        self.last_end = e if self.tr.pos > 0 else None
        return ev

    def _best_gap(self, b):
        """Where does the line really end? Words heard after the last matched one (misreads of the line's own
        last word, or of the next line's first word) are ambiguous, so take the longest pause among them."""
        pts = [self.last_end] + [x for se in self.stray for x in se] + [b]
        gaps = [(pts[i + 1] - pts[i], i) for i in range(0, len(pts) - 1, 2)]
        _, i = max(gaps)
        return pts[i], pts[i + 1]

    def _maybe_retake(self):
        """Reader starts a line again (stumbled, or noticed an earlier line was bad). Evidence: the last two or
        three heard words match the opening words of the current line (after it was already underway) or of
        one of the last three lines (when the new line has barely started)."""
        h = [x for x in self._hist if self.first_start is None or x[1] >= self.first_start - 1e-6]
        if len(h) < 2:
            return None
        tr = self.tr
        if tr.pos < tr.n and _sim(h[-1][0], tr.words[tr.pos]):
            return None                                   # simply the next expected word
        cands = [self.cur] if tr.pos >= 3 else []
        if not self.stop_after and tr.pos <= 3:
            cands += range(self.cur - 1, max(-1, self.cur - 4), -1)
        for L in cands:
            nt = ScriptTracker(self.lines[L])
            if nt.n < 3:
                continue
            for win in ([h[-3:]] if len(h) == 3 else []) + [h[-2:]]:
                if L == self.cur and len(self._lw) - (len(win) - 1) < 3:
                    continue          # these ARE the opening words of the line being read, not a restart
                nt = ScriptTracker(self.lines[L])
                hits = [nt._match_word(win[0][0])]
                if not (hits[0] and nt.pos <= 2):          # must begin at the opening word(s) of the line
                    continue
                hits += [nt._match_word(x[0]) for x in win[1:]]
                ok = nt.pos <= (3 if len(win) == 2 else 4) and (all(hits) if len(win) == 2 else sum(hits) >= 2)
                if ok:
                    old = self.cur
                    if L != old and self.resume is None:
                        self.resume = old
                    self.cur, self.tr = L, nt
                    self.first_start, self.last_end = win[0][1], win[-1][2]
                    self.stray = []
                    self._hist = list(win)
                    self._lw, self._probe, self._probe_hits, self._bprobes = list(win), None, [], {}
                    if self.resume == L:
                        self.resume = None
                    return Event("retake", L, from_line=old)
        return None

    # ---- time passing ------------------------------------------------
    def tick(self, now_t, last_voice_t):
        """Call ~10x/s with the stream clock and the time speech-level sound was last heard."""
        if self.done or self.last_end is None:
            return []
        sil = now_t - max(last_voice_t, self.last_end)
        t = self.tr
        if t.pos >= t.n:
            hold = HOLD_ONE_SHORT if t.tail else HOLD_DONE
        elif t.n >= 3 and t.pos >= t.n - 1:
            hold = HOLD_ONE_SHORT
        elif t.pos >= 0.7 * t.n:
            hold = HOLD_MOSTLY
        else:
            return []
        if self.complete() and sil >= 0.45:
            self.want_flush = True        # last word is still held back as a partial: ask for the result now
        return self._close() if sil >= hold else []

    def _close(self):
        a = max([self.last_end] + [e for _, e in self.stray])   # nothing follows: keep any unmatched tail words
        ev = Event("close", self.cur, a=a, fs=self.first_start)
        nx = self._next_idx()
        if nx is None:
            self.done = True
        else:
            self._go(nx)
        return [ev]

    def force_next(self, now_t):
        """User pressed 'next line' while recording."""
        if self.done:
            return []
        if self.last_end is None:
            self.last_end = now_t - 0.3
            self.first_start = self.first_start if self.first_start is not None else self.last_end
        return self._close()

    def finish(self):
        """Recording stopped: save the line in progress if it was (nearly) read, else report it."""
        if self.done or self.last_end is None:
            return [Event("discard", self.cur)] if not self.done and self.first_start is not None else []
        t = self.tr
        if t.pos >= max(1, int(0.8 * t.n)):
            return self._close()
        return [Event("discard", self.cur)]


class StreamCutter:
    def __init__(self, mic, session, lines, start_line=0, stop_after=False, sr=48000, on_saved=None, on_note=None):
        self.mic, self.session, self.sr = mic, session, sr
        self.follower = StreamFollower(lines, start_line, stop_after)
        self.on_saved = on_saved or (lambda *a: None)
        self.on_note = on_note or (lambda msg: None)
        self.floor = 0              # first sample that may still belong to the line being read
        self.cur_start = None       # chosen start sample of the line being read (None: not known yet)
        self.saved = []             # (line, attempt_number, tail_quiet)
        self._voice_t = 0.0
        self._voice_check = 0.0

    @property
    def line(self):
        return self.follower.cur

    def now(self):
        return self.mic.n_samples / self.sr

    def feed(self, words, final):
        self._handle(self.follower.feed_words(words, final))

    def tick(self):
        now = self.now()
        if now - self._voice_check >= 0.1:
            self._voice_check = now
            self._voice_t = self._last_voice(now)
        self._handle(self.follower.tick(now, self._voice_t))

    def force_next(self):
        self._handle(self.follower.force_next(self.now()))

    def finish(self):
        self._handle(self.follower.finish())

    def _last_voice(self, now):
        s1 = self.mic.n_samples
        x = self.mic.get_samples(max(self.mic.first_available(), s1 - 5 * self.sr), s1)
        fr = segment.frame_rms(x, self.sr)
        if len(fr) == 0:
            return now
        v = np.nonzero(fr > segment.speech_threshold(x, self.sr))[0]
        return (s1 - len(x)) / self.sr + (v[-1] + 1) * segment.FRAME if len(v) else now - 5.0

    # ---- cutting -----------------------------------------------------
    def _handle(self, events):
        for ev in events:
            if ev.kind in ("boundary", "close"):
                self._save(ev)
            elif ev.kind == "retake":
                self.cur_start = None
                self.on_note(f"retake of line {ev.line + 1} detected")
            elif ev.kind == "discard":
                self.on_note(f"line {ev.line + 1} was not finished: nothing saved for it "
                             f"(the raw stream file still has the audio)")

    def _save(self, ev):
        sr, mic = self.sr, self.mic
        off = mic.first_available()
        x = mic.get_samples(off, mic.n_samples)
        if len(x) == 0:
            return
        fs = ev.fs if ev.fs is not None else ev.a
        if ev.b is not None:
            end, nxt = segment.cut_between(x, sr, off, ev.a, ev.b)
        else:
            end = segment.tail_end(x, sr, off, ev.a)
            nxt = end
        start = self.cur_start
        if start is None:
            start = segment.head_start(x, sr, off, fs, max(self.floor, off))
        if end - start < 0.1 * sr:
            self.on_note(f"line {ev.line + 1}: too short, not saved")
        else:
            y = mic.get_samples(start, end)
            path, peak = self.session.add_attempt(ev.line, y)
            quiet = segment.tail_is_quiet(y, sr)
            n = len(self.session.takes[ev.line]["attempts"])
            self.saved.append((ev.line, n, quiet))
            self.on_saved(ev.line, n, len(y) / sr, peak, quiet)
        self.floor = nxt
        self.cur_start = nxt if ev.b is not None else None
        mic.trim_before(nxt - int(0.5 * sr))
