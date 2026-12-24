"""Fuzzy script-position tracker driven by speech-to-text output.

Feed it the words recognised so far; it advances a cursor through the take's
words. Tolerant of misrecognitions, skipped words, ad-libs and repeats.
"""
from difflib import SequenceMatcher
from scripttext import tokenize

NUMWORDS = set("""zero one two three four five six seven eight nine ten eleven twelve
thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty
sixty seventy eighty ninety hundred thousand million and oh""".split())

NEAR = 4      # normal look-ahead (words)
FAR = 12      # resync look-ahead, strict matching only


def similarity(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if len(a) < 3 or len(b) < 3:
        return 0.0
    if len(a) >= 4 and len(b) >= 4 and (a.startswith(b) or b.startswith(a)):
        return 0.9
    return SequenceMatcher(None, a, b).ratio()


class ScriptTracker:
    def __init__(self, text: str):
        self.tokens = tokenize(text)
        # indices (into self.tokens) of matchable words
        self.idx = [i for i, t in enumerate(self.tokens) if t.norm]
        self.words = [self.tokens[i].norm for i in self.idx]
        self.pos = 0          # number of matchable words consumed
        self._prev = []
        self._consumed = 0    # heard words of current utterance already processed
        self._prev_unmatched = ""
        self._after_digit = False
        self.tail = ""        # rest of a script word whose first half was heard ("team" of "teamviewer")

    # ---- state -------------------------------------------------------
    @property
    def n(self) -> int:
        return len(self.words)

    @property
    def finished(self) -> bool:
        return self.pos >= self.n

    @property
    def progress(self) -> float:
        return self.pos / self.n if self.n else 0.0

    def spoken_token_count(self) -> int:
        """Display tokens (from the start) considered spoken."""
        return self.idx[self.pos - 1] + 1 if self.pos > 0 else 0

    def next_token_index(self):
        return self.idx[self.pos] if self.pos < self.n else None

    def reset(self):
        self.pos = 0
        self.new_utterance()

    def new_utterance(self):
        self._prev = []
        self._consumed = 0
        self._prev_unmatched = ""
        self._after_digit = False

    # ---- matching ----------------------------------------------------
    def _match_word(self, w: str) -> bool:
        if self.tail:
            rest, self.tail = self.tail, ""
            if len(w) >= 2 and (similarity(w, rest) >= 0.6 or rest.startswith(w) or w.startswith(rest)):
                return True
        if self.pos >= self.n:
            return False
        # numbers: script "8006"/"81" vs spoken "eighty one"
        if w in NUMWORDS:
            if self._after_digit:
                return True  # absorbed continuation of a spoken number
            for k in range(0, NEAR + 1):
                if self.pos + k < self.n and any(c.isdigit() for c in self.words[self.pos + k]):
                    self.pos += k + 1
                    self._after_digit = True
                    return True
        self._after_digit = False
        best = (0.0, None)
        for k in range(0, NEAR + 1):
            j = self.pos + k
            if j >= self.n:
                break
            s = similarity(w, self.words[j]) - 0.04 * k
            if s > best[0]:
                best = (s, j)
        if best[1] is not None and best[0] >= 0.72:
            self.pos = best[1] + 1
            self._prev_unmatched = ""
            word = self.words[best[1]]
            if len(w) >= 4 and len(word) - len(w) >= 3 and word.startswith(w):
                self.tail = word[len(w):]
            return True
        # two spoken words forming one script word ("wire guard" -> wireguard)
        if self._prev_unmatched:
            cat = self._prev_unmatched + w
            for k in range(0, NEAR + 1):
                j = self.pos + k
                if j < self.n and similarity(cat, self.words[j]) >= 0.85:
                    self.pos = j + 1
                    self._prev_unmatched = ""
                    return True
        # resync further ahead: only strong, longish matches
        if len(w) >= 4:
            for k in range(NEAR + 1, FAR + 1):
                j = self.pos + k
                if j < self.n and len(self.words[j]) >= 4 and similarity(w, self.words[j]) >= 0.92:
                    self.pos = j + 1
                    self._prev_unmatched = ""
                    return True
        self._prev_unmatched = w
        return False

    @staticmethod
    def normalize_heard(text: str) -> list[str]:
        return [x for x in "".join(c if (c.isalnum() or c in "' ") else " " for c in text.lower()).split() if x]

    def feed(self, text: str, final: bool = False) -> bool:
        """Feed STT text for the current utterance. Partials hold back the
        last (still forming) word. Returns True if position advanced."""
        words = self.normalize_heard(text)
        usable = words if final else words[:-1]
        # recogniser may revise its hypothesis: reprocess from the first changed word
        k = 0
        while k < min(len(usable), len(self._prev)) and usable[k] == self._prev[k]:
            k += 1
        self._consumed = min(self._consumed, k)
        self._prev = list(usable)
        before = self.pos
        for w in usable[self._consumed:]:
            self._match_word(w)
        self._consumed = len(usable)
        if final:
            self.new_utterance()
        return self.pos != before

    def end_reached(self, final: bool = False) -> bool:
        """True if the take is complete; after a final result, being one
        word short counts (last word may be out-of-vocabulary)."""
        return self.pos >= self.n or (final and self.n >= 3 and self.pos >= self.n - 1)

    def mark_all(self):
        self.pos = self.n
