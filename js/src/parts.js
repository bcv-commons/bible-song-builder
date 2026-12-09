// Parts: where a chapter too long for one song is cut into several (layout.toml [length]).
// Mirrors bible_song_builder/parts.py: the plan's break candidates in tiers (cut_tiers), a later
// tier only where the earlier ones cannot keep every part under cut_max, any verse start last
// (cut_any_verse); then the fewest parts, the least over cut_limit, the most even. Verses are cvKey integers.
import { fmtCv, tupleLess } from './util.js';

export const SOURCE_PARAGRAPH = 'source_paragraph';

/** Map edition verse -> [tier, kind] for every verse start that may begin a part (parts.verse_tiers) */
export function verseTiers(lines, breaks, toEd, chapter, tiers) {
    const tierOf = new Map();
    tiers.forEach((kinds, t) => { for (const k of kinds) if (!tierOf.has(k)) tierOf.set(k, t); });
    const out = new Map();
    const add = (cv, kind) => {
        if (tierOf.has(kind) && (!out.has(cv) || tierOf.get(kind) < out.get(cv)[0])) out.set(cv, [tierOf.get(kind), kind]);
    };
    for (const b of breaks) {
        const cv = toEd(b.at[0] * 1000 + b.at[1]);
        if (cv !== null && Math.floor(cv / 1000) === chapter) for (const k of b.kinds) add(cv, k);
    }
    for (let i = 1; i < lines.length; i++) {
        if (lines[i - 1].para_end && lines[i].cv !== lines[i - 1].cv) add(lines[i].cv, SOURCE_PARAGRAPH);
    }
    return out;
}

/** Indexes into verses where a part starts (0 first), or null if the chapter fits (parts.choose).
 *  size: Map verse -> lyric-line characters; total: the rendered lyrics' length. */
export function choose(verses, size, total, tiers, nTiers, target, ceiling, anyVerse) {
    const sz = (v) => size.get(v) || 0;
    const sAll = verses.reduce((a, v) => a + sz(v), 0);
    if (total <= ceiling || !verses.length || !sAll) return null;
    const n = verses.length;
    const pre = [0];
    for (const v of verses) pre.push(pre[pre.length - 1] + sz(v));
    const last = nTiers;
    const tierAt = verses.map((v) => (tiers.has(v) ? tiers.get(v)[0] : last));
    const best = new Array(n + 1).fill(null);
    const back = new Array(n + 1).fill(0);
    best[0] = new Array(last + 4).fill(0);   // tier counts (worst first), parts, length over target, largest part
    for (let j = 1; j <= n; j++) {
        for (let i = j - 1; i >= 0; i--) {
            const part = pre[j] - pre[i];
            if (part * total > ceiling * sAll && j - i > 1) break;
            if (best[i] === null) continue;
            const t = i ? tierAt[i] : null;
            if (t === last && !anyVerse) continue;
            const cand = best[i].slice();
            if (t !== null) cand[last - t] += 1;
            cand[last + 1] += 1;
            cand[last + 2] += Math.max(0, part * total - target * sAll);
            cand[last + 3] = Math.max(cand[last + 3], part);
            if (best[j] === null || tupleLess(cand, best[j])) {
                best[j] = cand;
                back[j] = i;
            }
        }
    }
    if (best[n] === null) return null;
    const starts = [];
    let j = n;
    while (j) {
        j = back[j];
        starts.push(j);
    }
    return starts.sort((a, b) => a - b);
}

/** The parts as the chapter data gives them (parts.parts); sections: each section's verses */
export function parts(verses, size, total, starts, tiers, sections) {
    const sz = (v) => size.get(v) || 0;
    const sAll = verses.reduce((a, v) => a + sz(v), 0);
    const bounds = [...starts, verses.length];
    const secOf = new Map();
    sections.forEach((vs, k) => { for (const v of vs) if (!secOf.has(v)) secOf.set(v, k); });
    const out = [];
    for (let k = 0; k + 1 < bounds.length; k++) {
        const [a, b] = [bounds[k], bounds[k + 1]];
        const vs = verses.slice(a, b);
        out.push({
            verses: [fmtCv(vs[0]), fmtCv(vs[vs.length - 1])],
            sections: [secOf.get(vs[0]) ?? 0, secOf.get(vs[vs.length - 1]) ?? sections.length - 1],
            starts: a === 0 ? 'start' : (tiers.has(vs[0]) ? tiers.get(vs[0])[1] : 'verse'),
            chars: Math.floor(vs.reduce((x, v) => x + sz(v), 0) * total / sAll),
        });
    }
    return out;
}

/** A, B, ... Z, AA, AB, ...: the label of part k (parts.label) */
export function label(k) {
    let out = '';
    k += 1;
    while (k) {
        const r = (k - 1) % 26;
        k = Math.floor((k - 1) / 26);
        out = String.fromCharCode(65 + r) + out;
    }
    return out;
}
