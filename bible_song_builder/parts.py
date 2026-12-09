"""Parts: where a chapter too long for one song is cut into several (layout.toml [length]).

The candidates are tiered (``cut_tiers``): the plan's break candidates of the first tier (the
headings of a hand-laid-out edition) are used wherever they suffice; a candidate of a later tier
(a stanza gap or paragraph of that edition, then a paragraph end of the Hebrew text) only where
no cut of an earlier tier can keep the parts under ``cut_max`` (the most a song may hold); any
verse start last (``cut_any_verse``). Among cuts with the same tiers: the fewest parts, then the
least length over ``cut_limit`` (the usual song length), then the most even. A chapter under
``cut_max`` is one song.

Lengths are the edition's lyric lines per verse, scaled to the rendered lyrics (tags, blank lines):
a part's length is its share of the chapter's lyrics. The JS library (js/src/parts.js) gives the
same parts.
"""
from __future__ import annotations

SOURCE_PARAGRAPH = "source_paragraph"


def verse_tiers(lines, breaks, to_ed, chapter: int, tiers: list[list[str]]) -> dict[tuple[int, int], tuple[int, str]]:
    """{edition verse: (tier, kind)} for every verse start that may begin a part: the plan's break
    candidates mapped to the edition, and a verse after a source paragraph end."""
    tier_of: dict[str, int] = {}
    for t, kinds in enumerate(tiers):
        for k in kinds:
            tier_of.setdefault(k, t)
    out: dict[tuple[int, int], tuple[int, str]] = {}

    def add(cv, kind):
        if kind in tier_of and (cv not in out or tier_of[kind] < out[cv][0]):
            out[cv] = (tier_of[kind], kind)

    for b in breaks:
        cv = to_ed(tuple(b["at"]))
        if cv and cv[0] == chapter:
            for k in b["kinds"]:
                add(cv, k)
    for prev, ln in zip(lines, lines[1:]):
        if prev.para_end and ln.cv != prev.cv:
            add(ln.cv, SOURCE_PARAGRAPH)
    return out


def choose(verses: list[tuple[int, int]], size: dict, total: int, tiers: dict, n_tiers: int,
           target: int, ceiling: int, any_verse: bool) -> list[int] | None:
    """Indexes into ``verses`` where a part starts (0 first), or None if the chapter fits under
    ``ceiling`` (the most a song may hold). Every part stays under ``ceiling``; the cuts are the
    fewest of the worst tier first, then the fewest parts; among those, the least length over
    ``target`` (the usual song length), then the smallest largest part. So no cut is made only to
    get a part under ``target``.
    ``size``: lyric-line characters per verse, ``total``: the rendered lyrics' length; a part of
    line size s is s * total / sum(size) long (compared in integers)."""
    s_all = sum(size.get(v, 0) for v in verses)
    if total <= ceiling or not verses or not s_all:
        return None
    n = len(verses)
    pre = [0]
    for v in verses:
        pre.append(pre[-1] + size.get(v, 0))
    last = n_tiers                     # the tier of a plain verse start
    tier_at = [tiers.get(v, (last, ""))[0] for v in verses]
    # best[j]: the best cuts of verses[:j] ending a part at j: (cuts of each tier, worst first,
    # parts, length over target (scaled), largest part)
    best: list[tuple | None] = [None] * (n + 1)
    back = [0] * (n + 1)
    best[0] = (0,) * (last + 1) + (0, 0, 0)
    for j in range(1, n + 1):
        for i in range(j - 1, -1, -1):
            part = pre[j] - pre[i]
            if part * total > ceiling * s_all and j - i > 1:
                break                  # longer parts only grow
            if best[i] is None:
                continue
            t = tier_at[i] if i else None
            if t == last and not any_verse:
                continue
            counts = list(best[i][:last + 1])
            if t is not None:
                counts[last - t] += 1
            over = max(0, part * total - target * s_all)
            cand = (*counts, best[i][-3] + 1, best[i][-2] + over, max(best[i][-1], part))
            if best[j] is None or cand < best[j]:
                best[j], back[j] = cand, i
    if best[n] is None:
        return None
    starts, j = [], n
    while j:
        j = back[j]
        starts.append(j)
    return sorted(starts)


def parts(verses: list[tuple[int, int]], size: dict, total: int, starts: list[int], tiers: dict,
          sections: list[list[tuple[int, int]]]) -> list[dict]:
    """The parts as the chapter data gives them: their verses, sections, start kind and length."""
    s_all = sum(size.get(v, 0) for v in verses)
    bounds = [*starts, len(verses)]
    sec_of = {}
    for k, vs in enumerate(sections):
        for v in vs:
            sec_of.setdefault(v, k)
    out = []
    for a, b in zip(bounds, bounds[1:]):
        vs = verses[a:b]
        out.append({
            "verses": [f"{vs[0][0]}:{vs[0][1]}", f"{vs[-1][0]}:{vs[-1][1]}"],
            "sections": [sec_of.get(vs[0], 0), sec_of.get(vs[-1], len(sections) - 1)],
            "starts": "start" if a == 0 else tiers.get(vs[0], (None, "verse"))[1],
            "chars": sum(size.get(v, 0) for v in vs) * total // s_all,
        })
    return out


def label(k: int) -> str:
    """A, B, ... Z, AA, AB, ...: the label of part k (0 first)."""
    out = ""
    k += 1
    while k:
        k, r = divmod(k - 1, 26)
        out = chr(65 + r) + out
    return out
