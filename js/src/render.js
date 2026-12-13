// Suno lyrics: sections with voice tags, and the notes that go with them. Mirrors
// bible_song_builder/render.py. Every lyric line is the edition's own text, verbatim.
import { Stanza } from './lines.js';
import { count, fmtCv, cvC, pyLen, pyStr, pyStrip, wordRuns } from './util.js';

const REFRAIN = Symbol('refrain');

const SENTENCE_PUNCT = new Set('.,;:!?…—–');
const WORD_CH = /^[\p{L}\p{N}\p{M}]$/u;
const isWordCh = (c) => c !== '' && WORD_CH.test(c);

/** [the lyric lines with quotation marks and brackets left out, the words kept; what was left out]
 *  (render.strip_marks). Strings are read by code point, as Python does. */
export function stripMarks(texts, textCfg) {
    const cfg = textCfg || {};
    const on = cfg.drop_quote_marks ?? false;
    const dbl = new Set(on ? cfg.quote_marks || '' : '');
    const single = new Set(on ? cfg.single_quote_marks || '' : '');
    const brackets = new Set(cfg.drop_brackets ? cfg.brackets || '' : '');
    const glossary = new Set(cfg.drop_glossary_marks ? cfg.glossary_marks || '' : '');
    const cps = texts.map((t) => [...t]);
    const drop = new Set();
    const key = (n, i) => `${n},${i}`;
    const opened = [];
    cps.forEach((t, n) => {
        t.forEach((c, i) => {
            if (dbl.has(c) || brackets.has(c)) {
                drop.add(key(n, i));
            } else if (glossary.has(c)) {                                                // Chrischdus* dient
                if (isWordCh(i ? t[i - 1] : '') && !isWordCh(i + 1 < t.length ? t[i + 1] : '')) drop.add(key(n, i));
            } else if (single.has(c)) {
                const prev = i ? t[i - 1] : '', nxt = i + 1 < t.length ? t[i + 1] : '';
                if (isWordCh(prev) && isWordCh(nxt)) return;                          // inside a word: l’homme
                if (!isWordCh(prev) && !SENTENCE_PUNCT.has(prev) && (isWordCh(nxt) || dbl.has(nxt))) {
                    opened.push([n, i]);                                                  // ‘Go
                } else if (opened.length && !isWordCh(nxt) && (SENTENCE_PUNCT.has(prev) || nxt === '' || SENTENCE_PUNCT.has(nxt) || dbl.has(nxt))) {
                    drop.add(key(...opened.pop()));                                      // Go,’ / Lord’.
                    drop.add(key(n, i));
                }
            }
        });
    });
    // the inner space of a spaced mark goes with it: "« Nous partons »," -> "Nous partons,"
    const order = [...drop].map((k) => k.split(',').map(Number)).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    for (const [n, i] of order) {
        const t = cps[n];
        const before = i ? t[i - 1] : '', after = i + 1 < t.length ? t[i + 1] : '';
        if (after === ' ' && (before === '' || before === ' ')) drop.add(key(n, i + 1));
        else if (before === ' ' && after !== ' ' && !isWordCh(after)) drop.add(key(n, i - 1));
    }
    const kinds = [];
    const out = cps.map((t, n) => {
        const kept = t.filter((c, i) => !drop.has(key(n, i))).join('');
        if (kept === texts[n]) return kept;
        t.forEach((c, i) => {
            if (drop.has(key(n, i)) && c !== ' ') {
                const k = brackets.has(c) ? 'brackets' : glossary.has(c) ? 'glossary marks' : 'quotation marks';
                if (!kinds.includes(k)) kinds.push(k);
            }
        });
        return pyStrip(kept.replace(/ {2,}/g, ' '));
    });
    return [out, kinds];
}

const norm = (s) => wordRuns(s.toLowerCase()).join(' ');

function section(label, stanza, sung, refrain = new Set(), kind = 'start') {
    return { label, stanza, sung, refrain, kind, mood: null };
}

/** Edition lines repeated word for word (chorus source "lines") */
export function repeatedLines(lines, minRepeats, minWords) {
    const c = new Map();
    for (const ln of lines) count(c, norm(ln.text));
    return new Set([...c].filter(([t, n]) => n >= minRepeats && t.split(' ').filter(Boolean).length >= minWords).map(([t]) => t));
}

/** Sections from stanzas (render.sections) */
export function sections(stanzas, setting, sungVerses, chorus = null) {
    chorus = chorus || {};
    const src = chorus.source ?? 'text';
    const all = stanzas.flatMap((s) => s.lines);
    if (src === 'lines') for (const ln of all) ln.refrain = null;
    if (src === 'lines' || src === 'both') {
        const rep = repeatedLines(all, chorus.lines_min_repeats ?? 3, chorus.lines_min_words ?? 3);
        for (const ln of all) if (ln.refrain === null && rep.has(norm(ln.text))) ln.refrain = 'rep:' + norm(ln.text);
    }
    const ids = new Set(all.filter((ln) => ln.refrain).map((ln) => ln.refrain));
    const inline = (chorus.style ?? 'section') === 'inline';

    const occurrences = (lns) => {
        const c = new Map();
        for (const r of new Set(lns.filter((ln) => ln.refrain).map((ln) => ln.refrain))) count(c, r.split('#')[0]);
        return c.size ? Math.max(...c.values()) : 0;
    };

    const out = [];
    let n = 0;
    for (const st of stanzas) {
        const vs = st.verses;
        const sung = vs.filter((v) => sungVerses.has(v)).length * 2 > vs.length;
        const labelSung = setting !== 'prose' || sung;
        if (occurrences(st.lines) >= (inline ? 1 : 2)) {
            // the refrain returns inside the stanza: keep it whole, call and response
            if (setting === 'prose' && sung) out.push(section('Bridge', st, true, ids, st.reason));
            else out.push(section(`Verse ${++n}`, st, labelSung, ids, st.reason));
            continue;
        }
        // cut the stanza around its chorus lines
        const runs = [];
        for (const ln of st.lines) {
            const isCh = ln.refrain !== null;
            if (runs.length && runs[runs.length - 1][0] === isCh) runs[runs.length - 1][1].push(ln);
            else runs.push([isCh, [ln]]);
        }
        // a single line left over in the verse right after a chorus stays with it
        let k = 1;
        while (k < runs.length) {
            const prev = runs[k - 1][1];
            if (runs[k - 1][0] && !runs[k][0] && runs[k][1].length === 1 && runs[k][1][0].cv === prev[prev.length - 1].cv) {
                runs[k - 1][1].push(...runs[k][1]);
                runs.splice(k, 1);
                if (k < runs.length && runs[k][0] === runs[k - 1][0]) {
                    runs[k - 1][1].push(...runs[k][1]);
                    runs.splice(k, 1);
                }
            } else k++;
        }
        runs.forEach(([isCh, lns], k2) => {
            const before = k2 ? runs[k2 - 1][1] : null;
            const kind = k2 === 0 ? st.reason : (lns[0].cv === before[before.length - 1].cv ? 'midverse' : 'chorus');
            if (isCh) out.push(section('Chorus', new Stanza(lns, kind), true, new Set(), kind));
            else if (setting === 'prose' && sung) out.push(section('Bridge', new Stanza(lns, kind), true, new Set(), kind));
            else out.push(section(`Verse ${++n}`, new Stanza(lns, kind), setting !== 'prose', new Set(), kind));
        });
    }
    return out;
}

export function range(verses) {
    const a = verses[0], b = verses[verses.length - 1];
    if (a === b) return fmtCv(a);
    return cvC(a) === cvC(b) ? `${fmtCv(a)}-${b % 1000}` : `${fmtCv(a)}-${fmtCv(b)}`;
}

const OPEN = Symbol('open');      // the voice before a song's first line
const voiceOfLine = (ln) => (ln.quote === null ? 'narrator' : ln.speaker ? ln.speaker.voice : 'narrator');

/** The tag written for a section, or null (layout.toml [sections]) */
export function sectionTag(label, mode = 'all', numberVerses = true) {
    if (mode === 'none') return null;
    if (label.startsWith('Verse')) {
        if (mode === 'chorus_bridge') return null;
        return numberVerses ? `[${label}]` : '[Verse]';
    }
    return `[${label}]`;
}

/** [the notes, the lyrics] (render.render) */
export function render(bookName, chapter, editionName, setting, secs, credits, profile,
    { maxChars = 5000, extraNotes = null, names = null, layout = null, letterNames = null, styleNote = null, part = null } = {}) {
    layout = layout || {};
    const secCfg = layout.sections || {};
    const mode = secCfg.tags ?? 'all', numbered = secCfg.number_verses ?? true;
    const selahTag = (layout.psalms || {}).selah_tag ?? '';
    const tags = profile.tags;
    const body = [];
    const castUsed = new Map();
    // a chosen lead (withLead): no tag is in force at the start, so the first line is tagged, narrator too
    let curKey = profile.lead_chosen ? OPEN : null, curTag = profile.lead_chosen ? null : tags.narrator ?? null, curMood = null;
    // part: one part of a chapter cut into songs (render.render), its [Verse n] numbered from 1
    const [sung, dropped] = stripMarks(secs.flatMap((s) => s.stanza.lines.map((ln) => ln.text)), layout.text);
    let sungAt = 0;
    const label = new Map();
    for (const s of secs) if (part && s.label.startsWith('Verse ') && !label.has(s.label)) label.set(s.label, `Verse ${label.size + 1}`);
    secs.forEach((s, k) => {
        if (body.length) body.push('');
        const head = sectionTag(label.get(s.label) ?? s.label, mode, numbered);
        if (head) body.push(head);
        const moodTag = s.mood ? s.mood.tag : (part && k === 0 ? part.mood ?? null : null);
        if (moodTag && moodTag !== curMood) body.push(moodTag);   // a section without a mood goes on in the mood before it
        curMood = moodTag || curMood;
        for (const ln of s.stanza.lines) {
            let key, tag;
            if (ln.refrain !== null && s.refrain.has(ln.refrain)) {
                key = REFRAIN;
                tag = tags.refrain ?? '[Choir]';
            } else {
                const v = voiceOfLine(ln);
                key = v === 'narrator' ? null : (ln.speaker && ln.speaker.id ? ln.speaker.id : ln.quote);
                tag = tags[v] ?? '';
                if (v !== 'narrator' && ln.speaker) {
                    const who = (names ? names(ln.speaker) : null) || ln.speaker.label || 'unnamed';
                    if (!castUsed.has(tag)) castUsed.set(tag, []);
                    if (!castUsed.get(tag).includes(who)) castUsed.get(tag).push(who);
                }
            }
            const text = sung[sungAt++];
            if (!text) continue;            // only marks
            if (key !== curKey && tag && (tag !== curTag || key !== null)) body.push(tag);
            curKey = key;
            curTag = tag;
            body.push(text);
            if (ln.selah && selahTag) body.push(selahTag);
        }
    });
    const lyrics = body.join('\n') + '\n';

    const notes = [`${bookName} ${chapter} · ${editionName} · setting: ${setting}`
        + (part ? ` · part ${part.label} of ${part.of}, verses ${part.verses}: a song of its own` : ''),
        `Profile: ${profile.name}, ${profile.lead} lead · Suno persona: `
        + (profile.persona || `(not set: profiles.toml [profiles.${profile.name}] persona.${profile.lead})`)];
    if (styleNote) notes.push(styleNote);
    if (castUsed.size) {
        notes.push('Voices: ' + [...castUsed].map(([t, w]) => `${t} ${w.join(', ')}`).join('; ')
            + `; ${pyStr(tags.narrator)} or no tag = the narrator (the persona)`);
    }
    if (mode !== 'all') notes.push(`Section tags: ${mode} (layout.toml); the sections are still listed here`);
    for (const s of secs) {
        const letters = s.stanza.lines.filter((ln) => ln.acrostic).map((ln) => ln.acrostic);
        const let_ = letters.length ? '  · ' + letters.map((x) => pyStrip(`${x} ${(letterNames || {})[x] ?? ''}`)).join(', ') : '';
        const md = s.mood ? `  · ${s.mood.tag} ${s.mood.mood} ${pyStr(s.mood.hebrew)} (${s.mood.family})` + (s.mood.word ? ` “${s.mood.word}”` : '') + `, from ${s.mood.evidence}` + (s.mood.model ? ' (model-read)' : '') : '';
        notes.push(`[${label.get(s.label) ?? s.label}] ${range(s.stanza.verses)}${let_}${md}`);
    }
    notes.push(...(extraNotes || []));
    notes.push("Shortened or paraphrased: nothing; every line is the edition's text, verbatim.");
    const marks = dropped.filter((k) => k !== 'glossary marks');
    if (marks.length) {
        notes.push('Left out of the lyrics: ' + marks.join(' and ') + ' (Suno speaks quoted text, sings (…) as a '
            + "backing vocal and reads […] as a tag); the words are the edition's (layout.toml [text]).");
    }
    if (dropped.includes('glossary marks')) {
        notes.push("Left out of the lyrics: glossary marks (the * after a word in the edition's glossary, which "
            + "Suno would read out); the words are the edition's (layout.toml [text]).");
    }
    if (pyLen(lyrics) > maxChars) notes.push(`Length: ${pyLen(lyrics)} characters, over ${maxChars}; shorten before use and list the cuts here.`);
    notes.push(...credits);
    return [notes.join('\n') + '\n', lyrics];
}
