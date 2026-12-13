"""End-to-end checks on real data (downloaded into cache/ on first run)."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bible_song_builder import align, cast, config, edition, lines, plan, profiles, structure  # noqa: E402
from bible_song_builder.__main__ import apply_layout_defaults, build_chapter  # noqa: E402


class Args:
    style = None
    genre = None
    profile = None
    lead = None
    max_lines = None
    min_words = None
    max_chars = None


def build(book, chapter, lead=None):
    bt = edition.load_book("BSB", book)
    al = align.load("BSB", book, bt.file_hash, bt.chapter_fingerprints)
    plan.ensure(book)
    bp = plan.load_book(book)
    vmap = align.verse_map("BSB")
    sp = lines.speaker_hits(bp["speakers"], al, bt, book, lambda b, cv: align.spine_to_edition(vmap, b, cv), align.lexeme_keys(book))
    args = Args()
    apply_layout_defaults(args)
    res = build_chapter(book, chapter, "BSB", bt, al, bp, plan.load_chapter(book, chapter), sp,
                        align.verse_map("BSB"), args, lead=lead)
    return bt, al, res


def words(s):
    return re.findall(r"[^\W\d_]+", s)


class TestSpan(unittest.TestCase):
    def test_parse_span(self):
        self.assertEqual(align.parse_span("5"), [5])
        self.assertEqual(align.parse_span("5-7"), [5, 6, 7])
        self.assertEqual(align.parse_span("4,6"), [4, 6])
        self.assertEqual(align.parse_span("L3,1,2"), [3, 1, 2])
        self.assertEqual(align.parse_span("~"), [])


class TestRuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bt, cls.al, cls.res = build("RUT", 1)

    def test_fingerprint_matches_alignment(self):
        self.assertEqual(self.bt.file_hash, "8b23cf7f")
        self.assertEqual(self.al.kind, "full")
        self.assertFalse(self.al.chapters_off)

    def test_lyrics_are_the_text_verbatim(self):
        """Every word of the chapter, in order, nothing added or dropped."""
        sung = [ln["text"] for s in self.res["data"]["sections"] for ln in s["lines"]]
        text = " ".join(v.text for v in self.bt.chapter_verses(1))
        self.assertEqual(words(" ".join(sung)), words(text))

    def test_voices(self):
        lyr = self.res["lyrics"]
        tags = set(re.findall(r"^\[[^\]]+\]$", lyr, re.M))
        self.assertIn("[Female Vocal]", tags)    # Naomi, Ruth
        self.assertIn("[Female Choir]", tags)    # the two daughters-in-law (1:10), the women (1:19)
        self.assertIn("[Bridge]", tags)          # Ruth 1:16-17, set as poetry
        self.assertFalse(any("Naomi" in t or "Ruth" in t for t in tags))   # tags never name a person
        self.assertIn("Naomi", self.res["notes"])         # names are in the comment block

    def test_profile_is_the_books(self):
        prof = profiles.for_book("BSB", "RUT")
        self.assertEqual(self.res["style"], prof.style)
        self.assertEqual(self.res["data"]["profile"]["name"], prof.name)

    def test_book_text_from_plain_data(self):
        """edition.book_text: the text as plain data (any source format), here one chapter, gives
        the chapter the same fingerprint, and the same speaker labels (they are chapter-local)."""
        one = edition.book_text("BSB", "RUT", {k: v.text for k, v in self.bt.verses.items() if k[0] == 1},
                                paragraph_starts={cv for cv in self.bt.paragraph_starts if cv[0] == 1},
                                name=self.bt.name)
        self.assertEqual(one.chapter_fingerprints[1], self.bt.chapter_fingerprints[1])
        self.assertEqual(one.paragraph_starts, {cv for cv in self.bt.paragraph_starts if cv[0] == 1})
        self.assertEqual(len(one.chapter_verses(1)), 22)
        refs = plan.load_book("RUT")["speakers"]
        lex = align.lexeme_keys("RUT")
        labels = lambda bt: {s: (p.label, p.pointer) for s, p in lines.speaker_labels(  # noqa: E731
            lines.speaker_hits(refs, self.al, bt, "RUT", lexemes=lex), 1).items()}
        whole, alone = labels(self.bt), labels(one)
        # the women of 1:19 are named only in 4:14: with chapter 1 alone, no label but the pointer
        sid, (label, pointer) = next((s, lp) for s, lp in alone.items() if lp[1])
        self.assertIsNone(label)
        self.assertEqual((pointer["book"], pointer["verse"], pointer["strong"]), ("RUT", "4:14", ["H802"]))
        self.assertIsNotNone(whole[sid][0])
        with_4 = edition.book_text("BSB", "RUT", {k: v.text for k, v in self.bt.verses.items() if k[0] in (1, 4)})
        self.assertEqual(labels(with_4)[sid], whole[sid])
        # a partial text: found by its chapter fingerprints alone
        part = edition.book_text("BSB", "RUT", {k: v.text for k, v in self.bt.verses.items() if k[0] == 1}, partial=True)
        al = align.load("BSB", "RUT", part.file_hash, part.chapter_fingerprints, partial=part.partial)
        self.assertNotEqual(al.kind, "none")
        self.assertNotIn(1, al.chapters_off)

    def test_reordered_clauses_get_own_lines(self):
        v6 = [ln["text"] for s in self.res["data"]["sections"] for ln in s["lines"] if ln["verse"] == "1:6"]
        self.assertEqual(v6[0], "When Naomi heard in Moab")
        self.assertIn("by providing them with food,", v6)


class TestPull(unittest.TestCase):
    def test_hand_made(self):
        """BSB's hand-made alignment (pull_unaligned_hand "marks"): an unlinked run with no mark stays
        with the line before (John 9:39 "may see"), one with a comma breaks there (John 4:46-54 "on the
        way, | his servants"); a quotation mark that opens another quote's words starts no line
        (John 4:25 "(called Christ) “is coming.")."""
        _, al, res = build("JHN", 9)
        self.assertEqual(al.kind, "full")
        self.assertIn("\nso that the blind may see\nand those who see\n", res["lyrics"])
        _, _, res = build("JHN", 4)
        self.assertIn("\nAnd while he was still on the way,\nhis servants met him", res["lyrics"])
        self.assertIn("called Christ is coming.\n", res["lyrics"])


class TestSpeech(unittest.TestCase):
    def test_resumed_quote_and_chorus(self):
        """John 21:15: Peter's quote resumes after "he answered," on its own line in his voice, and his
        answer stays a chorus although Jesus's reply follows it (a refrain with quoted words is no mere
        speech frame). Luke 15:6: the shepherd's words inside Jesus's parable are a nested quote."""
        _, _, res = build("JHN", 21)
        self.assertIn("[Chorus]\n[Male Vocal]\nYes, Lord,\n[Lead Vocal]\nhe answered,\n[Male Vocal]\n"
                      "You know I love You.\n", res["lyrics"])
        from bible_song_builder import plan
        rows = [r for r in plan.load_chapter("LUK", 15).rows if (r["chapter"], r["verse"]) == (15, 6)]
        self.assertEqual(rows[-1]["quotation"], "42015004001.42015006014")


class TestLead(unittest.TestCase):
    def test_lead_tags_the_narrator(self):
        """A lead the caller chooses tags only the narrator's lines, with a gendered tag unlike the
        speakers' (profiles.toml [lead_tags]); every speaker's tag stays, and the style has no voice.
        Each song and part opens with a tag, the narrator's too (the Style names no voice). The tag is a
        few characters longer, which may move a cut at the edge (JHN 4: 2 parts become 3), so the lyrics
        are compared without section heads and narrator tags."""
        for book, c in (("RUT", 1), ("JHN", 4)):
            _, _, plain = build(book, c)
            self.assertIn("[Lead Vocal]", plain["lyrics"], (book, c))
            for lead, tag in (("female", "[Female Lead Vocal]"), ("male", "[Male Lead Vocal]")):
                _, _, res = build(book, c, lead)
                strip = lambda s, t: [x for x in s.splitlines()  # noqa: E731
                                      if x and x != t and not re.fullmatch(r"\[(Verse|Bridge|Chorus|Outro|Intro)[^\]]*\]", x)]
                self.assertEqual(strip(res["lyrics"], tag), strip(plain["lyrics"], "[Lead Vocal]"), (book, c, lead))
                self.assertNotIn("[Lead Vocal]", res["lyrics"])
                for song in [res["lyrics"]] + [p["lyrics"] for p in res["parts"]]:
                    first = next(x for x in song.splitlines() if not re.fullmatch(r"\[(Verse \d+|Mood: [^\]]*)\]", x))
                    self.assertRegex(first, r"^\[[^\]]*(Vocal|Choir)\]$", (book, c, lead, song[:80]))
                self.assertEqual((res["style"], res["style_parts"]), (plain["style"], plain["style_parts"]))
                self.assertEqual(res["data"]["profile"]["lead"], lead)
                self.assertIn(f", {lead} lead · Suno persona: ", res["notes"])


class TestStyleParts(unittest.TestCase):
    def test_pieces_make_the_line(self):
        """style_parts: [language, genre, mood] joined with ", " plus suffix is the style line (or fixed)."""
        for book, c in (("RUT", 1), ("PSA", 23), ("PSA", 22), ("EXO", 15), ("LUK", 1)):
            _, _, res = build(book, c)
            p = res["style_parts"]
            self.assertEqual(p, res["data"]["style_parts"])
            line = p["fixed"] or ", ".join(x for x in (p["language"], p["genre"], p["mood"]) if x) + p["suffix"]
            self.assertEqual(line, res["style"], (book, c))

    def test_low_energy_is_slower(self):
        """A low-energy mood (Ruth 1: grief) lowers the profile's BPM instead of adding words, and
        none of the words that made Suno whisper are left in the style line."""
        res = json.loads((ROOT / "examples" / "RUT" / "RUT_001.json").read_text(encoding="utf-8"))
        self.assertEqual(res["style_parts"]["genre"], "country, 78 BPM, acoustic guitar, pedal steel, fiddle")
        for w in ("slow", "sparse", "tender", "intimate", "storytelling"):
            self.assertNotIn(w, res["style"])

    def test_own_genre(self):
        """A client's genre takes the profile's place; the mood's words and tempo are still added, and
        style_parts.tempo says by how much its BPM was changed."""
        from bible_song_builder import moods
        prof = profiles.for_book("BSB", "RUT", genre="lo-fi hip hop, 80 BPM, Rhodes piano")
        grief = moods.Mood("evel", "reading", "test")
        self.assertEqual(moods.chapter_style(prof, grief)[0], "lo-fi hip hop, 68 BPM, Rhodes piano, mournful, melancholic")
        p = moods.style_parts(prof, grief)
        self.assertEqual((p["genre"], p["tempo"]), ("lo-fi hip hop, 68 BPM, Rhodes piano", -15))
        self.assertEqual(moods.style_parts(prof, None)["tempo"], 0)
        self.assertEqual(prof.tags, profiles.for_book("BSB", "RUT").tags)   # the profile's voices stay

    def test_high_energy_and_joy_are_faster(self):
        """High energy (Exodus 15: praise) is 10 % faster, joy (Luke 1) 5 %, from the folk profile's 90 BPM."""
        for book, c, bpm in (("EXO", 15, "99 BPM"), ("LUK", 1, "94 BPM")):
            res = json.loads((ROOT / "examples" / book / f"{book}_{c:03d}.json").read_text(encoding="utf-8"))
            self.assertIn(bpm, res["style_parts"]["genre"], (book, c))


class TestCompact(unittest.TestCase):
    def test_pull_unaligned(self):
        """With a compact alignment (content words only), a line starts at the clause's unlinked
        words before its first linked word: "when the judges ruled", not "when the | judges"."""
        from bible_song_builder import fetch
        ed = fetch.pins()["editions"]["BSB"]
        layer = ed["full_layer"]
        ed["full_layer"] = None
        try:
            bt, al, res = build("RUT", 1)
        finally:
            ed["full_layer"] = layer
        self.assertEqual(al.kind, "compact")
        self.assertIn("\nwhen the judges ruled,\nthere was a famine in the land.\n", res["lyrics"])


    def test_part_fold(self):
        """part-alignments links word parts; a word takes the links of its carrying part ("stem",
        the default) or of all its parts ("fold"). The compact word index (content words' keys,
        function words' keys, lexemes) comes from the part index."""
        from bible_song_builder import align, fetch
        ed = fetch.pins()["editions"]["BSB"]
        layer = ed["full_layer"]
        ed["full_layer"] = None
        try:
            bt = edition.load_book("BSB", "RUT")
            al = align.load("BSB", "RUT", bt.file_hash, bt.chapter_fingerprints)
        finally:
            ed["full_layer"] = layer
        self.assertEqual((al.kind, al.links is al.stem_links), ("compact", True))
        al.use_fold_rule("fold")
        fold = al.links
        self.assertTrue(all(k in fold and al.stem_links[k][1] <= fold[k][1] for k in al.stem_links))
        self.assertTrue(any(al.stem_links.get(k, (None, set()))[1] != v[1] for k, v in fold.items()))
        keys, fn_keys, lexemes = align.source_words("RUT")
        self.assertEqual(len(keys["RUT 1:1"]), len(lexemes["RUT 1:1"]))
        self.assertTrue(fn_keys["RUT 1:1"])          # ו, the article, prepositions
        with self.assertRaises(ValueError):
            al.use_fold_rule("whole")


class TestCast(unittest.TestCase):
    def test_rules(self):
        def info(lemma, name="", members=False, quotes=0, divine=0):
            i = cast.SpeakerInfo(members=members, quotes=quotes, divine=divine)
            if lemma:
                i.lemmas[lemma] += 1
            if name:
                i.names[name] += 1
            return i
        rules = config.cast_rules()
        self.assertEqual(cast.rule_voice(info("אִשָּׁה"), rules)[0], "female")
        self.assertEqual(cast.rule_voice(info("אִשָּׁה אָדוֹן"), rules)[0], "female")     # master's wife
        self.assertEqual(cast.rule_voice(info("אָב נַעֲרָה"), rules)[0], "male")          # the girl's father
        self.assertEqual(cast.rule_voice(info("רָחֵל, לֵאָה"), rules)[0], "female_group")
        self.assertEqual(cast.rule_voice(info("אָב, אֵם"), rules)[0], "group")
        self.assertEqual(cast.rule_voice(info("θεός", quotes=10, divine=10), rules)[0], "divine")
        self.assertEqual(cast.voice_of(None, None), rules["unknown"])

    def test_speaking_verb(self):
        """Hebrew verb gender and number name the voice: Acsah "she said", the Hivites "they said"."""
        table = config.cast_table()
        self.assertEqual(table["c0134"]["voice"], "female")     # Acsah, JOS 15:19
        self.assertEqual(table["c0130"]["voice"], "group")      # the Hivites, JOS 9
        # a Greek participle agrees with its noun, not a person: "a voice saying" stays male (default)
        self.assertNotEqual(table["n0364"]["voice"], "female")

    def test_head_number(self):
        """A plural head word is a group (clause lines speaker_number); not אֱלֹהִים; women only by word or verb."""
        rules = config.cast_rules()
        def info(lemma, gender, number, verb=None):
            i = cast.SpeakerInfo()
            i.lemmas[lemma] += 1
            i.head[(gender, number)] += 4
            if verb:
                i.verb[verb] += 4
            return i
        self.assertEqual(cast.rule_voice(info("זִיפִי", "m", "p"), rules), ("group", "head_number"))
        self.assertEqual(cast.rule_voice(info("ζῷον", "n", "p"), rules)[0], "group")
        self.assertEqual(cast.rule_voice(info("φωνή", "f", "p"), rules)[0], "group")          # voices: not women
        self.assertEqual(cast.rule_voice(info("פָּרָה בָּשָׁן", "f", "p", ("f", "p")), rules)[0], "female_group")
        self.assertNotEqual(cast.rule_voice(info("אֱלֹהִים", "m", "p"), rules)[1], "head_number")
        table = config.cast_table()
        self.assertEqual(table["c0278"]["voice"], "group")           # the Ziphites, 1SA 23
        self.assertEqual(table["c0745"]["voice"], "female_group")    # you cows of Bashan, AMO 4:1
        self.assertNotEqual(table["c0252"]["voice"], "group")        # his armour-bearer, 1SA 14:7

    def test_nested_quote_sung_by_outer_speaker(self):
        _, _, res = build("GEN", 3)
        lyr = res["lyrics"].split("\n")
        i = lyr.index("God has said,")
        self.assertFalse(lyr[i + 1].startswith("["))     # Eve goes on singing God's words


class TestTextForms(unittest.TestCase):
    """passage-facts v0.2: refrains, acrostics, couplet halves, psalm headings."""

    def test_refrain_is_the_chorus(self):
        _, _, res = build("GEN", 1)
        ch = [s for s in res["data"]["sections"] if s["label"] == "Chorus"]
        evening = [s for s in ch if any(ln["text"].startswith("And there was evening") for ln in s["lines"])]
        self.assertEqual(len(evening), 6)               # evening and morning, days 1-6
        saw = [s for s in ch if s["lines"][0]["text"] == "And God saw"]
        self.assertGreaterEqual(len(saw), 2)            # "And God saw that it was good" (the text's own refrain too)
        self.assertNotIn("Then God said,", [ln["text"] for s in ch for ln in s["lines"]])

    def test_speech_frame_is_no_chorus(self):
        """John 1: "καὶ λέγει αὐτῷ" (passage-facts calls it a refrain, 1:41, 45, 51) introduces a
        quote each time: no chorus. 1:32: the quote starts inside the source's clause line
        ("ὅτι Τεθέαμαι"): "I saw" is John's (plan.split_at_quote_starts). With the compact
        alignment, as for most editions."""
        from bible_song_builder import fetch
        ed = fetch.pins()["editions"]["BSB"]
        layer = ed["full_layer"]
        ed["full_layer"] = None
        try:
            _, _, res = build("JHN", 1)
        finally:
            ed["full_layer"] = layer
        self.assertNotIn("Chorus", [s["label"] for s in res["data"]["sections"]])
        ls = [ln for s in res["data"]["sections"] for ln in s["lines"]]
        saw = next(ln for ln in ls if ln["verse"] == "1:32" and "I saw" in ln["text"])
        self.assertTrue(saw["text"].startswith("“I saw"))
        self.assertIsNotNone(saw["speaker"])

    def test_acrostic_letters_start_stanzas(self):
        _, _, res = build("PSA", 119)
        starts = [s["verses"][0] for s in res["data"]["sections"] if any(ln["acrostic"] for ln in s["lines"])]
        self.assertEqual(len(starts), 22)
        self.assertEqual(starts[:3], ["119:1", "119:9", "119:17"])
        self.assertIn("ב Beth", res["notes"])

    def test_heading_terms_and_selah_noted(self):
        _, _, res = build("PSA", 3)
        self.assertIn("Heading terms (not sung): a psalm", res["notes"])
        self.assertIn("Selah at 3:2, 3:4, 3:8", res["notes"])

    def test_half_b_starts_a_line(self):
        _, _, res = build("PSA", 23)
        texts = [ln["text"] for s in res["data"]["sections"] for ln in s["lines"]]
        self.assertIn("He guides me in the paths of righteousness for the sake of His name.", texts)

    def test_section_tag_modes(self):
        from bible_song_builder import render
        self.assertEqual(render.section_tag("Verse 3"), "[Verse 3]")
        self.assertEqual(render.section_tag("Verse 3", number_verses=False), "[Verse]")
        self.assertIsNone(render.section_tag("Verse 3", "chorus_bridge"))
        self.assertEqual(render.section_tag("Chorus", "chorus_bridge"), "[Chorus]")
        self.assertIsNone(render.section_tag("Chorus", "none"))


class TestMoods(unittest.TestCase):
    def moods_of(self, book):
        from bible_song_builder import align, moods
        vmap = align.verse_map("BSB")
        return moods.book_moods(book, structure.passage_facts(book), structure.clause_lines(book, set(range(200))),
                                lambda cv: align.spine_to_edition(vmap, book, cv), config.layout("BSB"))

    def test_mood_list_is_what_the_readers_saw(self):
        """config/mood-list.toml still has the moods passage-mood-spans-model was read with (moods_he.toml,
        moods_sha). A revised mood list fails here until the spans are read again with it."""
        import hashlib
        import json
        import tomllib
        from bible_song_builder import fetch, moods
        path = fetch.hf("passage-mood-spans-model", "moods_he.toml")
        theirs = tomllib.loads(path.read_text(encoding="utf-8"))["moods"]
        ours = moods.mood_list()["moods"]
        self.assertEqual(sorted(ours), sorted(theirs))
        for mid, m in ours.items():
            for f in ("hebrew", "strong", "family"):
                self.assertEqual(m.get(f), theirs[mid].get(f), f"{mid} {f}")
        spans = fetch.hf("passage-mood-spans-model", "data/spans.jsonl").read_text(encoding="utf-8").splitlines()
        shas = {json.loads(s)["moods_sha"] for s in spans if s.strip()}
        self.assertEqual(shas, {hashlib.sha256(path.read_bytes()).hexdigest()[:12]})

    def test_span_section_moods(self):
        """moods.span_section_moods: a line takes the shortest span over it (per pass); a mood
        change over the song's limit is dropped, and the mood before it goes on."""
        from bible_song_builder import moods
        rows = [{"words": [f"w{i}"]} for i in range(8)]

        def span(s, p, a, b, mood, strength=2, agree=True):
            return {"s": s, "pass": p, "mood": mood, "strength": strength, "agree": agree, "first": f"w{a}",
                    "last": f"w{b}", "verses": [[1, a + 1, b + 1]], "because": ""}
        spans = [span(0, "a", 0, 7, "shalom"), span(1, "a", 2, 3, "evel", 3), span(2, "b", 0, 7, "shalom"),
                 span(3, "b", 2, 3, "evel", 3)]
        prof = profiles.for_book("BSB", "RUT")
        secs = [[(rows[0], 10), (rows[1], 10)], [(rows[2], 10), (rows[3], 10)], [(rows[4], 10), (rows[5], 10)]]
        got = moods.span_section_moods("RUT", secs, rows, spans, prof)
        # 60 words: 2 changes at most, so the weaker one back to shalom is dropped (evel goes on)
        self.assertEqual([m.mood if m else None for m in got], ["shalom", "evel", None])
        long = [[(r, 100)] for r in rows[:6]]                                                    # 600 words: 6
        self.assertEqual([m.mood if m else None for m in moods.span_section_moods("RUT", long, rows, spans, prof)],
                         ["shalom", "shalom", "evel", "evel", "shalom", "shalom"])
        self.assertIsNone(moods.span_section_moods("RUT", secs, rows, [], prof))               # no spans: fall back

    def test_span_moods_by_family(self):
        """A section's share is counted by family (rinnah and simchah are both joy), and a section
        with no clear mood goes on in the one before only where that still holds keep_share of it
        (Psalm 22: "desperate" does not run on into the praise)."""
        from bible_song_builder import moods
        order = (["tsarah"] * 2 + ["rinnah", "rinnah", "simchah", "yirah", "yirah"]
                 + ["rinnah", "rinnah", "mivtach", "mivtach", "mivtach", "tsarah", "tsarah", "yirah"]
                 + ["mivtach"] * 3 + ["tsarah"] * 2 + ["yirah"] * 2)
        rows = [{"words": [f"w{i}"]} for i in range(len(order))]
        spans = [{"s": 2 * i + j, "pass": p, "mood": m, "strength": 2, "agree": True, "first": f"w{i}",
                  "last": f"w{i}", "verses": [[1, i + 1, i + 1]], "because": ""}
                 for i, m in enumerate(order) for j, p in enumerate("ab")]
        cuts = [0, 2, 7, 15, len(order)]
        secs = [[(r, 100) for r in rows[a:b]] for a, b in zip(cuts, cuts[1:])]
        got = moods.span_section_moods("PSA", secs, rows, spans, profiles.for_book("BSB", "PSA"))
        # joy 3/5 (rinnah 2/5 alone); then joy keeps 2/8 (no family has half): it goes on;
        # then joy has nothing left: trust, the family with the most
        self.assertEqual([m.mood if m else None for m in got], ["tsarah", "rinnah", None, "mivtach"])

    def test_reading_fills_chapter_mood(self):
        """The chapter reading gives Ruth 1 its mood (no source cue); a psalm keeps its heading's."""
        from bible_song_builder import align, moods
        vmap = align.verse_map("BSB")
        to_ed = lambda cv: align.spine_to_edition(vmap, "RUT", cv)  # noqa: E731
        bp = plan.load_book("RUT")
        got = moods.with_readings(plan.edition_moods(bp, to_ed), bp["readings"], to_ed)
        self.assertEqual((got[1].mood, got[1].basis), ("evel", "reading"))
        self.assertIn("passage-mood-spans-model", got[1].evidence)
        psa = plan.load_book("PSA")
        to_p = lambda cv: align.spine_to_edition(vmap, "PSA", cv)  # noqa: E731
        self.assertEqual(moods.with_readings(plan.edition_moods(psa, to_p), psa["readings"], to_p)[136].mood, "praise")

    def test_heading_moods(self):
        m = self.moods_of("PSA")
        self.assertEqual(m[17].mood, "prayer")          # תְּפִלָּה
        self.assertEqual(m[150].mood, "praise")         # הַלְלוּ יָהּ
        self.assertEqual(m[4].instruments, ("strings",))
        self.assertEqual(m[121].mood, "pilgrimage")     # שִׁיר הַמַּעֲלוֹת
        self.assertEqual((m[23].mood, m[23].basis), ("trust", "type"))   # Tyndale: mivtach
        self.assertEqual(m[119].basis, "commentary")    # Tyndale names five types: none clearly; the commentators: prayer

    def test_commentary_moods(self):
        from bible_song_builder import moods
        self.assertEqual(moods.commentary_mood("וּמִתְפַּלֵּל", {"תפל": "prayer"}), "prayer")
        m = self.moods_of("PSA")[51]
        self.assertEqual((m.mood, m.basis), ("prayer", "commentary"))   # Meiri: לתפלה

    def test_section_moods(self):
        from bible_song_builder import moods
        prof = profiles.for_book("BSB", "PSA")
        vmap = __import__("bible_song_builder.align", fromlist=["x"]).verse_map("BSB")
        to_ed = lambda cv: __import__("bible_song_builder.align", fromlist=["x"]).spine_to_edition(vmap, "PSA", cv)
        spine = sorted({(r["chapter"], r["verse"]) for r in structure.clause_lines("PSA", {22})})
        sm = moods.section_moods("PSA", [[(22, v) for v in range(23, 26)], [(22, 1)]],
                                 *moods.mood_spans("PSA", structure.passage_facts("PSA"), spine,
                                                  structure.clause_lines("PSA", {22})), to_ed, prof)
        self.assertEqual(sm[0].family, "md.samach")                     # 22:23-25 praise in the assembly
        self.assertEqual((sm[0].mood, sm[0].tag), ("simchah", "[Mood: joyful]"))   # by mood-list.toml

    def test_family_words(self):
        """The edition's word for a mood family: its rendering of the noun naming the family's mood."""
        from bible_song_builder import moods
        bt = edition.load_book("BSB", "PSA")
        al = align.load("BSB", "PSA", bt.file_hash, bt.chapter_fingerprints)
        w = moods.family_words(align.lexeme_keys("PSA"), al, bt, "ot")
        self.assertEqual((w["simchah"], w["tsarah"], w["sinah"]), ("joy", "trouble", "hatred"))
        bt = edition.load_book("BSB", "LUK")
        al = align.load("BSB", "LUK", bt.file_hash, bt.chapter_fingerprints)
        self.assertEqual(moods.family_words(align.lexeme_keys("LUK"), al, bt, "nt")["simchah"], "joy")

    def test_heading_words(self):
        """Where the alignment covers a psalm heading, its terms are named in the edition's words.
        The BSB's does not (the title is not verse text), so an alignment that does is made up:
        למנצח on the first two words of 22:1 ("My" is an edge word, trimmed)."""
        import copy
        bt, al, res = build("PSA", 22)
        self.assertIn("Heading terms (not sung): for the leader (למנצח)", res["notes"])
        al2 = copy.copy(al)
        al2.links = {**al.links, "190220010011": ((22, 1), {0}), "190220010012": ((22, 1), {1})}
        sp = lines.speaker_hits(plan.load_book("PSA")["speakers"], al2, bt)
        args = Args()
        apply_layout_defaults(args)
        res2 = build_chapter("PSA", 22, "BSB", bt, al2, plan.load_book("PSA"), plan.load_chapter("PSA", 22), sp,
                             align.verse_map("BSB"), args)
        self.assertIn("Heading terms (not sung): God (למנצח);", res2["notes"])

    def test_song_in_narrative(self):
        self.assertEqual(self.moods_of("EXO")[15].mood, "song")
        self.assertNotIn(12, self.moods_of("JOS"))      # a list of kings in song layout

    def test_style_files(self):
        from bible_song_builder import moods
        prof = profiles.for_book("BSB", "PSA")
        style, added = moods.chapter_style(prof, self.moods_of("PSA")[17])
        self.assertTrue(style.startswith(prof.base_style + ", ") and added)
        self.assertEqual(moods.chapter_style(prof, None), (prof.style, None))


class TestExamples(unittest.TestCase):
    def test_examples_current(self):
        """examples/ is what the code and config build now (make examples to refresh it)."""
        import contextlib
        import io
        import tempfile
        from bible_song_builder.__main__ import main
        ex = ROOT / "examples"
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            for b, c in (("RUT", 1), ("PSA", 22), ("PSA", 23), ("PSA", 136), ("EXO", 15), ("EXO", 39), ("LUK", 1)):
                main([b, str(c), "--out", tmp, "--bare"])
            got = {p.relative_to(tmp): p.read_bytes() for p in Path(tmp).rglob("*") if p.is_file()}
        want = {p.relative_to(ex): p.read_bytes() for p in ex.rglob("*") if p.is_file()}
        self.assertEqual(sorted(got), sorted(want), "files differ: run make examples")
        stale = [str(k) for k in got if got[k] != want[k]]
        self.assertEqual(stale, [], "examples/ is out of date: run make examples")


class TestConfig(unittest.TestCase):
    def test_layers(self):
        self.assertEqual(config.merge({"a": {"x": 1, "y": 2}}, {"a": {"y": 3}}), {"a": {"x": 1, "y": 3}})
        self.assertIn("text", config.layout("BSB"))

    def test_line_start_by_spacing(self):
        """layout.toml [text] line_start "spacing": a line takes the marks touching its first word,
        and an opening mark standing alone; a closing mark, a dash and clause ends stay behind. The
        same rule in every language."""
        cases = [("och sade till honom: ”Vi har", "Vi", "”Vi har"), ("Messias” - det", "det", "det"),
                 ("dit : « Nous", "Nous", "« Nous"), ("Nous » dit-il", "dit", "dit-il"),
                 ("said, “I saw", "I", "“I saw"), ("said.” Then", "Then", "Then"), ("dijo: ¿Qué", "Qué", "¿Qué"),
                 ("他說：「我們", "我", "「我們"), ("Und er sprach: „Kommt", "Kommt", "„Kommt"),
                 ("You — majestic", "majestic", "majestic")]
        rule = lines.line_start_rule({})
        for text, word, line in cases:
            self.assertEqual(text[lines._cut_start(text, text.rindex(word), rule):], line)
        self.assertEqual(lines.line_start_rule({"line_start": "list"})[0], "list")

    def test_stray_link_inside_a_quote(self):
        """lines._strays: a short piece in another voice inside a quote goes back to the quote when a
        stray link put it there (out of source order, no punctuation around it), not when the
        narrator's words are set off ("“Look,” said Naomi, “your …")."""
        def ln(text, quote, seg):
            return lines.LyricLine((1, 15), text, 0, quote, None, seg, row={"seg": seg})
        stray = [ln("”Det var", "q", 39), ln("om", None, 38), ln("honom jag sade:", "q", 40)]
        self.assertEqual([x.quote for x in lines._strays(stray, 3)], ["q", "q", "q"])
        said = [ln("“Look,”", "q", 39), ln("said Naomi,", None, 38), ln("“your sister-in-law", "q", 40)]
        self.assertEqual([x.quote for x in lines._strays(said, 3)], ["q", None, "q"])
        in_order = [ln("Det var", "q", 39), ln("om", None, 40), ln("honom", "q", 41)]
        self.assertEqual([x.quote for x in lines._strays(in_order, 3)], ["q", None, "q"])

    def test_pull_to_the_strongest_mark(self):
        """lines._pull_start: a clause line starts at the strongest mark in the unlinked words before
        its first linked word: a mark the word takes, then a clause end, then a comma; with no mark,
        the whole run. lines._quote_open: a quote starts at its opening mark even past a word the
        narrator's clause is linked to."""
        import re
        from bible_song_builder.edition import Verse

        def verse(text):
            sp = [m.span() for m in re.finditer(r"[^\W\d_]+", text)]
            return Verse(1, 1, text, [text[a:b] for a, b in sp], sp)

        def tok(v, w):
            return v.tokens.index(w)

        rule, ends, commas = lines.line_start_rule({}), lines.CLAUSE_END, lines.COMMAS
        v = verse("Sedan sade han till honom: ”Amen, amen säger jag er")
        own = {tok(v, "sade"), tok(v, "säger")}
        self.assertEqual(lines._pull_start(v, tok(v, "säger"), 0, own, rule, ends, commas), tok(v, "Amen"))
        v = verse("Sedan sade han till honom: Amen, amen säger jag er")
        self.assertEqual(lines._pull_start(v, tok(v, "säger"), 0, own, rule, ends, commas), tok(v, "Amen"))
        v = verse("In the days when the judges ruled")
        self.assertEqual(lines._pull_start(v, tok(v, "judges"), 0, {2, 5}, rule, ends, commas), 3)
        v = verse("instructions: “Do not go onto the road")
        self.assertEqual(lines._quote_open(v, tok(v, "go"), 0, rule), tok(v, "Do"))
        v = verse("“Look,” said Naomi, your sister")
        self.assertIsNone(lines._quote_open(v, tok(v, "your"), 0, rule))
        v = verse("“Do not touch the man’s son")
        self.assertEqual(lines._quote_open(v, tok(v, "son"), 0, rule), 0)

    def test_split_at_quote_starts(self):
        rows = [{"chapter": 1, "verse": 1, "seg": 1, "words": ["a", "b"], "clause_key": "a", "para_end": True},
                {"chapter": 1, "verse": 1, "seg": 2, "words": ["c"], "quotation": "b", "speaker_id": "n1", "clause_key": "c"}]
        got = plan.split_at_quote_starts(rows)
        self.assertEqual([(r["words"], r.get("quotation"), r.get("speaker_id"), r.get("clause_key"), r.get("para_end"))
                          for r in got], [(["a"], None, None, "a", None), (["b"], "b", "n1", None, True),
                                          (["c"], "b", "n1", "c", None)])

    def test_count_units(self):
        self.assertEqual(lines.count_units("In the beginning, God"), 4)
        self.assertEqual(lines.count_units("起初，神创造天地。", "characters"), 7)

    def test_stanzas_split_at_source_breaks(self):
        _, _, res = build("MRK", 1)
        starts = [s["verses"][0] for s in res["data"]["sections"]]
        self.assertIn("1:9", starts)       # Καὶ ἐγένετο ἐν ἐκείναις ταῖς ἡμέραις: a new episode


class TestPlan(unittest.TestCase):
    """The song plan (half 1) holds no edition: the same plan for every edition."""

    def test_plan_is_edition_free(self):
        plan.ensure("RUT")
        bp = plan.load_book("RUT")
        cp = plan.load_chapter("RUT", 1)
        json_text = (ROOT / "plan" / "RUT" / "RUT_001.json").read_text(encoding="utf-8")
        self.assertNotIn("Naomi", json_text + (ROOT / "plan" / "RUT" / "RUT.json").read_text(encoding="utf-8"))
        self.assertEqual(bp["schema"], plan.SCHEMA)
        self.assertEqual({r["chapter"] for r in cp.rows}, {1, 2})          # RUT has no chapter 0
        self.assertTrue(all("words" in r for r in cp.rows))
        self.assertIn('"rows"', json_text)

    def test_usj_layout(self):
        """Paragraphs open with a space before the verse marker in the bsb2usfm USJ; a blank line
        before a paragraph that continues a verse is no verse break."""
        v = lambda n: {"type": "verse", "marker": "v", "number": str(n)}       # noqa: E731
        usj = {"content": [{"type": "chapter", "number": "1"},
                           {"type": "para", "marker": "s1", "content": ["A Heading"]},
                           {"type": "para", "marker": "p", "content": [" ", v(1), "In the beginning. ", v(2), "Then."]},
                           {"type": "para", "marker": "b"},
                           {"type": "para", "marker": "q1", "content": [" ", v(3), "A line,"]},
                           {"type": "para", "marker": "b"},
                           {"type": "para", "marker": "q2", "content": ["its second line."]},
                           {"type": "para", "marker": "q1", "content": [v(4), "And more."]}]}
        lay = edition.usj_layout(usj)
        self.assertEqual(lay["heading_before"], {(1, 1)})
        self.assertEqual(lay["paragraph_starts"], {(1, 1)})
        self.assertEqual(lay["stanza_gaps"], {(1, 3)})
        self.assertEqual(lay["poetry_verses"], {(1, 3), (1, 4)})

    def test_break_candidates(self):
        """The BSB's headings, stanza gaps and paragraphs, at the spine verse and its first word key."""
        plan.ensure("RUT")
        plan.ensure("PSA")
        bp = plan.load_book("RUT")
        self.assertEqual(bp["editions"]["BSB"]["text"], "bsb2usfm-usj")
        rut = {tuple(b["at"]): b for b in plan.load_chapter("RUT", 1).breaks}
        self.assertEqual(rut[(1, 6)]["kinds"], ["heading", "paragraph"])       # "Ruth's Loyalty to Naomi"
        self.assertEqual(rut[(1, 6)]["key"], "080010060011")
        self.assertNotIn((1, 8), rut)            # a paragraph in a short stretch between headings (secondary_from)
        psa = {tuple(b["at"]): b for b in plan.load_chapter("PSA", 18).breaks if b["at"][0] == 18}
        self.assertEqual(psa[(18, 2)]["verse"], [18, 1])                       # spine 18:1 is the title
        self.assertEqual(psa[(18, 2)]["kinds"], ["heading", "stanza"])
        self.assertIn((18, 51), psa)                                          # BSB 18:50: its last stanza

    def test_parts(self):
        """Headings wherever they suffice; a later tier only where they cannot keep the parts under
        the ceiling; then the fewest parts; the usual length (target) breaks ties only."""
        from bible_song_builder import parts
        vs = [(1, v) for v in range(1, 11)]
        size = {v: 100 for v in vs}                       # 1,000 characters of lines, rendered as 1,000
        tiers = {(1, 4): (0, "heading"), (1, 6): (0, "heading"), (1, 8): (0, "heading"),
                 (1, 3): (1, "paragraph"), (1, 9): (2, "source_paragraph")}
        choose = lambda target, ceiling, t=tiers, any_verse=True: parts.choose(   # noqa: E731
            vs, size, 1000, t, 3, target, ceiling, any_verse)
        self.assertIsNone(choose(900, 1000))                      # over the usual length, under the ceiling: one song
        self.assertEqual(choose(600, 600), [0, 5])                # one heading, the more even cut (1:6)
        self.assertEqual(choose(400, 400), [0, 3, 7])             # two headings
        # under 250: 1:1-3 needs the paragraph at 1:3, 1:8-10 the source paragraph at 1:9
        self.assertEqual(choose(250, 250), [0, 2, 3, 5, 7, 8])
        # 3 parts would each be under 400, but 2 fit under 700: 2, the least over 400 (1:6)
        self.assertEqual(choose(400, 700), [0, 5])
        self.assertEqual(choose(600, 600, {}), [0, 5])            # no candidate: any verse start
        self.assertIsNone(choose(600, 600, {}, False))
        out = parts.parts(vs, size, 1000, [0, 5], tiers, [vs[:5], vs[5:]])
        self.assertEqual(out[1], {"verses": ["1:6", "1:10"], "sections": [1, 1], "starts": "heading", "chars": 500})
        self.assertEqual([parts.label(k) for k in (0, 1, 25, 26)], ["A", "B", "Z", "AA"])

    def test_language_style(self):
        """The sung language opens the style line: Glottolog's name (credited), a languages.toml name,
        or none for a language Suno knows from its lyrics."""
        tpi, credit = profiles.language_style("tpi")
        self.assertEqual(tpi, "sung in Tok Pisin, ")
        self.assertIn("Glottolog", credit)
        self.assertEqual(profiles.language_style("ind"), ("sung in Indonesian, ", ""))     # languages.toml
        self.assertEqual(profiles.language_style("eng"), ("", ""))                         # language_skip
        self.assertEqual(profiles.language_style("qaa"), ("", ""))                         # no name
        self.assertEqual(profiles.language_style("gsw", "Bernese Swiss German"),             # the edition's own
                         ("sung in Bernese Swiss German, ", ""))
        self.assertEqual(profiles.language_style("eng", "English"), ("", ""))              # still skipped
        self.assertFalse(profiles.for_book("BSB", "RUT").style.startswith("sung in"))

    def test_psalm_titles(self):
        """A psalm's title rows: a whole verse the English numbering leaves out (3:1, 51:1-2), or the
        start of verse 1 through its heading terms (23:1 מִזְמוֹר לְדָוִד); none in Psalm 1."""
        rows = structure.clause_lines("PSA", {1, 3, 23, 51})
        titles = plan.psalm_titles("PSA", rows, structure.passage_facts("PSA"))
        verses = lambda c: sorted({(r["verse"], r["seg"]) for r in rows if r["chapter"] == c and r["words"][0] in titles})  # noqa: E731
        self.assertEqual(verses(1), [])
        self.assertEqual({v for v, _ in verses(3)}, {1})
        self.assertEqual({v for v, _ in verses(51)}, {1, 2})
        self.assertEqual(verses(23), [(1, 1)])
        self.assertEqual(plan.psalm_titles("JHN", [], []), set())

    def test_sentence_tail(self):
        """A line does not end with one or two words after a sentence mark (studio, gsw PSA 23)."""
        import re
        from bible_song_builder.edition import Verse
        def verse(text):
            spans = [m.span() for m in re.finditer(r"[^\s.,;:!?]+", text)]
            return Verse(1, 1, text, [text[a:b] for a, b in spans], spans)
        strong = set(".;:!?")
        v = verse("E Psalm vom David. Der HERR isch my Hirt, mir fählt nüüt.")
        self.assertEqual(lines._tail_start(v, 5, 0, strong, 2), 4)        # "Der" opens the line
        self.assertEqual(lines._tail_start(v, 4, 0, strong, 2), 4)        # already at the mark
        self.assertEqual(lines._tail_start(v, 10, 0, strong, 2), 10)      # a comma is no sentence mark
        v = verse("vor de Ouge vo myne Finde. Du hesch my Chopf mit Öl gsalbet")
        self.assertEqual(lines._tail_start(v, 8, 0, strong, 2), 6)        # two words
        self.assertEqual(lines._tail_start(v, 8, 0, strong, 1), 8)        # more than n: stays
        v = verse("Do hat Gott gesaht: Es soll Licht werre!")
        self.assertEqual(lines._tail_start(v, 5, 0, strong, 2), 4)
        self.assertEqual(lines._tail_start(v, 5, 4, strong, 2), 5)        # the line before keeps a word

    def test_strip_marks(self):
        """Quotation marks and brackets left out of the lyrics, the words kept; apostrophes stay; a
        single-mark quotation pairs across lines (Exodus 15:9)."""
        from bible_song_builder import render
        cfg = config.layout("BSB")["text"]
        out, kinds = render.strip_marks(["« Nous partons », dit-il (et puis) [the LORD]", "„Geh!“ sagte er",
                                         "He said, “I am”.", "the brothers’ wives, Naomi’s l’homme",
                                         "‘I will pursue,", "my hand will destroy them.’"], cfg)
        self.assertEqual(out, ["Nous partons, dit-il et puis the LORD", "Geh! sagte er", "He said, I am.",
                               "the brothers’ wives, Naomi’s l’homme", "I will pursue,", "my hand will destroy them."])
        self.assertEqual(kinds, ["quotation marks", "brackets"])
        self.assertEqual(render.strip_marks(["‘Go,’ he said"], dict(cfg, single_quote_marks=""))[0], ["‘Go,’ he said"])

    def test_glossary_marks(self):
        """A glossary * right after a word is left out (ELW ROM 1:1, 8:3; Kabyle MRK 1:1); one standing
        alone (ELW's cross-reference lists) stays."""
        from bible_song_builder import render
        cfg = config.layout("BSB")["text"]
        out, kinds = render.strip_marks(["Jesus Chrischdus* dient, zum Aposchdel* beruf",
                                         "em Mose seim Gesetz*.", "Lexbaṛ n Lxiṛ*, Ɛisa Lmasiḥ*",
                                         "1: 2Keen 14,25 * 2: Nah 2-3"], cfg)
        self.assertEqual(out, ["Jesus Chrischdus dient, zum Aposchdel beruf", "em Mose seim Gesetz.",
                               "Lexbaṛ n Lxiṛ, Ɛisa Lmasiḥ", "1: 2Keen 14,25 * 2: Nah 2-3"])
        self.assertEqual(kinds, ["glossary marks"])
        self.assertEqual(render.strip_marks(["Gesetz*"], dict(cfg, drop_glossary_marks=False))[0], ["Gesetz*"])

    def test_spine_chapters(self):
        """An edition chapter reads every spine chapter a verse comes from, also two chapters away
        (the Vulgate and Russian Synodal Psalms: spine PSA 115:1 is their PSA 113:9)."""
        vmap = {"PSA 115:1": "PSA 113:9", "PSA 114:1": "PSA 113:1", "GEN 9:1": "PSA 113:2"}
        self.assertEqual(align.spine_chapters(vmap, "PSA", 113), [112, 113, 114, 115])
        self.assertEqual(align.spine_chapters({}, "RUT", 1), [1, 2])

    def test_runs(self):
        from bible_song_builder import moods
        vs = [(1, 1), (1, 2), (1, 3), (1, 5), (2, 1)]
        self.assertEqual(moods.runs(vs), [[1, 1, 3], [1, 5, 5], [2, 1, 1]])
        self.assertEqual(moods.unrun(moods.runs(vs)), vs)


class TestPsalm(unittest.TestCase):
    def test_superscription_kept_out_of_verse(self):
        bt, al, res = build("PSA", 23)
        self.assertEqual(bt.file_hash, "c867de4b")
        self.assertEqual(al.kind, "full")
        self.assertEqual(res["data"]["setting"], "poetry")
        sung = [ln for ln in res["lyrics"].split("\n") if ln and not ln.startswith("[")]
        self.assertTrue(sung[0].startswith("The LORD is my shepherd"))
        self.assertIn("A Psalm of David.", res["notes"])   # in the comment block


if __name__ == "__main__":
    unittest.main()
