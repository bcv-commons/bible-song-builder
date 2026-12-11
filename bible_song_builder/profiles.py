"""Song profile of a book in an edition (config/profiles.toml, books/<BOOK>.toml, editions.toml)."""
from __future__ import annotations

import copy
import csv
from dataclasses import dataclass, replace
from functools import lru_cache

from .config import VOICES, ConfigError, toml
from .config import book as book_config
from .config import language as language_config


@dataclass
class Profile:
    name: str
    lead: str                   # 'female' or 'male'
    style: str
    persona: str | None         # the Suno persona to select, if set
    tags: dict[str, str]        # voice class -> lyric tag
    base_style: str = ""        # the sound alone: no feel, no edition suffix
    suffix: str = ""            # the edition's style_suffix
    feel: str = ""              # the profile's feel words, added to the style of a chapter without a mood
    moods: dict[str, str] | None = None         # chapter kind -> its own words here (else mood-list.toml)
    instruments: dict[str, str] | None = None   # instrument -> words added
    family_tag: str = "[Mood: {words}]"         # how that tag is written
    language: str = ""          # the sung language, opening every style line ("sung in Tok Pisin, ")
    language_credit: str = ""   # Glottolog's credit, where the name is Glottolog's
    personas: dict[str, str] | None = None      # lead -> the Suno persona of that lead
    lead_tags: dict[str, str] | None = None     # lead -> the narrator's tag when the caller chooses the lead
    lead_chosen: bool = False   # the caller chose the lead: each song opens with the narrator's tag


def with_lead(profile: Profile, lead: str | None) -> Profile:
    """The profile sung with the lead the caller chose: its persona, and the narrator tagged with
    profiles.toml [lead_tags] (gendered, unlike the speakers' tags). None: the profile as it is."""
    if not lead:
        return profile
    if lead not in ("female", "male"):
        raise ConfigError(f"lead {lead!r}; use \"female\" or \"male\"")
    tags = dict(profile.tags)
    tags["narrator"] = (profile.lead_tags or {}).get(lead) or tags.get("narrator")
    return replace(profile, lead=lead, persona=(profile.personas or {}).get(lead) or None, tags=tags,
                   lead_chosen=True)


@lru_cache(maxsize=1)
def glottolog_names() -> dict[str, str]:
    """ISO 639-3 code -> Glottolog's English name of the language (pins.json files.glottolog-languages)."""
    from . import fetch
    with fetch.pinned_file("glottolog-languages").open(encoding="utf-8", newline="") as f:
        return {r["ISO639P3code"]: r["Name"] for r in csv.DictReader(f) if r["ISO639P3code"]}


def language_style(iso: str | None, name: str | None = None) -> tuple[str, str]:
    """(the style line's opening words naming the sung language, e.g. "sung in Tok Pisin, ", and
    Glottolog's credit where the name is Glottolog's), or ("", "") (profiles.toml language_style,
    language_skip; languages.toml style_language). ``name``: the edition's own name for its
    language (pins.json editions.<ED>.language_name, or the caller's: "Bernese Swiss German"),
    used before the others."""
    profs = toml("profiles.toml")
    form = profs.get("language_style", "")
    if not iso or not form or iso in profs.get("language_skip", []):
        return "", ""
    if name:
        return f"{form.format(language=name)}, ", ""
    own = language_config(iso).get("style_language")
    if own is not None:
        return (f"{form.format(language=own)}, " if own else ""), ""
    name = glottolog_names().get(iso)
    if not name:
        return "", ""
    from . import fetch
    return f"{form.format(language=name)}, ", "Language name: " + fetch.pins()["files"]["glottolog-languages"]["credit"]


def _merge(a: dict, b: dict) -> dict:
    out = copy.deepcopy(a)
    for k, v in (b or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def for_book(edition: str, book: str, profile: str | None = None, lead: str | None = None,
             genre: str | None = None) -> Profile:
    """The song profile of a book in an edition. ``genre`` (a client's own sound) takes the place of
    the profile's and the book's style; the profile still gives the voice tags and the mood words."""
    profs = toml("profiles.toml")
    ed = toml("editions.toml").get(edition, {})

    pick: dict = {}
    bc = book_config(book)
    for layer in ({k: bc[k] for k in ("profile", "lead", "style") if k in bc},
                  ed.get("default"), ed.get("books", {}).get(book)):
        pick = _merge(pick, layer or {})
    name = profile or pick.get("profile")
    chosen, lead = lead, lead or pick.get("lead") or "male"
    if name not in profs.get("profiles", {}):
        raise ConfigError(f"config/books/{book}.toml (or _default.toml, editions.toml): book {book} has profile {name!r}, which is not in "
                          f"config/profiles.toml; choose from {', '.join(profs.get('profiles', {}))}")
    if lead not in ("female", "male"):
        raise ConfigError(f"config/books/{book}.toml: lead {lead!r}; use \"female\" or \"male\"")

    p = _merge(profs["profiles"][name], ed.get("profiles", {}).get(name, {}))
    if not p.get("style"):
        raise ConfigError(f"config/profiles.toml: profile {name!r} has no style")
    tags = _merge(profs.get("tags", {}), p.get("tags", {}))
    unknown = sorted(set(tags) - set(VOICES) - {"refrain"})
    if unknown:
        raise ConfigError(f"config/profiles.toml: unknown voice tag name(s) {', '.join(unknown)} "
                          f"(profile {name}); allowed: {', '.join(VOICES)}, refrain")
    suffix = ed.get("style_suffix") or ""
    base = genre or pick.get("style") or p["style"]   # a book's own style line wins over its profile's
    feel = "" if genre or pick.get("style") else p.get("feel", "")   # only for a chapter without a mood
    from . import fetch
    ped = fetch.pins()["editions"].get(edition) or {}
    lang, lang_credit = language_style(ped.get("iso"), ped.get("language_name"))
    lead_tags = _merge(profs.get("lead_tags", {}), p.get("lead_tags", {}))
    bad = sorted(set(lead_tags) - {"female", "male"})
    if bad:
        raise ConfigError(f"config/profiles.toml [lead_tags]: {', '.join(bad)}; use female, male")
    prof = Profile(name=name, lead=lead, style=lang + base + (f", {feel}" if feel else "") + suffix,
                   language=lang, language_credit=lang_credit,
                   persona=(p.get("persona") or {}).get(lead) or None, tags=tags,
                   base_style=base, suffix=suffix, feel=feel,
                   moods=_merge(profs.get("moods", {}), p.get("moods", {})),
                   instruments=_merge(profs.get("instruments", {}), p.get("instruments", {})),
                   family_tag=p.get("family_tag", profs.get("family_tag", "[Mood: {words}]")),
                   personas=dict(p.get("persona") or {}), lead_tags=lead_tags)
    return with_lead(prof, chosen)     # a lead the caller chose also tags the narrator
