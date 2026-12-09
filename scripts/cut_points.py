"""The parts every long chapter of an edition is cut into (the chapter data's "parts", parts.py).

    python3 scripts/cut_points.py [--edition BSB] [BOOK ...]     (make cuts -> output/cut-points.txt)

One line per chapter over layout.toml [length] cut_max: its parts (verses, length, what starts
them), and a summary of which kinds of cut were needed.
"""
import argparse
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bible_song_builder import align, config, edition, lines, plan  # noqa: E402
from bible_song_builder.__main__ import apply_layout_defaults, build_chapter  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--edition", default="BSB")
ap.add_argument("books", nargs="*")
a = ap.parse_args()
args = SimpleNamespace(edition=a.edition, style=None, profile=None, lead=None, max_lines=None, min_words=None,
                       max_chars=None)
apply_layout_defaults(args)
length = config.layout(a.edition).get("length", {})
limit, ceiling = length.get("cut_limit", 4000), length.get("cut_max", 5000)

out, kinds, n_parts, over, above = [], Counter(), Counter(), [], 0
for book in a.books or edition.books(a.edition):
    bt = edition.load_book(a.edition, book)
    al = align.load(a.edition, book, bt.file_hash, bt.chapter_fingerprints)
    plan.ensure(book)
    bp = plan.load_book(book)
    vmap = align.verse_map(a.edition)
    speakers = lines.speaker_hits(bp["speakers"], al, bt, book,
                                  lambda b, cv: align.spine_to_edition(vmap, b, cv), align.lexeme_keys(book))
    for c in sorted({c for c, _ in bt.verses}):
        res = build_chapter(book, c, a.edition, bt, al, bp, plan.load_chapter(book, c, vmap=vmap), speakers, vmap, args)
        ps = res["data"]["parts"]
        if not ps:
            continue
        n_parts[len(ps)] += 1
        kinds.update(p["starts"] for p in ps[1:])
        over += [f"{book} {c} {p['verses'][0]}" for p in ps if p["chars"] > ceiling]
        above += sum(p["chars"] > limit for p in ps)
        out.append(f"{book} {c:<4}{len(res['lyrics']):>6}  " + "  |  ".join(
            f"{p['verses'][0]}-{p['verses'][1]} {p['chars']} ({p['starts']})" for p in ps))

print(f"{a.edition}, cut_max {ceiling}, cut_limit {limit}: {len(out)} chapters cut")
print("parts per chapter:", dict(sorted(n_parts.items())))
print("cuts by kind:", dict(kinds.most_common()))
print(f"parts over cut_limit (allowed, as it saves a cut): {above} of {sum(k * v for k, v in n_parts.items())}")
print("parts over cut_max (a single verse, or no cut allowed):", over or "none")
print()
print("\n".join(out))
