// The join: which edition tokens each Hebrew/Greek word (a MACULA key) aligned to. Mirrors
// bible_song_builder/align.py: the hand-made full layer where there is one, else the links of
// bcv-commons/part-alignments folded onto whole words (each word takes its parts' target words). Nothing is fetched here: the caller passes a `files` object whose
// async json(dataset, path) and text(dataset, path) give a file of a bcv-commons dataset at its
// pinned revision, or null when there is no such file.
import { cvKey, pySplit, splitOnce } from './util.js';

const PARTS = 'part-alignments';

export class Alignment {
    constructor(kind, layer, file) {
        this.kind = kind;          // "full", "compact" or "none"
        this.layer = layer;
        this.file = file;
        this.chaptersOff = new Set();   // edition chapters whose text differs from the aligned text
        this.links = new Map();         // key -> [edition cvKey, Set of token positions]
        this.stemLinks = new Map();     // part-alignments only: the same, from the parts that carry each word's meaning
        this.foldRule = 'fold';
    }

    /** layout.toml [alignment] fold_rule: "stem" keeps the carrying parts' links only (align.use_fold_rule) */
    useFoldRule(rule) {
        if (rule !== 'stem' && rule !== 'fold') throw new Error(`layout.toml [alignment] fold_rule: ${JSON.stringify(rule)} (stem or fold)`);
        if (rule === this.foldRule) return;
        if (rule === 'stem' && this.kind === 'compact') { this.foldLinks = this.links; this.links = this.stemLinks; }
        else if (rule === 'fold' && this.foldLinks) this.links = this.foldLinks;
        this.foldRule = rule;
    }

    positions(key) {
        const hit = this.links.get(key);
        return hit && hit[1].size ? hit : null;
    }
}

/** "5", "5-7", "5,9", "L3,1,2"; "~" and "!" are no positions */
export function parseSpan(s) {
    if (s.startsWith('L')) s = s.slice(1);
    const out = [];
    for (const part of s.split(',')) {
        if (!part || part === '~' || part === '!') continue;
        if (part.includes('-')) {
            const [a, b] = splitOnce(part, '-');
            if (/^\d+$/.test(a) && /^\d+$/.test(b)) for (let x = +a; x <= +b; x++) out.push(x);
        } else if (/^\d+$/.test(part)) out.push(+part);
    }
    return out;
}

function refToCv(ref) {
    const [, cv] = splitOnce(ref, ' ');
    const [c, v] = cv.split(':');
    return /^\d+$/.test(v) ? cvKey(+c, +v) : null;     // "C:title" has no target words
}

/** spine ref -> edition ref, for every verse whose numbering differs */
export async function verseMap(files, edition) {
    return (await files.json(PARTS, `_index/${edition.verse_map}`)).map;
}

/** The spine chapters whose plans edition chapter `chapter` needs: the chapter itself and the ones
 *  next to it, and every spine chapter the verse map moves a verse from into it. Most maps move a
 *  verse at most one chapter; the Vulgate and Russian Synodal maps move some two (spine PSA 115:1 is
 *  their PSA 113:9; ROM 16:25-27 is ROM 14:24-26). align.spine_chapters */
export function spineChapters(vmap, book, chapter) {
    const out = new Set([chapter - 1, chapter, chapter + 1]);
    const split = (r) => { const i = r.indexOf(' '); return i < 0 ? [r, ''] : [r.slice(0, i), r.slice(i + 1)]; };
    for (const [k, v] of Object.entries(vmap)) {
        const [b, cv] = split(k), [b2, cv2] = split(v);
        if (b === book && b2 === book && cv2.split(':')[0] === String(chapter)) out.add(parseInt(cv.split(':')[0], 10));
    }
    return [...out].filter((c) => c > 0).sort((a, b) => a - b);
}

export function spineToEdition(vmap, book, cv) {
    const ref = `${book} ${Math.floor(cv / 1000)}:${cv % 1000}`;
    return refToCv(vmap[ref] ?? ref);
}

/** The aligned text's book hash and 5-hex chapter fingerprints (part-alignments) */
async function publishedFingerprints(files, edition, book) {
    if (!edition.compact_edition) return null;
    const iso = edition.iso;
    const txt = await files.text(PARTS, `${iso[0]}/${iso}/${edition.compact_edition}/_fingerprints.txt`);
    if (txt === null) return null;
    for (const line of txt.split(/\r\n|\n|\r/)) {
        const parts = pySplit(line);
        if (parts.length && parts[0] === book) {
            const chapters = new Map();
            let n = 1;
            for (let tok of parts.slice(3)) {
                if (tok.includes(':')) {
                    const [ns, rest] = splitOnce(tok, ':');
                    n = parseInt(ns, 10);
                    tok = rest;
                }
                chapters.set(n, tok);
                n++;
            }
            return [parts[1], chapters];
        }
    }
    return null;
}

/** The alignment of exactly this text (book fingerprint ``fileHash``). If it has no file, the
 *  latest aligned version is used for the chapters whose chapter fingerprint matches, and the
 *  others are marked chaptersOff. chapterFps: Map chapter -> 64-hex. partial (bt.partial: the
 *  text is only some chapters): the book fingerprint is not looked up first. align.load */
export async function loadAlignment(files, edition, book, fileHash, chapterFps = null, { partial = false } = {}) {
    let al = partial && chapterFps ? null : await load(files, edition, book, fileHash);
    if (al !== null && (al.kind !== 'none' || !chapterFps)) return al;
    const pub = await publishedFingerprints(files, edition, book);
    if (!pub || pub[0] === fileHash) return al ?? await load(files, edition, book, fileHash);
    al = await load(files, edition, book, pub[0]);
    al.chaptersOff = new Set([...chapterFps].filter(([c, fp]) => pub[1].get(c) !== fp.slice(0, 5)).map(([c]) => c));
    if (al.chaptersOff.size) {
        for (const links of [al.links, al.stemLinks]) {
            for (const [k, [cv]] of [...links]) if (al.chaptersOff.has(Math.floor(cv / 1000))) links.delete(k);
        }
    }
    return al;
}

/** Per spine verse: tokens [[key, lexeme, content, carrier], ...] (the source words) and unit_token
 *  [token, ...] (the word each part belongs to; a link's srcOrd indexes it). align.part_index */
export function partIndex(files, book) {
    // asked for by loadAlignment, lexemeKeys and sourceWords: fetched once per files object and book
    let byBook = indexCache.get(files);
    if (!byBook) { byBook = new Map(); indexCache.set(files, byBook); }
    if (!byBook.has(book)) {
        const p = fetchPartIndex(files, book);
        byBook.set(book, p);
        p.catch(() => byBook.delete(book));       // a failed fetch is tried again next time
    }
    return byBook.get(book);
}

const indexCache = new WeakMap();

function fetchPartIndex(files, book) {
    return files.json(PARTS, `_index/${book}.json`);
}

/** compact-alignments' _index from the part index: per verse the content words' keys (a compact
 *  srcOrd indexes it), the function words' keys (fnOrd) and the content words' lexemes. The full
 *  layers and imported alignments count source words this way. align.source_words */
export async function sourceWords(files, book) {
    const ix = await partIndex(files, book);
    const keys = {}, fnKeys = {}, lexemes = {};
    for (const [ref, v] of Object.entries(ix || {})) {
        keys[ref] = v.tokens.filter((t) => t[2]).map((t) => t[0]);
        fnKeys[ref] = v.tokens.filter((t) => !t[2]).map((t) => t[0]);
        lexemes[ref] = v.tokens.filter((t) => t[2]).map((t) => t[1]);
    }
    return { keys, fnKeys, lexemes };
}

/** Strong's number -> the book's source word keys with it, in order (the content words of the part
 *  index, the same for every edition; a key joined with "+" is split into its words). align.lexeme_keys */
export async function lexemeKeys(files, book) {
    const { keys, lexemes } = await sourceWords(files, book);
    const out = new Map();
    for (const [ref, lx] of Object.entries(lexemes)) {
        const ks = keys[ref] || [];
        for (let i = 0; i < Math.min(ks.length, lx.length); i++) {
            if (!/^[0-9]+$/.test(lx[i])) continue;
            const n = parseInt(lx[i], 10);
            if (!out.has(n)) out.set(n, []);
            out.get(n).push(...ks[i].split('+'));
        }
    }
    return out;
}

async function load(files, edition, book, fileHash) {
    const iso = edition.iso;
    const ix = await partIndex(files, book);
    if (ix === null) return new Alignment('none', null, null);
    const refs = Object.keys(ix);
    const { keys, fnKeys } = await sourceWords(files, book);
    const vmap = await verseMap(files, edition);

    let main = null, fn = null, kind = 'none', layer = null, path = null;
    if (edition.full_layer) {
        layer = edition.full_layer;
        path = `${iso[0]}/${iso}/${layer}/${book}_${fileHash}.json`;
        main = await files.json('full-alignments-manual', path);
        if (main !== null) {
            const meta = await files.json('full-alignments-manual', path.replace('.json', '.meta.json'));
            if (meta === null) main = null;
            else { fn = meta.fn; kind = 'full'; }
        }
    }
    // an edition keyed to another source index (a New Testament aligned to the Hebrew NT, manifest
    // `index` "_index-heb_scg") has other source words than the plans: not used
    if (main === null && edition.compact_edition && (edition.index ?? '_index') === '_index') {
        layer = edition.compact_edition;
        path = `${iso[0]}/${iso}/${layer}/${book}_${fileHash}.json`;
        main = await files.json(PARTS, path);
        kind = 'compact';
    }
    if (main === null) return new Alignment('none', null, null);

    const al = new Alignment(kind, layer, path);
    const addKey = (key, target, pos, links = al.links) => {
        for (const k of key.split('+')) {
            if (!k) continue;
            let hit = links.get(k);
            if (!hit) { hit = [target, new Set()]; links.set(k, hit); }
            for (const p of pos) hit[1].add(p);
        }
    };
    const add = (keyList, ordinal, target, pos) => {
        if (ordinal < keyList.length) addKey(keyList[ordinal], target, pos);
    };
    if (kind === 'compact') {
        refs.forEach((ref, i) => {
            const target = refToCv(vmap[ref] ?? ref);
            if (target === null || i >= main.length) return;
            const { tokens, unit_token: unitToken } = ix[ref];
            for (const entry of pySplit(main[i])) {
                const [o, span] = entry.includes(':') ? splitOnce(entry, ':') : [entry, ''];
                if (!/^\d+$/.test(o) || +o >= unitToken.length) continue;
                const [key, , content, carrier] = tokens[unitToken[+o]];
                if (!content) continue;                    // function words: compact's word view has none
                const pos = parseSpan(span);
                addKey(key, target, pos);
                if (+o === carrier) addKey(key, target, pos, al.stemLinks);
            }
        });
        return al;
    }
    refs.forEach((ref, i) => {
        const target = refToCv(vmap[ref] ?? ref);
        if (target === null) return;
        const ck = keys[ref] || [];
        const fk = fnKeys[ref] || [];
        const strings = [[main[i], ck], ...(fn ? [[fn[i], fk]] : [])];
        for (const [s, klist] of strings) {
            for (const entry of pySplit(s)) {
                const head = entry[0];
                if ('!ue'.includes(head)) continue;            // no target word of its own
                if (head === '+') {                            // supplied words, owned by a token
                    for (const item of entry.slice(1).split(',')) {
                        if (!item.includes('>')) continue;
                        const [pos, owner] = splitOnce(item, '>');
                        if (owner.startsWith('f')) add(fk, parseInt(owner.slice(1), 10), target, [parseInt(pos, 10)]);
                        else add(ck, parseInt(owner, 10), target, [parseInt(pos, 10)]);
                    }
                    continue;
                }
                if (!entry.includes(':')) continue;
                const [o, span] = splitOnce(entry, ':');
                if (/^\d+$/.test(o)) add(klist, parseInt(o, 10), target, parseSpan(span));
            }
        }
    });
    return al;
}
