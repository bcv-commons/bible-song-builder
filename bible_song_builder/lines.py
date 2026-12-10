"""Lyric lines, voices and stanzas for one chapter.

Line breaks. Each clause line breaks the edition's verse at the EARLIEST target token any
of its words aligned to. That is our reading of "the target token aligned to the first
aligned word": in target order, not source order. Source order breaks badly because a
Hebrew line usually opens with a conjunction prefix (וַ) that BSB renders late or not at
all, and BSB reorders clauses (Ruth 1:6). The breaks of a verse are sorted, so a clause that
BSB moves ahead still gets its own line. A clause line with no aligned word adds no break;
it stays with the line before. A verse always starts a line. Without an alignment, one
verse is one line.

Stanzas. A new stanza starts after the line holding the last word of a clause line with
``para_end`` (Leningrad) or ``para_end_mam``, and at a new acrostic letter. A run longer than
``max_lines`` is split at verse starts by source signals (``break_strength``): a new episode,
"and now", a setting, a new participant, a change between narrator and speaker. The edition's
own headings and paragraphs count only if layout.toml / editions.toml give them weight.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import lru_cache

from . import cast, config, fetch, structure
from .align import Alignment
from .edition import BookText, Verse
from .textforms import Marks

OPENING = set("“‘\"'([{«‹¿¡—–-")    # line_start "list": default of layout.toml [text] line_start_punctuation
CLAUSE_END = set(".,;:!?…。，、；：！？")   # default of layout.toml [text] clause_end_punctuation


def count_units(text: str, mode: str = "words") -> int:
    """Length of a text in words, or in letters for scripts without spaces (layout.toml [text] count)."""
    if mode == "characters":
        return len(re.findall(r"[^\W\d_]", text))
    return len(re.findall(r"[^\W\d_]+", text))


@dataclass
class Speaker:
    id: str | None
    label: str | None          # the edition's own words for the speaker's name (notes file only)
    voice: str                 # voice class from config/cast.csv
    pointer: dict | None = None   # where the chapter has no words for the speaker: their main naming place (speaker_hits)


@dataclass
class LyricLine:
    cv: tuple[int, int]        # edition chapter, verse
    text: str
    first_token: int
    quote: str | None          # quotation id; None = narrator / the text's own voice
    speaker: Speaker | None
    row_seg: int | None        # clause segment that started this line (for tracing)
    para_end: bool = False     # a paragraph of the source ends in this line
    refrain: str | None = None   # (part of) a refrain the text repeats: "<passage-facts id>#<occurrence>"
    acrostic: str | None = None  # a new acrostic letter starts on this line
    selah: bool = False          # holds the word selah (fm.ps.selah)
    clause: str | None = None    # key of the clause that starts the line (clause-connectives / -columns)
    opening: list[str] | None = None  # at a verse start: the verse's first clause in source order and
                                      # its first top-level clause (what break_strength reads)
    row: dict | None = field(default=None, repr=False, compare=False)   # the plan row that starts the line


@dataclass
class Stanza:
    lines: list[LyricLine] = field(default_factory=list)
    # why it starts: start, acrostic, para (source paragraph), paragraph (edition's, NT),
    # split (--max-lines), chorus (cut around a chorus line), midverse (such a cut inside a verse)
    reason: str = "start"

    @property
    def verses(self) -> list[tuple[int, int]]:
        return sorted({ln.cv for ln in self.lines})


def _row_targets(row: dict, al: Alignment) -> dict[tuple[int, int], set[int]]:
    out: dict[tuple[int, int], set[int]] = {}
    for k in row["words"]:
        hit = al.positions(k)
        if hit:
            out.setdefault(hit[0], set()).update(hit[1])
    return out


def _is_word(c: str) -> bool:
    return unicodedata.category(c)[0] in "LNM"


def _cut_start(text: str, start: int, rule: tuple = ("spacing", CLAUSE_END)) -> int:
    """Move a line start back over the punctuation before its first word that belongs to it.
    ``rule`` ("spacing", clause ends): by the spaces of the text, the same in every language:
    marks touching the word are its own (”Vi, «Nous, (Jesus); if they also touch the word before,
    only those after its last clause end. Then each run of opening marks (Unicode Ps, Pi) standing
    alone between spaces is the line's too: the French « of ": « Nous", not its » of "Nous » dit-il",
    nor a dash. ``rule`` ("list", marks): the marks just before the word that are
    in the list (layout.toml [text] line_start = "list")."""
    kind, marks = rule
    if kind == "list":
        while start > 0 and text[start - 1] in marks:
            start -= 1
        return start
    j = start
    while j > 0 and not text[j - 1].isspace() and not _is_word(text[j - 1]):
        j -= 1
    if j > 0 and _is_word(text[j - 1]):            # between two words with no space: split at a clause end
        ends = [i for i in range(j, start) if text[i] in marks]
        return ends[-1] + 1 if ends else start
    s = j
    while True:
        i = s
        while i > 0 and text[i - 1].isspace():
            i -= 1
        if i == s or i == 0:
            return s
        r = i
        while r > 0 and not text[r - 1].isspace() and not _is_word(text[r - 1]):
            r -= 1
        run = text[r:i]
        if (not run or (r > 0 and not text[r - 1].isspace()) or any(c in marks for c in run)
                or not all(unicodedata.category(c) in ("Ps", "Pi") for c in run)):
            return s
        s = r


def line_start_rule(text_cfg: dict) -> tuple:
    """layout.toml [text] line_start: ("spacing", clause end marks) or ("list", opening marks)."""
    if text_cfg.get("line_start", "spacing") == "list":
        return "list", set(text_cfg.get("line_start_punctuation", "")) or OPENING
    return "spacing", set(text_cfg.get("clause_end_punctuation", "")) or CLAUSE_END


COMMAS = set(",，、")   # default of layout.toml [text] comma_punctuation


def _pull_start(v: Verse, t: int, lo: int, own, rule: tuple, ends: set, commas: set, whole: bool = True) -> int:
    """Where a clause line starts when its first linked word is token ``t``: somewhere in the run
    of unlinked words before it (after token ``lo``, the line before, and after the last linked
    word). The break goes at the strongest mark between two of those words: a mark the next word
    takes (”Amen, «Nous, (and), see _cut_start), else a clause end other than a comma (: ; . ! ?),
    else any other mark (a comma, a dash); between marks of the same strength, the one nearest
    ``t``. With no mark at all the line takes the whole run ("when the | judges" -> "| when the
    judges"); with no mark and not ``whole`` the line keeps its start ``t`` (the run stays with the
    line before). SWESFB John 1:51 'sade till honom: ”Amen, amen säger': only "säger" is linked; the
    quote starts at ”Amen, not at the comma after it."""
    s0 = t
    while s0 - 1 > lo and s0 - 1 not in own:
        s0 -= 1
    best, at = 0, s0
    for i in range(s0, t + 1):
        k = _gap_strength(v, i, rule, ends, commas)
        if k and k >= best:
            best, at = k, i
    return at if best or whole else t


def _gap_strength(v: Verse, i: int, rule: tuple, ends: set, commas: set) -> int:
    """How strongly the edition marks a start at token ``i``: 3 a mark the token takes (”Amen, «Nous),
    2 a clause end other than a comma (: ; . ! ?), 1 another mark (a comma, a dash), 0 none."""
    if i <= 0:
        return 0                                       # the verse start is no mark
    a = v.spans[i][0]
    gap = v.text[v.spans[i - 1][1]:a]
    if _cut_start(v.text, a, rule) < a:
        return 3
    if any(c in ends and c not in commas for c in gap):
        return 2
    return 1 if gap.strip() else 0


def _orphan_starts(v: Verse, vrows: list[dict], own: dict, rule: tuple, ends: set, commas: set) -> dict[int, dict]:
    """A quote none of whose words the alignment links (Οὔ, John 1:21; deu_sch "Er antwortete: Nein!")
    gets the unlinked words between its neighbours' linked words, from the strongest mark among them,
    if that mark is a clause end or a quotation mark and the voice changes there. -> {start token: row}"""
    toks: dict[int, list[int]] = {}
    for p, r in own.items():
        toks.setdefault(id(r), []).append(p)
    out: dict[int, dict] = {}
    for n, r in enumerate(vrows):
        if not r.get("quotation") or id(r) in toks:
            continue
        prev = next((x for x in reversed(vrows[:n]) if id(x) in toks), None)
        nxt = next((x for x in vrows[n + 1:] if id(x) in toks), None)
        if prev is None or prev.get("quotation") == r["quotation"]:
            continue
        a = max(toks[id(prev)])
        b = min(toks[id(nxt)]) if nxt else len(v.tokens)
        if b - a < 2 or any(p in own for p in range(a + 1, b)):
            continue
        best, at = 1, None
        for i in range(a + 1, b):
            k = _gap_strength(v, i, rule, ends, commas)
            if k > best:
                best, at = k, i
        if at is not None and at not in out:
            out[at] = r
    return out


def _joined(v, t: int, joiners: set[str]) -> bool:
    """Token t is a later piece of the word before it: only joining marks stand between them."""
    gap = v.text[v.spans[t - 1][1]:v.spans[t][0]]
    return bool(gap) and all(c in joiners for c in gap)


def _tail_start(v: Verse, s: int, lo: int, strong: set[str], n: int) -> int:
    """Line start ``s`` moved back over the 1 to ``n`` words that follow a sentence mark (. ; : ! ?)
    at the end of the line before (which starts at token ``lo`` and keeps at least one word):
    "E Psalm vom David. Der | HERR isch my Hirt" -> "E Psalm vom David. | Der HERR isch my Hirt",
    'Do hat Gott gesaht: Es | soll Licht werre!' -> 'gesaht: | Es soll Licht werre!'. Such words
    open the next clause; they stay behind where they have no link or are linked elsewhere."""
    gap = lambda i: v.text[v.spans[i - 1][1]:v.spans[i][0]]  # noqa: E731
    if s <= 0 or any(c in strong for c in gap(s)):
        return s
    for i in range(s - 1, max(lo, s - 1 - n), -1):
        if i <= lo:
            break
        if any(c in strong for c in gap(i)):
            return i
    return s


def _title_end(v: Verse, trow: dict, rows: list[dict], al: Alignment, cv: tuple[int, int],
               strong: set[str]) -> tuple[int, dict | None]:
    """(where a psalm's title ends in its verse, the psalm's first clause after it): the title ends
    before the sentence that holds the first linked word of the first clause after it with a link
    in this verse (Psalm 18 "... aus der Hand
    Sauls. | Er sprach:"); 0 if that word is not in this verse or no sentence mark stands before it.
    Where sentence marks part the clause's links into groups, the clause is the group with the most
    links (the later one on a tie); the others are strays, title words linked into the psalm. A
    title's words may have links into the psalm, or none, so its own lines cannot tell where it
    ends."""
    rest = [r for r in rows if r["chapter"] == trow["chapter"] and not r.get("title")]
    body = rest[0] if rest else None
    pos = sorted(next((p for r in rest if (p := _row_targets(r, al).get(cv))), ()))
    if not pos:
        return 0, body
    marked = lambda i: any(c in strong for c in v.text[v.spans[i - 1][1]:v.spans[i][0]])  # noqa: E731
    groups = [[pos[0]]]
    for a, b in zip(pos, pos[1:]):
        if any(marked(i) for i in range(a + 1, b + 1)):
            groups.append([])
        groups[-1].append(b)
    first = max(groups, key=lambda g: (len(g), g[0]))[0]
    cut = max((i for i in range(1, first + 1) if marked(i)), default=0)
    # a sentence with one link of the psalm, then one with none: the link was a stray, both are title
    # ("Mit Saitenspiel. Ein Psalm Davids. | Antworte mir": "Saitenspiel" linked to the psalm's verse 2)
    linked = set().union(*(t.get(cv, set()) for r in rows if not r.get("title") for t in [_row_targets(r, al)]))
    ends = [i for i in range(1, len(v.tokens)) if marked(i)] + [len(v.tokens)]
    while True:
        e1 = next(i for i in ends if i > cut)
        e2 = next((i for i in ends if i > e1), None)
        if (e2 is None or len({p for p in linked if cut <= p < e1}) != 1
                or any(e1 <= p < e2 for p in linked) or not any(p >= e2 for p in linked)):
            break
        cut = e2
    return cut, body


def _speech_colon(v: Verse, s: int, lo: int, own, colons: set) -> int | None:
    """The token after a speech-introducing colon (layout.toml [text] speech_intro_punctuation) in the
    run of unlinked words before token ``s`` (after token ``lo``), the nearest to ``s``; None if
    there is none. A quote's first words after the colon are the speech, also where a quotation mark
    opens later in the run: an inner quotation (Schlachter John 1:23 'Er sprach: Ich bin «eine
    Stimme': the speech is "Ich bin", the guillemets mark Isaiah's words)."""
    i = s
    while i - 1 > lo and i - 1 not in own:
        i -= 1
    found = None
    for j in range(max(i, 1), s):
        if any(c in colons for c in v.text[v.spans[j - 1][1]:v.spans[j][0]]):
            found = j
    return found


def _is_quote_mark(c: str) -> bool:
    return unicodedata.category(c) in ("Pi", "Pf") or c in "\"'«»‹›„‚"


def _quote_open(v: Verse, t: int, lo: int, rule: tuple) -> int | None:
    """The token after ``lo`` nearest to ``t`` (a quote's first linked word) that opens with a
    quotation mark the word takes (”Amen, «Nous, “Do), with no quotation mark between it and
    ``t`` other than inside a word (man’s); None if there is none. A word the narrator's clause
    is linked to inside the quote does not keep the quote's first words with the narrator:
    BSB Matthew 10:5 'instructions: “Do | not go' (λέγων, "saying", which BSB leaves out, is
    linked to "Do")."""
    text = v.text
    for i in range(t, max(lo, 0) - 1, -1):
        a = v.spans[i][0]
        if i < t:
            for j in range(a, v.spans[i + 1][0]):
                if (_is_quote_mark(text[j]) and not (0 < j < len(text) - 1
                                                     and _is_word(text[j - 1]) and _is_word(text[j + 1]))):
                    return None
        b = _cut_start(text, a, rule)
        if b < a and any(_is_quote_mark(c) for c in text[b:a]):
            return i
    return None


def _slice(v: Verse, starts: list[int], rule: tuple = ("spacing", CLAUSE_END)) -> list[tuple[int, str]]:
    assert v.spans is not None
    chars = [_cut_start(v.text, v.spans[t][0], rule) for t in starts]
    chars[0] = 0
    out = []
    for i, t in enumerate(starts):
        end = chars[i + 1] if i + 1 < len(starts) else len(v.text)
        piece = v.text[chars[i]:end].strip()
        if piece:
            out.append((t, piece))
    return out


@lru_cache(maxsize=None)
def strip_endings(edition: str) -> tuple[str, ...]:
    """Endings cut off a speaker label ("Naomi’s" -> "Naomi"), from config/languages.toml."""
    iso = fetch.pins()["editions"][edition]["iso"]
    return tuple(config.language(iso).get("label_strip_endings", []))


@lru_cache(maxsize=None)
def edge_words(edition: str) -> set[str]:
    """Words trimmed off the ends of a speaker label: the aligned span of a name can carry its
    Hebrew word's conjunction or preposition ("But Naomi"). From config/languages.toml."""
    iso = fetch.pins()["editions"][edition]["iso"]
    return {w.lower() for w in config.language(iso).get("label_edge_words", [])}


def label_stops(edition: str) -> list[str]:
    """layout.toml [speakers] label_stops: marks between words at which a speaker's label ends."""
    return config.layout(edition).get("speakers", {}).get("label_stops", [":", ";", "—", "–", "«", "“", "\""])


def phrase(bt: BookText, cv: tuple[int, int], pos: set[int], max_tokens: int = 6) -> str | None:
    """The edition's words at these token positions of a verse (a name, a term), trimmed of the
    language's edge words and endings; None if too long."""
    v = bt.verses.get(cv)
    if not v or not v.spans or not pos:
        return None
    a, b = min(pos), max(pos)
    if b >= len(v.spans) or b - a + 1 > max_tokens:
        return None
    edge = edge_words(bt.edition)
    while a <= b and v.tokens[a].lower() in edge:
        a += 1
    stops = set(label_stops(bt.edition))
    for k in range(a, b):        # a name ends where the text speaks: "All answered: — Yes, we are"
        if stops & set(v.text[v.spans[k][1]:v.spans[k + 1][0]]):
            b = max((p for p in pos if a <= p <= k), default=k)     # back to its last own word
            break
    while b >= a and v.tokens[b].lower() in edge:
        b -= 1
    if a > b:
        return None
    s = v.text[v.spans[a][0]:v.spans[b][1]]
    for ending in strip_endings(bt.edition):
        if s.endswith(ending):
            s = s[: -len(ending)]
            break
    s = s.strip(" ,;:.!?“”‘’\"")
    return s or None


def is_title(ln: LyricLine) -> bool:
    """The line is a psalm's title (plan row ``title``): not sung."""
    return bool(ln.row and ln.row.get("title"))


def merge_short(lines: list[LyricLine], min_tokens: int, count: str = "words") -> list[LyricLine]:
    """Join a line of fewer than ``min_tokens`` words to the next line of the same verse and
    voice, else to the previous one. Only whole lines are joined; no text changes. A refrain
    line joins only refrain lines of the same refrain, and nothing joins across the start of
    an acrostic letter or a psalm title's end."""
    def n_tok(ln: LyricLine) -> int:
        return count_units(ln.text, count)

    def same(a: LyricLine, b: LyricLine) -> bool:     # may a and the following b be one line?
        return (a.cv == b.cv and a.quote == b.quote and a.refrain == b.refrain and b.acrostic is None
                and is_title(a) == is_title(b))

    def join(a: LyricLine, b: LyricLine) -> LyricLine:
        return replace(a, text=f"{a.text} {b.text}", para_end=a.para_end or b.para_end,
                       selah=a.selah or b.selah)

    out = list(lines)
    i = 0
    while i < len(out):
        ln = out[i]
        if n_tok(ln) < min_tokens:
            if i + 1 < len(out) and same(ln, out[i + 1]):
                out[i + 1] = join(ln, out[i + 1])
                del out[i]
                continue
            if i > 0 and same(out[i - 1], ln):
                out[i - 1] = join(out[i - 1], ln)
                del out[i]
                i -= 1
                continue
        i += 1
    return out


def main_naming(ref: dict, prefix: str = "", named_only: bool = False) -> tuple[str, int] | None:
    """The speaker's main naming place in the plan, the same for every edition: among the entries in
    this book (word keys starting with ``prefix``), the ``named`` one with the most clause rows (the
    earlier on a tie), else the main ``described`` one; else the main ``named`` one in another book
    (the Greek names a speaker where they are first named, also in another book); None if none.
    ``named_only``: never a ``described`` one (layout.toml [speakers] separate_chapters)."""
    for part, here in (("named", True), ("described", True), ("named", False)):
        if named_only and part == "described":
            continue
        entries = [(i, n) for i, (keys, n) in enumerate(ref.get(part) or []) if keys
                   and keys[0].startswith(prefix) == here]
        if entries:
            return part, max(entries, key=lambda e: (e[1], -e[0]))[0]
    return None


def speaker_hits(refs: dict[str, dict], al: Alignment, bt: BookText, book: str = "", to_ed=None,
                 lexemes: dict[int, list[str]] | None = None) -> dict[str, tuple]:
    """speaker_id -> (voice, hits, pointer): where the edition's text names each speaker, once per
    book. hits: (part, label, n, edition chapter, main) in plan order; part "named" (the speaker's
    name, ``speaker_name_ref``) or "described" (the words introducing them); main: at the speaker's
    main naming place (main_naming). pointer: that place, {book, verse (the edition's "c:v"), spine
    [c, v], keys (source word keys), strong (their Strong's numbers, for this book's keys)}, or
    None. ``refs``: the plan's speakers (cast.speaker_refs); the voice is the cast table's, else the
    plan's ``voice``; ``to_ed(book, (c, v))``: spine -> edition (c, v) or None; ``lexemes``:
    align.lexeme_keys of the book (for strong)."""
    from . import config
    from .edition import BOOKS
    prefix = f"{BOOKS.index(book) + 1:02d}" if book in BOOKS else ""
    named_only = book in config.layout(bt.edition).get("speakers", {}).get("separate_chapters", [])
    to_ed = to_ed or (lambda b, cv: cv)
    strong_of = {k: f"{'G' if len(k) == 11 else 'H'}{n}" for n, keys in (lexemes or {}).items() for k in keys}
    out = {}
    for sid, ref in refs.items():
        main = main_naming(ref, prefix, named_only)
        hits = []
        for part in ("named", "described"):
            for i, (keys, n) in enumerate(ref.get(part, [])):
                per_verse: dict[tuple[int, int], set[int]] = {}
                for k in keys:
                    hit = al.positions(k)
                    if hit:
                        per_verse.setdefault(hit[0], set()).update(hit[1])
                for cv, pos in per_verse.items():
                    label = phrase(bt, cv, pos)
                    if label:
                        hits.append((part, label, n, cv[0], main == (part, i)))
        pointer = None
        if main:
            keys = ref[main[0]][main[1]][0]
            where = BOOKS[int(keys[0][:2]) - 1] if keys[0][:2].isdigit() and 0 < int(keys[0][:2]) <= len(BOOKS) else book
            spine = (int(keys[0][2:5]), int(keys[0][5:8]))
            ed = to_ed(where, spine)
            pointer = {"book": where, "verse": f"{ed[0]}:{ed[1]}" if ed else None, "spine": list(spine),
                       "keys": list(keys), "strong": list(dict.fromkeys(strong_of[k] for k in keys if k in strong_of))}
        out[sid] = (cast.voice_of(sid, None, ref.get("voice")), hits, pointer)
    return out


def speaker_labels(hits: dict, chapter: int | None = None) -> dict[str, Speaker]:
    """speaker_id -> Speaker for one edition chapter. The label is the commonest of the edition's
    words naming the speaker in this chapter (named, else described): the wording of the most
    naming places, then of the most clause rows; where the chapter has none,
    the words at the speaker's main naming place, and ``pointer`` says where that is, so a client
    with only this chapter can fetch that chapter; else None (the cast table's name is used).
    Nothing depends on which other chapters the client has, except that the pointer's chapter must
    be among them for its words. ``chapter`` None: the commonest in the book (the cast table).
    ``hits``: speaker_hits()."""
    out = {}
    for sid, (voice, hs, pointer) in hits.items():
        def pick(keep) -> str | None:
            for part in ("named", "described"):
                c: dict[str, list[int]] = {}      # label -> [places, clause rows]
                for h in hs:
                    if h[0] == part and keep(h):
                        e = c.setdefault(h[1], [0, 0])
                        e[0] += 1
                        e[1] += h[2]
                if c:
                    return max(c, key=lambda k: c[k])
            return None
        own = pick(lambda h: chapter is None or h[3] == chapter)
        label = own if own is not None or chapter is None else pick(lambda h: h[4])
        out[sid] = Speaker(sid, label, voice, pointer if own is None and chapter is not None else None)
    return out


def build_lines(bt: BookText, chapter: int, rows: list[dict], al: Alignment,
                speakers: dict[str, Speaker], vmap_cv, min_tokens: int = 3,
                marks: Marks | None = None, poetry: str = "clauses+halves",
                text_cfg: dict | None = None, pull: bool | str = False, tail_words: int = 0) -> list[LyricLine]:
    """Lyric lines of an edition chapter; ``para_end`` is set on a line in which a
    ``para_end`` clause line ends.

    ``marks`` (textforms) add line starts: each refrain occurrence is its own line, an acrostic
    letter starts a line, and a poetic verse breaks where its half B starts. ``poetry`` says
    whether such a verse also breaks at its clauses ("clauses+halves"), only at the halves
    ("halves"), or only at the clauses ("clauses").

    ``pull``: a clause's line start moves back over the unaligned words just before it ("when the |
    judges ruled" -> "| when the judges ruled"), up to an aligned word or the line before; where
    the run holds punctuation, the line starts at its strongest mark (_pull_start). "always" (or
    True), "marks" (only where the run holds punctuation: the edition's own mark decides; a run
    without one stays with the line before), "never" (or False). A quote's start moves to its
    opening mark or the colon before it with any pull.

    ``tail_words``: a line does not end with up to this many words after a sentence mark; they
    start the next line (_tail_start). 0: off."""
    marks = marks or Marks()
    text_cfg = text_cfg or {}
    opening = line_start_rule(text_cfg)
    ends = set(text_cfg.get("clause_end_punctuation", "")) or CLAUSE_END
    commas = set(text_cfg.get("comma_punctuation", "")) or COMMAS
    colons = set(text_cfg.get("speech_intro_punctuation", ""))
    joiners = set(text_cfg.get("word_joiners", ""))
    verses = bt.chapter_verses(chapter)
    # break candidates per edition verse: token -> the first clause row (source order) breaking there
    breaks: dict[tuple[int, int], dict[int, dict]] = {}
    owner: dict[tuple[int, int], dict[int, dict]] = {}
    para_ends: list[tuple[tuple[int, int], int]] = []
    verse_rows: dict[tuple[int, int], list[dict]] = {}
    for r in rows:
        targets = _row_targets(r, al) if al.kind != "none" else {}
        if not targets:
            cv = vmap_cv((r["chapter"], r["verse"]))
            if cv:
                verse_rows.setdefault(cv, []).append(r)
        for cv, pos in targets.items():
            breaks.setdefault(cv, {}).setdefault(min(pos), r)
            for p in pos:
                owner.setdefault(cv, {}).setdefault(p, r)
            verse_rows.setdefault(cv, []).append(r)
        if r.get("para_end") or r.get("para_end_mam"):
            if targets:
                cv = max(targets)
                para_ends.append((cv, max(targets[cv])))
            else:
                cv = vmap_cv((r["chapter"], r["verse"]))
                if cv:
                    para_ends.append((cv, 10 ** 9))

    # a quote inside a speech (Hebrew ids "q00016.t1" inside "q00016") is sung by the outer
    # speaker unless cast-rules.toml says nested_quotes = "inner"
    outer = config.cast_rules().get("nested_quotes", "outer") == "outer"
    top_speaker = {r["quotation"]: cast.speaker_id(r) for r in rows
                   if r.get("quotation") and "." not in r["quotation"]}

    def voice(r: dict | None) -> tuple[str | None, Speaker | None]:
        if not r or not r.get("quotation"):
            return None, None
        q, sid = r["quotation"], cast.speaker_id(r)
        if outer and "." in q and q.split(".")[0] in top_speaker:
            q = q.split(".")[0]
            sid = top_speaker[q]
        return q, (speakers.get(sid) if sid else None) or Speaker(sid, None, cast.voice_of(sid, None))

    # a psalm title (plan row "title"): its own verse, or one the edition leaves unnumbered and
    # prints at the start of verse 1 ("Ein Psalm Davids. Der HERR ist mein Hirte")
    title_rows = [r for r in rows if r.get("title")]
    unnumbered = {r["chapter"] for r in title_rows if vmap_cv((r["chapter"], r["verse"])) is None}
    strong = ends - commas

    lines: list[LyricLine] = []
    for v in verses:
        cv = (v.chapter, v.verse)
        cand = breaks.get(cv, {})
        trow = None
        if cv not in bt.titles:
            trow = next((r for r in verse_rows.get(cv, []) if r.get("title")), None)
            if trow is None and v.verse == 1 and v.chapter in unnumbered:
                trow = next(r for r in title_rows if r["chapter"] == v.chapter)
        if al.kind == "none" or v.spans is None or not cand:
            # one line per verse; its voice is the voice of most of the verse's clause lines
            vr = verse_rows.get(cv, [])
            by_words = Counter()
            for r in vr:
                by_words[r.get("quotation")] += len(r["words"])
            q = by_words.most_common(1)[0][0] if by_words else None
            r0 = next((r for r in vr if r.get("quotation") == q), None)
            qq, sp = voice(r0)
            lines.append(LyricLine(cv, v.text, 0, qq, sp, r0["seg"] if r0 else None, row=r0))
        else:
            orphans = _orphan_starts(v, verse_rows.get(cv, []), owner.get(cv, {}), opening, ends, commas)
            cand = {**cand, **{t: r for t, r in orphans.items() if t not in cand}}
            base = set(cand)
            hb = marks.half_b.get(cv)
            if hb is not None and poetry != "clauses":
                base = ({hb} if poetry == "halves" else base | {hb})
            base |= marks.breaks.get(cv, set())
            starts = sorted({0, *(t for t in base if t < len(v.tokens))})
            moved: dict[int, int] = {}
            mode = pull if isinstance(pull, str) else ("always" if pull else "never")
            if mode != "never":
                own = owner.get(cv, {})
                fixed = marks.breaks.get(cv, set()) | ({hb} if hb is not None else set()) | set(orphans)
                new: list[int] = []
                for t in starts:
                    if t == 0 and t not in cand and t not in fixed:
                        continue           # the verse start: a clause may pull its line back to it
                    s = t
                    lo = new[-1] if new else -1
                    if t in cand and t not in fixed:
                        s = _pull_start(v, t, lo, own, opening, ends, commas, whole=mode == "always")
                    if t in cand:          # also a refrain's start: "“Truly, truly, I tell you"
                        before = (cand.get(moved.get(lo, lo)) or own.get(lo)) if lo >= 0 else None
                        if cand[t].get("quotation") and not (before or {}).get("quotation"):
                            c = _speech_colon(v, s, lo, own, colons) if t not in fixed else None
                            if c is not None:
                                s = c
                            i = _quote_open(v, t, lo, opening)
                            q_i = (own.get(i) or {}).get("quotation") if i is not None else None
                            if q_i and q_i != cand[t]["quotation"]:
                                i = None           # the mark opens another quote's words: “is coming (JHN 4:25)
                            if i is not None and i < s and not (i <= lo and lo in fixed):
                                s = i
                                if new and i <= lo:
                                    new.pop()      # the narrator's line was only the quote's first words
                    new.append(s)
                    moved[s] = t
                if not new or new[0] != 0:
                    new.insert(0, 0)
                    moved[0] = 0
                starts = new
            if joiners:                        # a line starts where its word starts: not "daughters- | in-law"
                whole: list[int] = []
                for t in starts:
                    s = t
                    while s > 0 and _joined(v, s, joiners):
                        s -= 1
                    if whole and s <= whole[-1]:
                        continue               # the word began on the line before: no line of its own
                    whole.append(s)
                    if s != t:
                        moved[s] = moved.get(t, t)
                starts = whole
            if tail_words:                     # not "David. Der | HERR isch my Hirt"
                keep = marks.breaks.get(cv, set())
                tails: list[int] = []
                for t in starts:
                    s = t if t in keep else _tail_start(v, t, tails[-1] if tails else -1, strong, tail_words)
                    tails.append(s)
                    if s != t:
                        moved[s] = moved.get(t, t)
                starts = tails
            cut, body = _title_end(v, trow, rows, al, cv, strong) if trow else (0, None)
            if cut:                            # the title: one line before the psalm's first clause
                starts = [0, cut, *(x for x in starts if x > cut)]
                moved[cut] = moved.get(cut, cut)
            prev_row = None
            first = len(lines)
            for t, piece in _slice(v, starts, opening):
                r = cand.get(moved.get(t, t)) or owner.get(cv, {}).get(t) or prev_row
                nxt = next((x for x in starts if x > t), len(v.tokens))
                if t < cut:
                    r = trow
                elif (r is None and t == 0 and trow
                        and (nxt == len(v.tokens) or any(c in strong for c in v.text[v.spans[nxt - 1][1]:v.spans[nxt][0]]))):
                    r = trow                       # the title's words have no link: the verse's first sentence
                if r and r.get("title") and t >= cut:   # a title's line, unless the psalm's words are in it
                    r = next((o for p in range(t, nxt) if (o := owner.get(cv, {}).get(p)) and not o.get("title")),
                             body if cut else r)        # after the title's end: the psalm's
                prev_row = r
                qq, sp = voice(r)
                lines.append(LyricLine(cv, piece, t, qq, sp, r["seg"] if r else None,
                                       clause=structure.clause_key(r) if r else None, row=r))
            lines[first:] = _strays(lines[first:], min_tokens, text_cfg.get("count", "words"))
            _mark(lines[first:], cv, len(v.tokens), marks, moved)
        _opening(lines, cv, verse_rows.get(cv, []))
        for pcv, ptok in para_ends:
            if pcv == cv:
                idx = max((i for i, ln in enumerate(lines) if ln.cv == cv and ln.first_token <= ptok),
                          default=len(lines) - 1)
                lines[idx].para_end = True
    return merge_short(lines, min_tokens, text_cfg.get("count", "words"))


def _strays(vlines: list[LyricLine], min_tokens: int, count: str = "words") -> list[LyricLine]:
    """A piece of a quote that a stray link gave to another clause goes back to the quote: a line
    of fewer than ``min_tokens`` words between two lines of the same quote, in another voice, whose
    clause is out of the source order of the two, and which runs on from both with no punctuation
    between, word to word (SWESFB John 1:15 "”Det var | om | honom jag sade": λέγων, "saying", which
    the Swedish leaves out, is linked to the "om" inside the quote). A narrator's words inside a
    speech are set off by punctuation ("“Look,” said Naomi, “your sister-in-law …") and stay."""
    out = list(vlines)
    for k in range(1, len(out) - 1):
        a, b, c = out[k - 1], out[k], out[k + 1]
        if (a.quote is not None and a.quote == c.quote and b.quote != a.quote and a.row and b.row and c.row
                and count_units(b.text, count) < min_tokens
                and not a.row["seg"] <= b.row["seg"] <= c.row["seg"]
                and all(_is_word(ch) for ch in (a.text[-1], b.text[0], b.text[-1], c.text[0]))):
            out[k] = replace(b, quote=a.quote, speaker=a.speaker, row_seg=a.row_seg, clause=None, row=a.row)
    return out


def _opening(lines: list[LyricLine], cv: tuple[int, int], vrows: list[dict]) -> None:
    """Give the verse's first line the keys of the clauses that open the verse in the source."""
    first = next((ln for ln in lines if ln.cv == cv), None)
    if first is None or not vrows:
        return
    rows = sorted(vrows, key=lambda r: (r["chapter"], r["verse"], r["seg"], r.get("line") or 1))
    keys = [structure.clause_key(rows[0])]
    top = next((r for r in rows if not r.get("depth")), None)
    if top is not None:
        keys.append(structure.clause_key(top))
    first.opening = [k for k in dict.fromkeys(keys) if k]


def _mark(vlines: list[LyricLine], cv: tuple[int, int], n_tokens: int, marks: Marks,
          moved: dict[int, int] | None = None) -> None:
    """Flag the lines of one verse: refrain, acrostic letter start, selah. ``moved``: a line start
    the pull moved back -> the token it was (a refrain that opens with a quote's first words)."""
    for k, ln in enumerate(vlines):
        end = (vlines[k + 1].first_token if k + 1 < len(vlines) else n_tokens) - 1
        first = (moved or {}).get(ln.first_token, ln.first_token)
        best = -1
        for lo, hi, rid, n in marks.refrains.get(cv, []):
            if lo <= first and end <= hi and n > best:
                ln.refrain, best = rid, n
        for (mcv, tok), letter in marks.acrostic_runs.items():
            if mcv == cv and first == tok:
                ln.acrostic = letter
        if any(ln.first_token <= t <= end for t in marks.selah.get(cv, ())):
            ln.selah = True


# How strongly the source marks a new start at a verse, read from the clause that opens it
# (bcv-commons clause-connectives `link`, clause-columns `line` and `part_switch`).
SOURCE_BREAK = {
    "link": {"episode": 3, "and_now": 1, "development": 1, "time": 1},
    "line": {"setting": 1},
    "part_switch": {"switch": 1},
}
VOICE_CHANGE = 1          # the narrator takes over from a speaker, or the other way round
STANZA_COST = 2           # what one more stanza costs when a long run is split (vs. the strengths above)


def break_strength(ln: LyricLine, prev: LyricLine, signals: dict[str, dict], bt: BookText,
                   edition_weights: dict | None = None) -> int:
    """Source signals for a stanza start before ``ln``; the edition's own headings and
    paragraphs count only by the weights set in config (layout.toml [stanzas])."""
    score = 0
    for field_, table in SOURCE_BREAK.items():
        vals = [signals.get(k, {}).get(field_) for k in (ln.opening or [ln.clause]) if k]
        if field_ == "part_switch":       # a new participant counts in narration, not inside speech
            vals = [v for k, v in zip(ln.opening or [ln.clause], vals)
                    if signals.get(k or "", {}).get("line") != "speech"]
        score += max((table.get(v, 0) for v in vals), default=0)
    if (ln.quote is None) != (prev.quote is None):
        score += VOICE_CHANGE
    w = edition_weights or {}
    if ln.cv in bt.heading_before:
        score += w.get("edition_heading_weight", 0)
    if ln.cv in bt.paragraph_starts:
        score += w.get("edition_paragraph_weight", 0)
    return score


def stanzas(lines: list[LyricLine], bt: BookText, max_lines: int, signals: dict[str, dict] | None = None,
            cfg: dict | None = None, is_nt: bool = False, part_starts=()) -> list[Stanza]:
    """Stanzas: a new one after a source paragraph end and at a new acrostic letter (and at the
    edition's paragraphs if layout.toml asks for it), and at the verses ``part_starts`` where a
    long chapter is cut into parts (parts.py). A run longer than ``max_lines`` is split at
    verse starts: into as few stanzas as fit, at the strongest source breaks, as even as possible."""
    cfg = cfg or {}
    signals = signals or {}
    reason: dict[int, str] = {}
    for i, ln in enumerate(lines):
        if ln.para_end:
            reason.setdefault(i + 1, "para")
    starts_verse = [i for i, ln in enumerate(lines) if i == 0 or ln.cv != lines[i - 1].cv]
    ed_par = cfg.get("edition_paragraphs", "never")
    if ed_par == "always" or (ed_par == "nt" and is_nt):
        for i in starts_verse:
            if lines[i].cv in bt.paragraph_starts:
                reason.setdefault(i, "paragraph")
    for i in starts_verse:
        if lines[i].cv in part_starts:
            reason.setdefault(i, "part")
    for i, ln in enumerate(lines):
        if ln.acrostic:
            reason[i] = "acrostic"
    cuts = sorted(c for c in reason if 0 < c < len(lines))
    bounds = [0, *cuts, len(lines)]
    chunks = [(a, b) for a, b in zip(bounds, bounds[1:]) if b > a]
    strength = {i: break_strength(lines[i], lines[i - 1], signals, bt, cfg) for i in starts_verse if i}
    min_lines = cfg.get("min_lines", 2)
    stanza_cost = STANZA_COST

    def split(a: int, b: int) -> list[tuple[int, int]]:
        if b - a <= max_lines:
            return [(a, b)]
        cand = [i for i in starts_verse if a + min_lines <= i <= b - min_lines]
        pts = [a, *cand, b]
        # best[j] for pts[j]: (cost, largest piece), back pointer. Each stanza costs
        # `stanza_cost`; each split earns its source strength (so a strong break may buy an extra stanza)
        best: list[tuple | None] = [None] * len(pts)
        back = [0] * len(pts)
        best[0] = (0, 0)
        for j in range(1, len(pts)):
            for i in range(j):
                size = pts[j] - pts[i]
                if size > max_lines or best[i] is None:
                    continue
                cost, mx = best[i]
                c = (cost + stanza_cost - (strength.get(pts[i], 0) if i else 0), max(mx, size))
                if best[j] is None or c < best[j]:
                    best[j], back[j] = c, i
        if best[-1] is None:            # no verse start to cut at: leave it whole
            return [(a, b)]
        out, j = [], len(pts) - 1
        while j:
            out.append((pts[back[j]], pts[j]))
            j = back[j]
        return out[::-1]

    out = []
    for a, b in chunks:
        for x, y in split(a, b):
            out.append(Stanza(lines[x:y], reason.get(x, "split") if x else "start"))
    return out
