"""The join: which target tokens each Hebrew/Greek word (a MACULA key) aligned to.

Preferred: the hand-made full alignment (bcv-commons/full-alignments-manual, layer
``eng_BSB+manual+bsb-tables``), which links every source token, function words included,
and names the words the editor supplied (``+``). Fallback: the statistical alignment of
bcv-commons/part-alignments, which links word PARTS (stem, ending, prefix ...); its links are
folded onto whole words here, each word taking the target words of all its parts (the
README's ``fold`` rule, which gives compact-alignments' word view; kind "compact"). If the
edition's text has no file under its fingerprint, there is no alignment and the caller
breaks at verse ends only.

Arrays are keyed by SPINE verse (WLC / Nestle 1904 numbering); target positions are in the
EDITION verse the verse map gives (spine PSA 3:2 = English PSA 3:1).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

from . import fetch

PARTS = "part-alignments"


@dataclass
class Alignment:
    kind: str                                   # "full", "compact" or "none"
    layer: str | None
    file: str | None
    # edition chapters whose text differs from the aligned text: no alignment there
    chapters_off: set[int] = field(default_factory=set)
    # MACULA key -> (edition (chapter, verse), set of target token positions)
    links: dict[str, tuple[tuple[int, int], set[int]]] = field(default_factory=dict)
    # part-alignments only: the same, from the parts that carry each word's meaning (fold_rule "stem")
    stem_links: dict[str, tuple[tuple[int, int], set[int]]] = field(default_factory=dict)
    fold_links: dict[str, tuple[tuple[int, int], set[int]]] | None = None
    fold_rule: str = "fold"

    def use_fold_rule(self, rule: str) -> None:
        """layout.toml [alignment] fold_rule: "stem" keeps the carrying parts' links only."""
        if rule not in ("stem", "fold"):
            raise ValueError(f"layout.toml [alignment] fold_rule: {rule!r} (stem or fold)")
        if rule == self.fold_rule:
            return
        if rule == "stem" and self.kind == "compact":
            self.fold_links, self.links = self.links, self.stem_links
        elif rule == "fold" and self.fold_links is not None:
            self.links = self.fold_links
        self.fold_rule = rule

    def positions(self, key: str) -> tuple[tuple[int, int], set[int]] | None:
        hit = self.links.get(key)
        return hit if hit and hit[1] else None


def parse_span(s: str) -> list[int]:
    """``5``, ``5-7``, ``5,9``, ``L3,1,2``; ``~`` and ``!`` are no positions."""
    if s.startswith("L"):
        s = s[1:]
    out: list[int] = []
    for part in s.split(","):
        if not part or part in ("~", "!"):
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            if a.isdigit() and b.isdigit():
                out.extend(range(int(a), int(b) + 1))
        elif part.isdigit():
            out.append(int(part))
    return out


def _ref_to_cv(ref: str) -> tuple[int, int] | None:
    _, cv = ref.split(" ", 1)
    c, v = cv.split(":")
    return (int(c), int(v)) if v.isdigit() else None   # "C:title" has no target words


def verse_map(edition: str) -> dict[str, str]:
    """Spine ref -> edition ref, for every verse whose numbering differs."""
    name = fetch.pins()["editions"][edition]["verse_map"]
    return fetch.hf_json(PARTS, f"_index/{name}")["map"]


def spine_chapters(vmap: dict[str, str], book: str, chapter: int) -> list[int]:
    """The spine chapters whose plans edition chapter ``chapter`` needs: the chapter itself and the
    ones next to it, and every spine chapter the verse map moves a verse from into it. Most maps move
    a verse at most one chapter; the Vulgate and Russian Synodal maps move some two (spine PSA 115:1
    is their PSA 113:9; ROM 16:25-27 is ROM 14:24-26)."""
    out = {chapter - 1, chapter, chapter + 1}
    for k, v in vmap.items():
        b, _, cv = k.partition(" ")
        b2, _, cv2 = v.partition(" ")
        if b == book and b2 == book and cv2.split(":")[0] == str(chapter):
            out.add(int(cv.split(":")[0]))
    return sorted(c for c in out if c > 0)


def spine_to_edition(vmap: dict[str, str], book: str, cv: tuple[int, int]) -> tuple[int, int] | None:
    ref = f"{book} {cv[0]}:{cv[1]}"
    return _ref_to_cv(vmap.get(ref, ref))


def published_fingerprints(edition: str, book: str) -> tuple[str, dict[int, str]] | None:
    """The aligned text's book hash and 5-hex chapter fingerprints, from the edition's
    ``_fingerprints.txt`` in part-alignments (the latest aligned version)."""
    ed = fetch.pins()["editions"][edition]
    iso = ed["iso"]
    if not ed.get("compact_edition"):
        return None
    try:
        txt = fetch.hf(PARTS, f"{iso[0]}/{iso}/{ed['compact_edition']}/_fingerprints.txt")
    except fetch.NotFound:
        return None
    for line in txt.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if parts and parts[0] == book:
            chapters, n = {}, 1
            for tok in parts[3:]:
                if ":" in tok:
                    n_s, tok = tok.split(":", 1)
                    n = int(n_s)
                chapters[n] = tok
                n += 1
            return parts[1], chapters
    return None


def load(edition: str, book: str, file_hash: str, chapter_fps: dict[int, str] | None = None,
         partial: bool = False) -> Alignment:
    """The alignment of exactly this text. If the book's fingerprint has no file, the latest
    aligned version is used for the chapters whose chapter fingerprint matches ours, and the
    others are marked ``chapters_off`` (compact-alignments README, "Client rule"). ``partial``
    (BookText.partial: only some chapters): the book's fingerprint is not looked up first."""
    from . import config
    al = _load_text(edition, book, file_hash, chapter_fps, partial)
    al.use_fold_rule(config.layout(edition).get("alignment", {}).get("fold_rule", "stem"))
    return al


def _load_text(edition: str, book: str, file_hash: str, chapter_fps: dict[int, str] | None,
               partial: bool) -> Alignment:
    al = None if partial and chapter_fps else _load(edition, book, file_hash)
    if al is not None and (al.kind != "none" or not chapter_fps):
        return al
    pub = published_fingerprints(edition, book)
    if not pub or pub[0] == file_hash:
        return al if al is not None else _load(edition, book, file_hash)
    al = _load(edition, book, pub[0])
    al.chapters_off = {c for c, fp in chapter_fps.items() if pub[1].get(c) != fp[:5]}
    if al.chapters_off:
        for links in (al.links, al.stem_links):
            for k in [k for k, (cv, _) in links.items() if cv[0] in al.chapters_off]:
                del links[k]
    return al


@lru_cache(maxsize=4)
def part_index(book: str) -> dict[str, dict]:
    """Per spine verse: ``tokens`` [[key, lexeme, content, carrier], ...] (the source words) and
    ``unit_token`` [token, ...] (the word each part belongs to; a link's srcOrd indexes it)."""
    try:
        return fetch.hf_json(PARTS, f"_index/{book}.json")
    except fetch.NotFound:
        pass
    # until the pin reaches anaf's two-file index (2026-12-10): the one-file index of before
    old = fetch.hf_json(PARTS, f"_index/{book}_parts.json")
    return {ref: {"tokens": v["tokens"], "unit_token": [u[3] for u in v["units"]]} for ref, v in old.items()}


@lru_cache(maxsize=4)
def source_words(book: str) -> tuple[dict[str, list[str]], dict[str, list[str]], dict[str, list[str]]]:
    """compact-alignments' ``_index`` from the part index: per verse the content words' keys (a
    compact srcOrd indexes it), the function words' keys (fnOrd) and the content words' lexemes.
    The full layers and imported alignments count source words this way."""
    keys, fn_keys, lexemes = {}, {}, {}
    for ref, v in part_index(book).items():
        t = v["tokens"]
        keys[ref] = [x[0] for x in t if x[2]]
        fn_keys[ref] = [x[0] for x in t if not x[2]]
        lexemes[ref] = [x[1] for x in t if x[2]]
    return keys, fn_keys, lexemes


def lexeme_keys(book: str) -> dict[int, list[str]]:
    """Strong's number -> the book's source word keys with it, in order (the content words of the
    part index, the same for every edition: a key joined with ``+`` is split into its words)."""
    keys, _, lexemes = source_words(book)
    out: dict[int, list[str]] = {}
    for ref, lx in lexemes.items():
        for k, s in zip(keys.get(ref, []), lx):
            if s.isdigit():
                out.setdefault(int(s), []).extend(k.split("+"))
    return out


def _load(edition: str, book: str, file_hash: str) -> Alignment:
    ed = fetch.pins()["editions"][edition]
    iso = ed["iso"]
    ix = part_index(book)
    refs = list(ix)
    keys, fn_keys, _ = source_words(book)
    vmap = verse_map(edition)

    main = fn = None
    kind = "none"
    layer = path = None
    if ed.get("full_layer"):
        layer = ed["full_layer"]
        path = f"{iso[0]}/{iso}/{layer}/{book}_{file_hash}.json"
        try:
            main = fetch.hf_json("full-alignments-manual", path)
            fn = fetch.hf_json("full-alignments-manual", path.replace(".json", ".meta.json"))["fn"]
            kind = "full"
        except fetch.NotFound:
            main = None
    # an edition keyed to another source index (a New Testament aligned to the Hebrew NT,
    # manifest `index` "_index-heb_scg") has other source words than the plans: not used
    if main is None and ed.get("compact_edition") and ed.get("index", "_index") == "_index":
        layer = ed["compact_edition"]
        path = f"{iso[0]}/{iso}/{layer}/{book}_{file_hash}.json"
        try:
            main = fetch.hf_json(PARTS, path)
            kind = "compact"
        except fetch.NotFound:
            main = None
    if main is None:
        return Alignment("none", None, None)

    al = Alignment(kind, layer, path)
    if kind == "compact":
        for i, ref in enumerate(refs):
            target = _ref_to_cv(vmap.get(ref, ref))
            if target is None or i >= len(main):
                continue
            tokens, unit_token = ix[ref]["tokens"], ix[ref]["unit_token"]
            for entry in main[i].split():
                o, _, span = entry.partition(":")
                if not o.isdigit() or int(o) >= len(unit_token):
                    continue
                key, _, content, carrier = tokens[unit_token[int(o)]]
                if not content:
                    continue                       # function words: compact's word view has none
                pos = parse_span(span)
                for k in key.split("+"):
                    if k:
                        al.links.setdefault(k, (target, set()))[1].update(pos)
                        if int(o) == carrier:
                            al.stem_links.setdefault(k, (target, set()))[1].update(pos)
        return al

    def add(key_list: list[str], ordinal: int, target: tuple[int, int], pos: list[int]) -> None:
        if ordinal >= len(key_list):
            return
        for k in key_list[ordinal].split("+"):
            if k:
                al.links.setdefault(k, (target, set()))[1].update(pos)

    for i, ref in enumerate(refs):
        target = _ref_to_cv(vmap.get(ref, ref))
        if target is None:
            continue
        ck = keys.get(ref, [])
        fk = fn_keys.get(ref, [])
        strings = [(main[i], ck, "c")] + ([(fn[i], fk, "f")] if fn else [])
        for s, klist, side in strings:
            for entry in s.split():
                head = entry[0]
                if head in "!ue":
                    continue                       # no target word of its own
                if head == "+":                    # supplied words, owned by a token: ">5" content, ">f3" function
                    for item in entry[1:].split(","):
                        if ">" not in item:
                            continue               # supplied for the grammar, no owner
                        pos, owner = item.split(">", 1)
                        if owner.startswith("f"):
                            add(fk, int(owner[1:]), target, [int(pos)])
                        else:
                            add(ck, int(owner), target, [int(pos)])
                    continue
                if ":" not in entry:
                    continue
                o, span = entry.split(":", 1)
                if o.isdigit():
                    add(klist, int(o), target, parse_span(span))
    return al
