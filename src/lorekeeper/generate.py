"""Generate a Lorekeeper index from an EPUB with a model (see SPEC.md §6 for the content rules).

The book is read forward in large chunks of whole paragraphs (about a chapter), one extraction call
each. The model sees only that chunk, the story-so-far recap, and what is already known about
entities named in it, so it cannot leak later text, and it reports only what the chunk adds:
output size is what makes local generation slow. Python, not the model, owns everything structural:
anchors, ids, reveal points, name matching and de-duplication. Every claim then passes the
mechanical rules, a rephrase retry if it copies the book, and a support check against the
paragraphs it cites. Anything that fails is dropped: a missing fact is better than a wrong one.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import bookkind, kinship, merge, recap_ends, stableids, text, validate
from .epub import Book
from .llm import LLM, Cancelled

GENERATOR_VERSION = "0.3.0"
PROMPT_VERSION = "extract-v12"
MAX_PART_WORDS = 20000   # a whole-chapter part is never longer than this (cloud); Ollama: see max_part_words
MAX_EVENTS = 60          # events requested per part, in any mode: more than a backend can return in one reply
MAX_DETAILS = 8          # details requested per entity per part
BRIDGE_WORDS = 150       # context shown from the end of the previous part in chapter mode
WORDS_PER_TOKEN = 0.55
MAX_COPY = validate.MAX_VERBATIM_WORDS + 1
MAX_CONTEXT_FACTS = 4
MAX_CONTEXT_TIES = 8
MAX_KNOWN_LIST = 150
MAX_DISAMBIGUATE = 4   # model calls per chunk that settle which entry a name belongs to

TYPES = {
    "person": "an individual character, named or clearly identified; includes non-humans who speak and act as characters (a ghost, a centaur, a talking cat)",
    "creature": "an animal, monster or kind of being: a pet, a mount, a dragon, a species",
    "place": "a geographic location, building, room or establishment",
    "group": "a regiment, organization, institution, family or other collective",
    "object": "a ship, document, weapon or other significant physical thing",
    "concept": "an idea, method, discovery or event-like phenomenon (a war, a disease)",
    "term": "a word or phrase with a special meaning in the story",
}

def default_chunk_words(provider: str | None) -> int:
    """Words per model call. A cloud model reads about a chapter at a time, so events and summaries
    come from one reading of it; a local model keeps the smaller chunk its context and speed allow."""
    return 2500 if (provider or "ollama") == "ollama" else 8000


def default_chunk_mode(provider: str | None) -> str:
    """Whole chapters with a cloud model (measured: scenes stay whole and far fewer claims are dropped where
    chapters exceed the part size, no change where they don't); fixed-size parts with Ollama."""
    return "words" if (provider or "ollama") == "ollama" else "chapter"


def max_part_words(provider: str | None, num_ctx: int = 16384) -> int:
    """The longest part chapter mode sends. A cloud model: MAX_PART_WORDS. Ollama: the context minus room for
    the output (4,096 tokens) and the prompt scaffolding (about 3,000 tokens of instructions, known entities and
    recap), times 0.7 words per token, at least 1,500 and never above the cloud cap:
    max(1500, int((num_ctx - 4096 - 3000) * 0.7)). 8,192 -> 1,500; 16,384 -> 6,501; 32,768 -> 17,970."""
    if (provider or "ollama") != "ollama":
        return MAX_PART_WORDS
    return min(MAX_PART_WORDS, max(1500, int((num_ctx - 4096 - 3000) * 0.7)))


_HEADING_END = re.compile(r"[.!?,;:\u2014\u2013\-\u2026\"\u201c\u201d'\u2019)]$")
_SENTENCE_PUNCT = re.compile(r"[.!?;:,\"\u201c\u201d]|\u2014|\u2013|\.\.\.|\u2026")
_ROMAN = re.compile(r"^[IVXLCDM]+$")


def is_scene_break(raw: str, n_words: int) -> bool:
    """A heading-like block: under 6 words, no sentence punctuation in it, not ending in a dash, ellipsis or
    comma, and every word capitalised, all capitals, or a number or Roman numeral. (The text model keeps only
    blocks with words, so separators such as `* * *` never reach here.)"""
    t = raw.strip()
    if not t or n_words >= 6 or n_words < 1 or _HEADING_END.search(t) or _SENTENCE_PUNCT.search(t):
        return False
    toks = t.split()
    if len(toks) == 1 and (t.isdigit() or _ROMAN.match(t)):
        return True
    return all(w[:1].isupper() or w.isdigit() for w in toks)


# How much to extract. Output size is what makes generation slow, so depth trades coverage for speed.
DEPTHS = {
    "light": {"who": "only characters, places and things that matter to the story or recur",
              "per_entity": lambda words: 1, "relations": False},
    "standard": {"who": "the cast and anything a reader might want to look up later; skip one-off mentions",
                 "per_entity": lambda words: max(2, round(words / 1500)), "relations": True},
    "deep": {"who": "everyone and everything named, including minor characters and terms",
             "per_entity": lambda words: max(3, round(words / 800)), "relations": True},
}

# Wording that only makes sense with knowledge of later text (SPEC.md §6.2).
# A profile describes who someone is, not where the story has got to with them.
MOMENTARY = re.compile(r"\b(now|currently|at the moment|at present|has just|have just|has begun to|have begun to|is about to|"
                       r"are about to|on (his|her|their|its) way|so far in the story)\b", re.IGNORECASE)

# Words that state how two people are tied. A description may use one only if the text it was
# written from does (or the entity's notes do): models know these ties from the book itself.
TIE_WORDS = ("wife", "husband", "fiancé", "fiancée", "betrothed", "intended", "engaged", "married", "widow",
             "widower", "bride", "groom", "lover", "mistress", "mother", "father", "parents", "son", "daughter",
             "brother", "sister", "uncle", "aunt", "nephew", "niece", "cousin", "heir")
_TIE_FORMS = {"wife": {"wives"}, "parents": {"parent"}, "married": {"marry", "marries", "marriage", "wed"},
              "fiancé": {"fiance", "fiancee", "fiances", "fiancees"}, "fiancée": {"fiance", "fiancee", "fiances", "fiancees"},
              "widow": {"widowed"}, "bride": {"brides"}, "heir": {"heirs", "heiress"}}


def _plain_words(t: str) -> list[str]:
    t = unicodedata.normalize("NFKD", str(t)).casefold()
    return re.findall(r"\w+", "".join(ch for ch in t if not unicodedata.combining(ch)))


def _tie_forms(w: str) -> set[str]:
    base = _plain_words(w)[0]
    return {base, base + "s", base + "es", *_TIE_FORMS.get(w, set())} | {f for x in _TIE_FORMS.get(w, ()) for f in (x,)}


def unsupported_tie(claim: str, *sources: str) -> str | None:
    """The first tie word in `claim` that none of `sources` uses (whole words, ignoring case and
    accents; plurals and close forms count), else None."""
    have = set(_plain_words(" ".join(sources)))
    mine = set(_plain_words(claim))
    for w in TIE_WORDS:
        if _plain_words(w)[0] in mine:
            if not (_tie_forms(w) & have):
                return w
    return None


HINDSIGHT = re.compile(
    r"\b(seemingly|ostensibly|apparently innocent|unbeknownst|little (does|did) (he|she|they|we)|"
    r"(would|will) (later|eventually|soon)|turns out|in reality|actually (is|was) the|foreshadow\w*|"
    r"at first glance|for now)\b", re.IGNORECASE)

# How much an event drives the story (SPEC.md §4.4): the model weighs each one "turn", "plot" or "minor"; "plot"
# is the ordinary development and is stored as no kind at all.
EVENT_KINDS = ("turn", "minor")
# What sort of tie a relation is (SPEC.md §4.3): the map colours and filters by it, and a newer tie of the
# same kind between the same two replaces the older one instead of drawing a second line.
RELATION_KINDS = ("family", "romance", "friendship", "alliance", "service", "hostility", "acquaintance", "place")
MAX_SETTING_WORDS = 8   # an event's setting is a noun phrase ("the deck of the Demeter"), not a sentence (SPEC §4.4)
SETTING_LEAD = re.compile(r"^(?:(?:in|at|on|inside|aboard|outside)\s+)+", re.IGNORECASE)
NO_SETTING = {"none", "unknown", "n/a", "na", "not stated", "unstated", "unclear", "unspecified", "nowhere"}
LOWER_FIRST = {"the", "a", "an", "his", "her", "their", "my", "our", "its", "your", "this", "that", "these", "those",
               "some", "one", "another", "each", "every"}
MAX_TIE_WORDS = 8   # a label longer than this is a sentence about the two, not a tie
# Words that put a name on somebody else: "her mother Mrs. Westenra", "daughter of Mrs. Westenra".
KIN_WORDS = TIE_WORDS + ("grandmother", "grandfather", "stepmother", "stepfather", "servant", "maid", "master")


# Words for a spouse or partner: "his wife, Mrs. Harker" names the person herself under her married name, and
# "Mrs. Harker's husband" is the same. With the children's words they never make a titled surname someone else's
# in the extended check below ("his son, Mr. Holmwood" is the son), but "her mother Mrs. Westenra", "daughter of
# Mrs. Westenra" and "Mrs. Westenra's daughter" still do.
SPOUSE_WORDS = ("wife", "husband", "fiancé", "fiancée", "betrothed", "intended", "engaged", "married", "widow",
                "widower", "bride", "groom", "lover")
CHILD_WORDS = ("son", "daughter")


def names_a_relative(name: str, texts, titled_here: bool = False) -> bool:
    """True when any of the texts uses `name` for a relative or companion of the subject ("her mother Mrs.
    Westenra", "daughter of Mrs. Westenra", "Mrs. Westenra's daughter"): that name belongs to another person.
    The patterns are `validate.kin_phrase`'s."""
    if titled_here:   # a titled surname beside the entry's own full name: a spouse or child is the entry itself
        kin = tuple(w for w in KIN_WORDS if w not in SPOUSE_WORDS)
        return validate.kin_phrase(name, texts, kin, tuple(w for w in kin if w not in CHILD_WORDS))
    return validate.kin_phrase(name, texts, KIN_WORDS)


# A kin or role word is never a person's name by itself: "Mama" means a different person to each character,
# and "the boy" is whoever the scene is about. `bare_kin_word` is the test; "Uncle Vernon" or "Father Brown"
# (a kin word and a proper name) is a real name and passes.
BARE_WORDS = frozenset({
    "father", "mother", "mama", "mum", "mummy", "mom", "mommy", "dad", "daddy", "papa", "da", "ma", "pa", "parent",
    "parents", "brother", "sister", "son", "daughter", "child", "baby", "uncle", "aunt", "auntie", "cousin", "nephew",
    "niece", "grandmother", "grandfather", "grandparent", "gran", "granny", "grandma", "grandpa", "wife", "husband",
    "boy", "girl", "man", "woman", "lad", "lass", "frere", "pere", "mere", "soeur", "maman"})
_BARE_LEAD = {"the", "a", "an", "my", "his", "her", "their", "our", "your", "its", "this", "that", "old", "young", "little",
              "poor", "dead", "late"}   # no "big"/"elder"...: "Big Brother" is a name
KIN_NOT_NAME = "dropped: kin or role word, not a name"
NAME_LATER = "dropped: name used only later in the book"   # its first use lies past the text indexed so far
NAME_MOVED = "moved: name to its first use"
# A description entity whose notes say the text keeps its identity back is not folded into whoever turns out to be it.
HIDDEN_IDENTITY = re.compile(r"\b(identity|unnamed|nameless|unidentified|unknown (?:man|woman|person|figure|stranger|girl|boy)|"
                             r"true name|real name|disguis\w*|conceal\w*|masked|veiled|hooded)\b", re.IGNORECASE)


def bare_kin_word(name: str) -> bool:
    """True when `name` is only a kin or generic person word once a leading article, possessive pronoun or plain
    adjective is taken off ("Father", "Mama", "my mother", "the old man", "the boy"). A possessive ("Gabriel's
    father") is not bare; a kin word with a proper name ("Uncle Vernon", "Father Brown", "Mother Superior") is not
    either. Accepted loss: a book whose protagonists are only "the man" or "Ma" gets no such entries, because kin
    words as people were the complaint; one-off roles ("a guard", "the porter") are left to the prompt and the
    has-part rule."""
    if _POSSESSIVE.search(name or ""):
        return False
    note = re.search(r"\(([^)]*)\)", name or "")
    if note and note[1].strip()[:1].isupper() and not bare_kin_word(note[1]):
        return False   # "Mama (Auriél)": the note names her, so it is that name (`triage_name`)
    w = _plain_words(clean_name(name))
    while len(w) > 1 and w[0] in _BARE_LEAD:
        w = w[1:]
    return len(w) == 1 and (w[0] in BARE_WORDS or (w[0].endswith("s") and w[0][:-1] in BARE_WORDS))


def is_description(name: str) -> bool:
    """A person named by what they are, not by name: a possessive ("Gabriel's servant"), a lowercase start or
    "the ..."/"a ..." ("the old priest")."""
    name = clean_name(name)
    first = name.split()[0] if name.split() else ""
    return bool(_POSSESSIVE.match(name)) or (first[:1].islower() and first not in merge.NAME_PARTICLES) \
        or first.casefold() in ("the", "a", "an")


_MALE = {"father", "dad", "papa", "son", "brother", "husband", "uncle", "nephew", "grandfather", "grandson", "widower",
         "godfather", "godson", "stepfather", "stepson"}
_FEMALE = {"mother", "mum", "mom", "mama", "daughter", "sister", "wife", "aunt", "niece", "grandmother", "granddaughter",
           "widow", "godmother", "goddaughter", "stepmother"}


def _gender(word: str) -> str | None:
    word = word.removeprefix("step")
    return "m" if word in _MALE else "f" if word in _FEMALE else None


def sex_of(names: list[str], relations: list[dict], eid: str) -> str | None:
    """"m" or "f" when an entity's titles or its own kin ties say so ("Mrs. Westenra", "mother of ..."), else None."""
    for n in names:
        t = {("m" if x in merge.MASCULINE else "f") for x in merge._titles(n) if x in merge.MASCULINE | merge.FEMININE}
        if len(t) == 1:
            return t.pop()
    for r in relations:
        if r["src"] == eid and (p := kinship.parse(r["label"])) and (g := _gender(p["word"])):
            return g
    return None


_AGE = {"elder": "older", "older": "older", "eldest": "older", "younger": "younger", "youngest": "younger"}
_STATUS_MODS: frozenset = frozenset()   # "late", "former" and "ex" must agree too: "Maxim's late wife" is not "wife of Maxim"


def kin_modifiers_agree(described: list[str], tie: list[str]) -> bool:
    """Whether a description's modifiers fit a tie's. Everything that changes who the person is (step, half,
    in-law, foster, adoptive, great, late, former, ex...) must be the same on both sides, so an unmodified "father" never
    matches "stepfather of". An age word ("elder", "younger") on the description must be on the tie too and agree
    with it; an unmodified description matches a tie that carries only an age word ("sister" may be "elder
    sister of"). `strict` sets compare equal, so adopted and adoptive are different words, flipped by kin_ties
    when a tie is read from the owner's end."""
    strict = lambda mods: {{"adopted": "adoptive"}.get(m, m) for m in mods if m not in _AGE and m not in _STATUS_MODS}  # noqa: E731
    age = lambda mods: {_AGE[m] for m in mods if m in _AGE}  # noqa: E731
    if strict(described) != strict(tie):
        return False
    return not (age(described) and age(tie) and age(described) != age(tie)) and not (age(described) and not age(tie))


def identity_modifiers(mods: list[str]) -> frozenset:
    """The modifiers that change who a kin word names (step, half, in-law...): what groups descriptions."""
    return frozenset({"adopted": "adoptive"}.get(m, m) for m in mods if m not in _AGE and m not in _STATUS_MODS)


def flip_modifiers(mods: list[str]) -> list[str]:
    """A tie's modifiers seen from the other end: age words swap, adopted and adoptive swap."""
    swap = {"elder": "younger", "eldest": "youngest", "older": "younger", "younger": "older", "youngest": "eldest",
            "adopted": "adoptive", "adoptive": "adopted"}
    return [swap.get(m, m) for m in mods]


def kin_ties(relations: list[dict], owner: str, parsed: dict, sex, usable) -> list[tuple[str, dict]]:
    """(entity, relation) for each entity the relations already tie to `owner` as the `parsed` kin word says
    ("father of Gabriel", or "Gabriel son of ...", seen from the other end), among those `usable(id)` accepts.
    Modifiers must agree (`kin_modifiers_agree`); a kin word with a sex ("sister") excludes one known
    (`sex(id)`) to be the other sex."""
    replaced = {x for r in relations for x in r.get("replaces", [])}
    want, back = parsed["role"], kinship.ROLES.get(parsed["role"], parsed["role"])
    word, hits = _gender(parsed["word"]), []
    for r in relations:
        if r["id"] in replaced or not (p := kinship.parse(r["label"])):
            continue
        mods = p["modifiers"]
        if r["dst"] == owner and p["role"] == want:
            other, g = r["src"], _gender(p["word"])    # "<other> father of <owner>": the word is about `other`
        elif r["src"] == owner and p["role"] == back:
            other, g = r["dst"], None                  # "<owner> son of <other>": nothing said about `other`
            # An age word then describes the owner, so `other` is the opposite ("Gabriel elder brother of Celene");
            # adopted and adoptive swap the same way.
            mods = flip_modifiers(mods)
        else:
            continue
        if not kin_modifiers_agree(parsed["modifiers"], mods):
            continue
        if other == owner or not usable(other) or (word and (g or sex(other)) not in (None, word)):
            continue
        hits.append((other, r))
    return hits


def kin_relatives(relations: list[dict], owner: str, parsed: dict, sex, usable) -> list[str]:
    """The entities `kin_ties` finds, once each."""
    return list(dict.fromkeys(x for x, _ in kin_ties(relations, owner, parsed, sex, usable)))


def hidden_identity(texts, events, a: str, b: str) -> bool:
    """The text keeps who a description is a mystery: its own notes (`texts`) say so, or a turning point
    (among `events`, dicts with `kind` and `entities`) names both a and b, the revelation itself. Folding
    then would show the answer early. The generator and `profiles --tidy` share this test."""
    return any(HIDDEN_IDENTITY.search(t) for t in texts) or any(
        ev.get("kind") == "turn" and a in ev["entities"] and b in ev["entities"] for ev in events)


def kin_description(name: str) -> tuple[str, dict] | None:
    """("Gabriel", {role, word, ...}) for "Gabriel's sister" / "Dior's elder brother": a possessive whose rest is
    only a kinship word (kinship.parse); None for anything else ("Gabriel's sword", "sister Celene")."""
    m = _POSSESSIVE.match(clean_name(name))
    if not m:
        return None
    parsed = kinship.parse(m["rest"].strip())
    return (m["owner"], parsed) if parsed and parsed["role"] not in ("related",) else None


def names_two_people(name: str, own: list[str], texts) -> bool:
    """True when one sentence uses the titled `name` and one of the entry's own names as two separate mentions
    ("Mrs. Westenra was naturally anxious concerning Lucy"): the title is someone else's, not a second name.
    An apposition ("Mina, Mrs. Harker, ...") is the same person and does not count."""
    if not merge._titles(name):
        return False
    forms = set()
    for o in own:
        if merge._titles(o):
            continue
        forms.add(o)
        first = o.split()[0]
        if len(o.split()) > 1 and first[:1].isupper() and len(first) > 2:
            forms.add(first)
    # The dot after a title is not a sentence end: hide it while splitting ("Mrs." → "Mrs").
    hide = lambda x: re.sub(r"\b(Mr|Mrs|Ms|Messrs|Dr|St|Prof|Rev|Capt|Col|Gen|Lt|Sgt|Mme|Mlle)\.", r"\1", x)
    me = re.compile(rf"(?<![\w'’]){re.escape(hide(name))}(?![\w'’])")
    for t in texts:
        for sentence in re.split(r"(?<=[.!?;])\s+", hide(t or "")):
            spans = [m.span() for m in me.finditer(sentence)]
            if not spans:
                continue
            for f in forms:
                for m in re.finditer(rf"(?<![\w'’]){re.escape(f)}(?![\w'’])", sentence):
                    if any(a <= m.start() < b for a, b in spans):
                        continue   # part of the titled name itself
                    gap = min(abs(m.start() - b) if m.start() >= b else abs(a - m.end()) for a, b in spans)
                    if gap > 3:    # "Mina, Mrs. Harker" is one person; words between make two
                        return True
    return False
ANOTHER_PERSON = "dropped: another person's name"
CREDITS = "dropped: book credits, not cast"


def names_beside_own(name: str, own: list[str], texts) -> bool:
    """True when one sentence uses the bare `name` ("Jack") and one of the entry's own names as two separate
    mentions ("Arthur ... Jack ..."): it names someone else. An apposition ("Mina, Min") or the name itself
    inside an own name does not count. Own names with a title are not read (a title says no more than a surname)."""
    nw = text.words(name)
    forms = set()
    for o in own:
        if merge._titles(o) or text.words(o) == nw:
            continue
        ow = text.words(o)
        if not ow or ow[:len(nw)] == nw or ow[-len(nw):] == nw:
            continue   # "Mina" inside "Mina Harker": the same person
        forms.add(o)
        first = o.split()[0]
        if len(o.split()) > 1 and first[:1].isupper() and len(first) > 2 and text.words(first) != nw:
            forms.add(first)
    hide = lambda x: re.sub(r"\b(Mr|Mrs|Ms|Messrs|Dr|St|Prof|Rev|Capt|Col|Gen|Lt|Sgt|Mme|Mlle)\.", r"\1", x)
    me = re.compile(rf"(?<![\w'’]){re.escape(name)}(?![\w'’])")
    for t in texts:
        for sentence in re.split(r"(?<=[.!?;])\s+", hide(t or "")):
            spans = [m.span() for m in me.finditer(sentence)]
            if not spans:
                continue
            for f in forms:
                for m in re.finditer(rf"(?<![\w'’]){re.escape(f)}(?![\w'’])", sentence):
                    if any(a <= m.start() < b for a, b in spans):
                        continue
                    gap = min(abs(m.start() - b) if m.start() >= b else abs(a - m.end()) for a, b in spans)
                    if gap > 3:
                        return True
    return False


MIN_SENTENCE_WORDS = 4   # a summary sentence or an event shorter than this is a heading or a label, not a claim

# A fact that reads as a description ("A tall man in black who welcomes guests") stays a fact even when the
# checker calls it a moment: an event is something that happens.
DESCRIPTIVE = re.compile(r"^(a|an|the)\b.*\b(who|whose|that|which)\b", re.IGNORECASE)

# A recap or summary is about the story, never about the text it was written from.
ABOUT_THE_TEXT = re.compile(r"\b(this|the) (passage|section|excerpt|chunk)\b", re.IGNORECASE)

HONORIFICS = merge.HONORIFICS

SYSTEM = """You keep a spoiler-free reader's companion for a novel, reading it one passage at a time.
Use ONLY the passage and the notes you are given. Never use outside knowledge of this book, its author or its sequels.
Describe things as a careful reader understands them at this point: no hindsight, no hints about what comes later.
Write in your own words; never copy phrases from the text. Only state what happened or is said; keep events in order."""

# The passage always comes first, so a second call over the same passage reuses the cached prefix.
PASSAGE = """Passage (paragraphs are numbered):

{passage}
"""

EXTRACT = """
{where}

{bridge}Story so far: {recap}

The section just before this passage: {previous}

Already in the companion (id: name): {known}

What the companion says about entities named in this passage (their ties are the relations it already has):
{context}

Entity types: {types}

Update the companion with what THIS passage adds. Report only new information.
- new: entities first named in this passage. Include {who}. "name" = the name exactly as THIS passage uses it, with no notes or descriptions added (not "Isla (thrall)"); never a name you know from elsewhere that the passage doesn't use. First check the companion: if the passage calls someone already there by another name (a first name, a title, a role such as "his uncle"), that is not new: report the name under names. One entity per individual: "Mr. and Mrs. Dursley" or "Lily and James Potter" are two entities. Be selective about people: report one only when the passage gives them a name of their own ("Mina", "Mr. Holmwood", "Uncle Vernon"), or, for someone it never names, only when they matter beyond the moment (they act, are described or tied to someone in a way that lasts). Never a kin or role word alone ("Father", "Mother", "Mama", "the boy", "a guard"): when the passage says "his father" or "Mother" and that relative is in the companion (see the ties above), it is that entity: use its id, and never add the word as a name. Someone's possessions, feelings, rooms, plans or fights are not entities ("Gabriel's sword", "Dior's fear"), and a known entity described another way ("Celene's brother", "the Lion") is that entity: use its id. "p" = paragraph where first named; "desc" = ONE sentence (under 30 words) that reads like the first line of a character sheet: who or what this is in the story as the passage shows it, its tie to the viewpoint character or to someone already known, its role or kind. Never its errands, plans, intentions or what it does in the scene. For someone named only in passing, say what the passage lets a reader know ("Someone close to Harker at home, whom he writes to and keeps notes for"), not a paraphrase of the sentence that names them; or "" if the passage shows nothing. A tie, rank, role, status or place goes in only if THIS passage says it, never from what you know of the book; "desc_p" = the paragraph that sentence relies on.
- updates: what this passage reveals about what an entity IS, for entities in the companion (use the id) or in your "new" list (use the name): identity or role, appearance, nature, abilities, beliefs, allegiances, ties to others, and changes in status (wounded, promoted, captured, turned, dead). Not what they do in a scene: actions and plot belong in events and the summary. Write a lasting fact ("Can boil a person's blood, a power from his father"), not a moment ("He boils Alba's blood"). Something a character says, is told or believes is reported as that ("Has been told his parents died in a crash"), not as fact, unless the text confirms it. ONE sentence under 30 words each, "p" = the paragraph where it is shown, at most {per_entity} per entity. If it overturns something the companion says, put that fact's [id] in "corrects".
- profiles: for EVERY new person, creature and group, however briefly it appears, and for each other entity this passage teaches something lasting about, a profile (a tie, rank, role, status or whereabouts may be stated ONLY when this passage or the companion's notes for that entity say it, even if you know it from the book: when the passage shows someone only in passing, name the connection the text actually shows and stop, "Someone Harker keeps notes for while travelling", not "Harker's fiancée"): the description a reader would want on a character sheet, of who or what it is as known so far. Identity and role, look, nature, abilities, and the ties that define it ("Harry's best friend", "the king's sister"). Only lasting changes in status count (orphaned, knighted, exiled, dead); never where it is or what it is doing at the moment, and never recent events ("now on the train", "has begun to trust X", "has just arrived"). Timeless present tense: "An orphaned farm boy raised by his uncle who discovers he can work magic; quick-tempered but loyal", not "Now on the road to the capital, he has begun to trust Mira". 1 to 3 sentences, under 70 words, rewritten in full from the companion's profile plus this passage. "id" = id or new name; "p" = the paragraph by which everything in it has been shown. At most {profiles}.
- names: a new name or title for an entity already in the companion.{relations}
- events: every development in THIS passage that changes the situation: a decision, an arrival or departure, a
  discovery, a confrontation, a death, a reveal, a promise, a change in someone's standing. One sentence each (under
  30 words), in order, saying who did what and what it changed, with "who" (ids or new names) and "p" = the paragraph
  where it happens. An event is something that happens, never a description of how someone looks or what they are.
  Up to {events}; leave out nothing that a reader catching up would need. Give each a "weight":
  "turn" for a turning point that changes the course of the story or a character's life: a revelation, a twist, a
  reversal, a realization, a death, a betrayal, a decision there is no going back from;
  "plot" for a development that moves the main story or changes what a character wants, knows or can do;
  "minor" for a small moment that colours the scene but changes nothing: a meal, a journey detail, small talk, a
  passing mood. Most events are "plot"; a passage has at most one or two turning points and may have none.
  Give each a "where": the place it happens as a short noun phrase in the book's own words, at most 8 words, with no
  preposition ("a carriage", "the Westenra drawing room", "the deck of the Demeter"), ONLY when the paragraphs it
  rests on state or clearly imply it. When the passage does not say where, or the event is a thought or a
  summary of days, leave "where" empty. Never use a place you know from elsewhere in the book or from memory.
- summary: {summary} complete sentences (each under 35 words) on what happens in {this}, in reading order,
  giving most room to what moves the story: what is revealed, decided, lost, gained or set in motion, and what that
  means for the people involved. Each item is a full sentence with a subject and a verb, never a heading, a label
  or a single word. Leave out scenery, meals and side remarks unless they bear on what follows, but never leave the
  summary empty: a quiet passage still gets a sentence or two on where the characters are and what they learn.
  Use names, not pronouns.
- recap: the story so far, updated to the end of this passage, for a reader coming back after a break: first the
  whole arc so far in a few sentences (earlier events compressed to their consequences, never dropped), then the
  recent stretch in more detail, ending with where things stand (who is where, what they are after, what is
  unresolved). Up to 10 sentences. Only what the story so far and this passage say. Write about the story, never
  about the text: no "this passage", "this section" or "the chapter".
Leave a list empty when there is nothing to add."""

VERIFY = """
Check each claim against the WHOLE passage, the story so far and the notes given with it. Most claims are right:
they were written from this passage. Give every claim a verdict with a one-line reason:
- supported: the passage (or, for the kinds below, the notes or earlier chapters) shows it. A paraphrase in other
  words, a detail spread over several paragraphs, or a plain reading of what the passage shows is supported; a
  claim is not unsupported because it is worded differently from the book or sums several sentences up.
- unsupported: you can point to the words that contradict it, or to the detail it adds that nothing given says:
  an invented detail, the wrong person, place, time or number, events in the wrong order, or a guess, rumour or a
  character's claim stated as fact. Name that detail in "because".
- unsure: you cannot tell from what you were given. Say what is missing in "because". Use it instead of guessing
  either way.
{bridge_note}"cited at paragraph N" is only where the claim says it is shown. Judge it on the whole passage; if what it says is
only shown after paragraph N, put it under later. Never reject a claim for where it is cited. Claims marked (recap)
or (summary) may also use the earlier chapters below and the story so far. Claims marked (profile) describe an entity
as a whole and may also use the "known" notes given with them. A (profile) claim that states a relationship, title,
rank, role, status or whereabouts that neither the passage nor its "known" notes state is unsupported, even if it is
likely or commonly known.
A (name) claim is unsupported unless the passage itself uses that name for that individual. It is also unsupported
when the passage uses that name for a relative or another person (a mother, husband, servant, someone the entity
speaks to).
A (setting) claim names the place where the event before it happens. It is supported when the passage states or
clearly implies that the event takes place there; it is unsupported when the passage puts the event elsewhere, says
nothing about where, or the place is only known from outside the passage.
- later: claims that are right but are only fully shown after the paragraph they cite. Give the id and the
  earliest paragraph by which everything in the claim has been shown.
- moments: ids of (fact) claims that are right but narrate one action in a scene ("He jumps onto the troll")
  instead of saying what the entity is, and of (relation) claims that narrate one action between the two ("Van
  Helsing, directs the staking of, Lucy") instead of a lasting tie. A description of look, manner, nature, role or
  standing is not a moment, even when it is first shown in a scene: leave those out of moments.
A (relation) claim states a lasting tie between those two: it is unsupported when the passage does not show that
tie between them (another pair, a guess, a tie the text only hints at stated as fact), or when the kind given is
wrong for it.

Story so far: {recap}

Earlier chapters:
{chapters}

Claims:
{claims}"""

DISAMBIGUATE = """A name has just been used in the passage below. Decide which entry of the companion it names.
Use only the passage and the entries.

Name: {name}

The passage around where the name is first used:
{context}

Entries in the companion:
{entries}

Answer with "choice":
- the letter of the entry this name belongs to, when the passage or the entry's ties, role or look show it;
- "both" when the entries listed are one and the same individual and this name is that individual;
- "none" when the name is someone else, a person not listed.
A shared first name or surname is not enough by itself. When the passage does not tell you, answer "none"."""

REPHRASE = """These sentences copy too much wording from the book. Rewrite each one in plain, different words,
keeping exactly the same meaning and length.

{items}"""


def clean_name(raw) -> str:
    """A name without the notes models like to add: "Isla (thrall)" → "Isla"."""
    name = " ".join(str(raw or "").split())
    bare = " ".join(re.sub(r"\s*\([^)]*\)", " ", name).split())
    return bare or name.strip("() ")


_POSSESSIVE = re.compile(r"^(?P<owner>.+?)['’]s\s+(?P<rest>.+)$")
_PARTICLES = {"de", "du", "des", "la", "le", "van", "von", "der", "di", "da", "of", "á", "a", "y", "el"}
_PREPOSITIONS = {"of", "at", "in", "on", "from", "to", "by", "with", "near", "for", "under", "over", "beyond"}


def _trailing_name(phrase: str) -> str:
    """The proper name a descriptive phrase ends with: "sister Celene" → "Celene",
    "bedchamber, White Rabbit" → "White Rabbit", "straight razor" → "". A place after a
    preposition ("baron of León", "room at Aveléne") is not the entry's name, and neither is
    one of several people ("Saoirse and Bellamy")."""
    words = phrase.replace(",", " , ").split()
    if "and" in words or "&" in words:
        return ""
    i = len(words)
    while i > 0 and (words[i - 1][:1].isupper() or (words[i - 1] in _PARTICLES and i < len(words))):
        i -= 1
    while i < len(words) and words[i] in _PARTICLES:
        i += 1
    if 0 < i < len(words) and words[i - 1] in _PREPOSITIONS:
        return ""
    return " ".join(words[i:])


def _described(outer: str) -> bool:
    """Is this a description or title rather than a name? ("Gabriel's friend", "Chevalier of the
    Golden Host", "the old priest")"""
    outer = outer.strip()
    first = merge._plain(outer.split()[0].casefold()) if outer else ""
    return bool(_POSSESSIVE.match(outer)) or outer[:1].islower() or " of " in f" {outer} " or first in HONORIFICS or first == "the"


def split_couple(name: str) -> list[str] | None:
    """Two people named together, as two names: "Lily and James Potter" → Lily Potter, James Potter;
    "Mr. and Mrs. Dursley" → Mr. Dursley, Mrs. Dursley; "Fred and George" → Fred, George."""
    m = re.fullmatch(r"(?P<a>[^,]+?)\s+(?:and|&)\s+(?P<b>[^,]+)", name)
    if not m or _POSSESSIVE.search(name):
        return None
    a, b = m["a"].split(), m["b"].split()
    if not (a[0][:1].isupper() and b[0][:1].isupper()):
        return None
    if len(a) == 1 and len(b) >= 2:
        # The second name carries the shared surname: "Lily and James Potter", "Mr. and Mrs. Dursley".
        return [" ".join([a[0], *b[1:]]), " ".join(b)]
    return [" ".join(a), " ".join(b)]


def triage_name(raw, etype: str | None, known) -> tuple[str, str]:
    """What a proposed entity name really is. Models propose descriptions as names ("Gabriel's
    straight razor"), wrap a known entity in a description ("Celene's brother Gabriel") or bury the
    real name in a note ("Chevalier of the Golden Host (Gabriel)").

    A possessive description of a person ("Gabriel's grandfather") is kept: it is how the book
    refers to someone not yet named. One of a thing ("Gabriel's fear", "Gabriel's cell") is not an
    entity. known(name) → entity id or None. Returns ("known", id), ("name", name) or ("drop", reason).
    """
    name = " ".join(str(raw or "").split())
    m = re.fullmatch(r"(?P<outer>.+?)\s*\((?P<inner>[^)]*)\)", name)
    inner = m["inner"].strip() if m else ""
    if m and inner[:1].isupper() and bare_kin_word(m["outer"]) and not bare_kin_word(inner):
        # "Mama (Auriél)", "the boy (Harry)": a kin or generic word with the name in a note is that name.
        eid = known(inner)
        return ("known", eid) if eid else ("name", inner)
    if m and m["inner"].strip() and _described(m["outer"]):
        # "Chevalier of the Golden Host (Gabriel)": a title or description, then who it is. A name
        # with a note ("Lashaame (High Inquisitrix)") stays that name: the note may be a shared title.
        eid = known(m["inner"].strip())
        if eid:
            return "known", eid
    name = clean_name(name)
    m = _POSSESSIVE.match(name)
    if m:
        rest = m["rest"]
        tail = _trailing_name(rest)
        if tail and tail != rest:
            eid = known(tail)
            return ("known", eid) if eid else ("name", tail)
        if rest[:1].islower() and etype not in ("person", "group"):
            return "drop", "description, not a name"
    return "name", name


def _obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "required": required, "properties": props}


_INT = {"type": "integer"}
_STR = {"type": "string"}
_ARR = lambda item: {"type": "array", "items": item}  # noqa: E731


def extract_schema(relations: bool) -> dict:
    props = {
        "new": _ARR(_obj({"name": _STR, "type": {"enum": list(TYPES)}, "p": _INT, "desc": _STR, "desc_p": _INT},
                         ["name", "type", "p", "desc", "desc_p"])),
        "updates": _ARR(_obj({"id": _STR, "p": _INT, "desc": _STR, "corrects": _STR}, ["id", "p", "desc"])),
        "profiles": _ARR(_obj({"id": _STR, "p": _INT, "text": _STR}, ["id", "p", "text"])),
        "names": _ARR(_obj({"id": _STR, "name": _STR, "p": _INT}, ["id", "name", "p"])),
        "events": _ARR(_obj({"p": _INT, "text": _STR, "who": _ARR(_STR), "weight": {"enum": ["turn", "plot", "minor"]}, "where": _STR},
                            ["p", "text", "who", "weight", "where"])),
        "summary": _ARR(_STR),
        "recap": _STR,
    }
    if relations:
        props["relations"] = _ARR(_obj({"a": _STR, "label": _STR, "b": _STR, "p": _INT, "kind": {"enum": list(RELATION_KINDS)}},
                                       ["a", "label", "b", "p", "kind"]))
    return _obj(props, list(props))


EXTRACT_SCHEMA = extract_schema(True)
VERIFY_SCHEMA = _obj({"verdicts": _ARR(_obj({"id": _STR, "verdict": {"enum": ["supported", "unsupported", "unsure"]},
                                             "because": _STR}, ["id", "verdict", "because"])),
                      "later": _ARR(_obj({"id": _STR, "p": _INT}, ["id", "p"])),
                      "moments": _ARR(_STR)}, ["verdicts", "later", "moments"])
EARLIER_CHAPTERS = 9000   # characters of earlier chapter recaps shown to the fact-check
REPHRASE_SCHEMA = _obj({"items": _ARR(_obj({"id": _STR, "text": _STR}, ["id", "text"]))}, ["items"])


@dataclass
class Options:
    chapters: list[int] | None = None    # 1-based table-of-contents entries; None = whole book
    chunk_words: int = 2500
    chunk_mode: str = "words"            # words: parts of about chunk_words | chapter: one part per chapter, up to max_part_words
    max_part_words: int = MAX_PART_WORDS
    depth: str = "standard"              # light | standard | deep
    events: bool = True
    verify: bool = True
    index_id: str | None = None
    series_id: str | None = None
    book_key: str | None = None
    license: str = "CC0-1.0"
    prior: list = field(default_factory=list)   # index documents of earlier books in the series, in order
    check_llm: object = None    # model for the fact-check; None = the extraction model
    whole_story: bool = False   # the chosen chapters are all of the story (only front/back matter skipped)
    distinct: set = field(default_factory=set)   # frozenset({id, id}) pairs a person ruled "not the same"
    book_kind: str | None = None   # fiction | non-fiction | self-help; None = infer (bookkind.infer)
    previous: dict | None = None   # the version of this edition being replaced: its ids are kept (stableids.py)


class _CutOff(Exception):
    """The extraction reply was empty or cut off at the backend's output limit."""


@dataclass
class Chunk:
    chapter: int      # 0-based chapter index, -1 for front matter
    start: int        # first block seq
    end: int          # last block seq (inclusive)
    whole: bool = False                       # the part is a complete chapter (chapter mode)
    bridge: tuple[int, int] | None = None     # blocks of the previous part shown as context only (chapter mode)

    @property
    def key(self) -> str:
        return f"{self.start}-{self.end}"


@dataclass
class Candidate:
    """A claim proposed by the model, normalized and waiting for checks."""
    kind: str                     # facet | relation | event
    cid: str
    text: str
    from_seq: int
    evidence: list[int]
    data: dict = field(default_factory=dict)


_LIGATURES = str.maketrans({"æ": "ae", "œ": "oe", "ß": "ss", "ø": "o", "đ": "d", "ł": "l", "þ": "th", "ð": "d"})


def slug(name: str) -> str:
    """ASCII id fragment (ids must match [a-z0-9._-]): transliterate Latin, hash anything else."""
    parts = []
    for w in text.words(name)[:6]:
        ascii_w = "".join(c for c in unicodedata.normalize("NFKD", w.translate(_LIGATURES))
                          if c.isascii() and c.isalnum())
        parts.append(ascii_w or "u" + hashlib.sha256(w.encode()).hexdigest()[:6])
    return "-".join(parts) or "entity"



_POSS = re.compile(r"['’]s?\b|['’]$")
_ARTICLES = {"the", "a", "an"}


def _tokens(name: str) -> tuple[tuple[str, ...], list[bool]]:
    """A place name or a setting as words and, for each, whether it was written with a capital. Only a leading
    article, a possessive ending and a bracketed note go: "Old Hall", "Queen's Hall" and "King's Cross" keep
    their first word, since a title stripped off would let "the hall" land on "Old Hall"."""
    toks = [(w, t[:1].isupper()) for t in merge._NOTE.sub(" ", name).split() for w in text.words(_POSS.sub("", t))]
    while toks and toks[0][0] in _ARTICLES:
        toks.pop(0)
    return tuple(w for w, _ in toks), [c for _, c in toks]


def _same(a: tuple[str, ...], b: tuple[str, ...], scaps: list[bool], loose: bool) -> bool:
    """Equal word for word. Plural and singular count as one only for a lowercase word of the setting in a
    place name of several words ("the docks" / "Red Dock"), never for a proper name: "Mars" is not "mar"."""
    return len(a) == len(b) and all(x == y or (loose and not c and merge._stem(x) == merge._stem(y))
                                    for x, y, c in zip(a, b, scaps))


def _hits(pw: tuple[str, ...], sw: tuple[str, ...], caps: list[bool]) -> list[int]:
    """Where in the setting the place's words stand."""
    n = len(pw)
    return [i for i in range(len(sw) - n + 1) if n and _same(pw, sw[i:i + n], caps[i:i + n], len(pw) > 1)]


def match_place(setting: str, places, others=()) -> str | None:
    """The one place a setting names, or None. `places` is [(entity id, names)] already limited to what the
    book had revealed; `others` the names of the revealed entities that are not places. Ranked: the same name
    (leading article off, any name or alias); the setting holding a place's name as whole words ("the great
    hall of Castle Dracula", "the Golden Krone Hotel", "the Demeter's deck"; a one-word name only when written
    with a capital, so "the hall" never lands on "Hall of Mirrors"); a longer place name holding the whole
    setting (two words or more). The longest match wins, and two places equally good link none: never guess.
    A name found inside the setting does not link when that is only the tail of something else: a longer name
    of another entity holds it, or a capitalised word stands right before it ("House Ceres" is not the place
    Ceres). Titles are not stripped: "the hall" is not "Old Hall"."""
    sw, caps = _tokens(setting)
    if not sw:
        return None
    big = []
    for n in others:
        ow, _ = _tokens(n)
        if len(ow) > 1 and [i for i in range(len(sw) - len(ow) + 1) if ow == sw[i:i + len(ow)]]:
            big.append(ow)

    def free(pw: tuple[str, ...]) -> bool:
        """Some hit that is neither inside another entity's longer name nor right after a capitalised word."""
        for i in _hits(pw, sw, caps):
            if len(pw) == 1 and not caps[i]:
                continue
            if any(j <= i and i + len(pw) <= j + len(o) and len(o) > len(pw)
                   for o in big for j in range(len(sw) - len(o) + 1) if sw[j:j + len(o)] == o):
                continue
            if i > 0 and caps[i - 1]:
                continue
            return True
        return False
    best: dict[str, tuple[int, int]] = {}
    for eid, names in places:
        for name in names:
            pw, _ = _tokens(name)
            if not pw:
                continue
            if _same(pw, sw, caps, len(pw) > 1):
                score = (3, len(pw))
            elif free(pw):
                score = (2, len(pw))
            elif len(sw) > 1 and any(_same(pw[j:j + len(sw)], sw, caps, True) for j in range(len(pw) - len(sw) + 1)):
                score = (1, len(sw))
            else:
                continue
            if score > best.get(eid, (0, 0)):
                best[eid] = score
    if not best:
        return None
    top = max(best.values())
    hits = [e for e, v in best.items() if v == top]
    return hits[0] if len(hits) == 1 else None


def relink(index: dict) -> dict:
    """Write `setting.place` on an existing index's events by the same rule extraction uses, from the
    events' `setting.text`, among places revealed at or before each event (the place's own `from` and the
    matching name's `from`, by anchor ordinal). A link that no longer holds is removed. Returns counts."""
    ords = {a["id"]: i for i, a in enumerate(index.get("anchors", []))}
    top = len(ords) + 1
    ents = [(e["id"], e["type"] == "place", e["from"], [(n["value"], n["from"]) for n in e.get("names", [])])
            for e in index.get("entities", [])]
    counts = {"events": len(index.get("events", [])), "settings": 0, "linked before": 0, "linked": 0, "new": 0, "changed": 0, "removed": 0}
    for ev in index.get("events", []):
        st = ev.get("setting")
        if not st:
            continue
        counts["settings"] += 1
        at = ords.get(ev["from"], top)
        had = st.get("place")
        counts["linked before"] += bool(had)
        seen = [(eid, pl, [v for v, f in names if ords.get(f, top) <= at]) for eid, pl, ef, names in ents
                if ords.get(ef, top) <= at]
        place = match_place(st["text"], [(e, n) for e, pl, n in seen if pl], [x for e, pl, n in seen if not pl for x in n])
        if place:
            st["place"] = place
            counts["linked"] += 1
            counts["new"] += not had
            counts["changed"] += bool(had) and had != place
        elif had:
            del st["place"]
            counts["removed"] += 1
    return counts


class Generator:
    def __init__(self, book: Book, llm: LLM, opts: Options, epub_path: str | Path,
                 log: Callable[[str], None] = print) -> None:
        self.book, self.llm, self.opts, self.log = book, llm, opts, log
        self.epub_path = Path(epub_path)
        self.key = opts.book_key or slug(book.title) or "book"
        # Run() may replace this with a model-assisted inference; direct users get the model-free one.
        self.kind = (bookkind.Inference(opts.book_kind, "chosen", "chosen by the person building the index")
                     if opts.book_kind else bookkind.infer(book))
        self.book_shingles = text.shingles([w for b in book.blocks for w in b.words], MAX_COPY)
        self._eligible = self._eligible_blocks()
        self._use_seqs: set[int] | None = None       # blocks that may hold a name's first use
        self._word_seqs: dict[str, list[int]] | None = None
        self._first_use: dict[tuple, int | None] = {}
        self._prior_names: dict[str, set[str]] | None = None
        self._own_first: dict[tuple, int | None] = {}
        self._had_names: set[tuple[str, str]] = set()

        self.anchors: dict[int, str] = {}          # seq → anchor id
        self.seq_of: dict[str, int] = {}           # anchor id → seq
        self.entities: dict[str, dict] = {}        # id → index-format entity
        self.entity_from: dict[str, int] = {}      # id → seq of first name
        self.relations: list[dict] = []
        self.events: list[dict] = []
        self.recaps: list[dict] = []
        self.item_seq: dict[str, int] = {}         # facet/relation id → from seq
        self.item_kind: dict[str, str] = {}        # facet/relation id → kind
        self.done: list[str] = []                  # processed chunk keys
        self.on_phase: Callable[[str], None] = lambda phase: None
        self.added: list[dict] = []                # items committed by the current chunk, for live UIs
        self.rejected: list[dict] = []             # claims the fact-check turned down (capped), for review
        self.unsure: list[dict] = []               # claims it kept without being able to confirm (capped)
        self.recap_text = ""
        self.summary_text = ""                     # the previous chunk's summary, for continuity
        self.counters: Counter = Counter()
        self.stats: Counter = Counter()
        self._asked = 0                            # disambiguation calls made in the current chunk
        self._redirect: dict[str, str] = {}        # ids folded into another entity during the current chunk
        self.created = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        # What earlier books in the series established. Used for matching, context and cross-book
        # corrections; an entity enters THIS book's index only once this book mentions it.
        self.prior: dict[str, dict] = {}           # id → {"type", "names", "facets": [{"id", "text"}]}
        self.prior_items: dict[str, str] = {}      # facet/relation id → kind
        self.prior_relations: list[dict] = []      # earlier books' ties, for matching kin descriptions
        self._load_prior(opts.prior)

    def _load_prior(self, indexes: list[dict]) -> None:
        replaced: set[str] = set()
        for ix in indexes:
            for e in ix.get("entities", []):
                p = self.prior.setdefault(e["id"], {"type": e["type"], "names": [], "facets": []})
                for n in e.get("names", []):
                    if n["value"] not in p["names"]:
                        p["names"].append(n["value"])
                for f in e.get("facets", []):
                    p["facets"].append({"id": f["id"], "text": f["text"], **({"kind": f["kind"]} if f.get("kind") else {})})
                    self.prior_items[f["id"]] = "facet"
                    replaced.update(f.get("replaces", []))
            for r in ix.get("relations", []):
                self.prior_items[r["id"]] = "relation"
                self.prior_relations.append({k: r[k] for k in ("id", "src", "dst", "label") if k in r} | (
                    {"replaces": r["replaces"]} if r.get("replaces") else {}))
                replaced.update(r.get("replaces", []))
            story = [rc for rc in ix.get("recaps", []) if rc.get("scope", "story") == "story"]
            if story:
                self.recap_text = story[-1]["text"]   # the story so far, as the last book left it
        for p in self.prior.values():
            p["facets"] = [f for f in p["facets"] if f["id"] not in replaced]
        self.prior = {k: v for k, v in self.prior.items() if v["names"]}

    # ---- anchors ---------------------------------------------------------------------------

    def _eligible_blocks(self) -> list[int]:
        """Seqs usable as anchors: at least 6 words and a fingerprint unique in this edition."""
        counts = Counter(b.fingerprint for b in self.book.blocks)
        return [b.seq for b in self.book.blocks
                if len(b.words) >= text.MIN_ANCHOR_WORDS and counts[b.fingerprint] == 1]

    def snap_forward(self, seq: int) -> int | None:
        i = bisect_left(self._eligible, seq)
        return self._eligible[i] if i < len(self._eligible) else None

    def snap_back(self, seq: int) -> int | None:
        i = bisect_right(self._eligible, seq)
        return self._eligible[i - 1] if i else None

    def chapter_of(self, seq: int) -> int:
        idx = -1
        for i, c in enumerate(self.book.chapters):
            if c.start <= seq:
                idx = i
            else:
                break
        return idx

    def anchor(self, seq: int) -> str:
        if seq not in self.anchors:
            ch = self.chapter_of(seq)
            if ch < 0:
                self.anchors[seq] = f"front.para{seq:02d}"
            else:
                self.anchors[seq] = f"toc{ch + 1:02d}.para{seq - self.book.chapters[ch].start:02d}"
            self.seq_of[self.anchors[seq]] = seq
        return self.anchors[seq]

    # ---- chunking --------------------------------------------------------------------------

    def chunks(self) -> list[Chunk]:
        chapters = self.book.chapters
        bounds: list[tuple[int, int, int]] = []    # (chapter idx, start, end)
        if not chapters:
            bounds.append((-1, 0, len(self.book.blocks) - 1))
        else:
            if chapters[0].start > 0 and self.opts.chapters is None:
                bounds.append((-1, 0, chapters[0].start - 1))
            for i, c in enumerate(chapters):
                if self.opts.chapters is not None and (i + 1) not in self.opts.chapters:
                    continue
                end = chapters[i + 1].start - 1 if i + 1 < len(chapters) else len(self.book.blocks) - 1
                bounds.append((i, c.start, end))
        out: list[Chunk] = []
        for ch, start, end in bounds:
            if self.opts.chunk_mode == "chapter":
                out += self._chapter_parts(ch, start, end)
                continue
            cur, words = start, 0
            for seq in range(start, end + 1):
                n = len(self.book.blocks[seq].words)
                if words and words + n > self.opts.chunk_words:
                    out.append(Chunk(ch, cur, seq - 1))
                    cur, words = seq, 0
                words += n
            out.append(Chunk(ch, cur, end))
        out = [c for c in out if sum(len(self.book.blocks[s].words) for s in range(c.start, c.end + 1)) >= 30]
        if self.opts.chunk_mode == "chapter":
            for prev, c in zip(out, out[1:]):
                if prev.end + 1 == c.start and prev.chapter >= 0:
                    c.bridge = (max(prev.start, prev.end - 1), prev.end)
        return out

    def _chapter_parts(self, ch: int, start: int, end: int) -> list[Chunk]:
        """One part for the whole chapter; a chapter over the cap is cut at a scene break in the last 40% of
        the words so far, else at the paragraph where the cap is reached."""
        blocks, cap = self.book.blocks, max(1, self.opts.max_part_words)
        if sum(len(blocks[s].words) for s in range(start, end + 1)) <= cap:
            return [Chunk(ch, start, end, whole=ch >= 0)]
        parts, cur, words = [], start, 0
        for seq in range(start, end + 1):
            n = len(blocks[seq].words)
            if words and words + n > cap:
                cut, acc = seq, 0
                for q in range(cur, seq):
                    # a break block starts the next part, once 60% of the words so far are behind it
                    if q > cur and acc >= 0.6 * words and is_scene_break(blocks[q].raw, len(blocks[q].words)):
                        cut = q
                    acc += len(blocks[q].words)
                parts.append(Chunk(ch, cur, cut - 1))
                cur = cut
                words = sum(len(blocks[q].words) for q in range(cut, seq))
            words += n
        parts.append(Chunk(ch, cur, end))
        return parts

    # ---- entity matching -------------------------------------------------------------------

    @staticmethod
    def _core(name: str) -> tuple[str, ...]:
        return merge.core(name)

    def _names(self, eid: str) -> list[str]:
        local = [n["value"] for n in self.entities[eid]["names"]] if eid in self.entities else []
        return local + [n for n in self.prior.get(eid, {}).get("names", []) if n not in local]

    def _ids(self) -> list[str]:
        """Every known entity: earlier books' first, then this book's."""
        return list(dict.fromkeys([*self.prior, *self.entities]))

    def _type(self, eid: str) -> str:
        return self.entities[eid]["type"] if eid in self.entities else self.prior[eid]["type"]

    def _localize(self, eid: str, seq: int) -> str | None:
        """Bring an entity from an earlier book into this book's index at its first mention here."""
        if eid in self.entities:
            return eid
        snapped = self.snap_forward(seq)
        if snapped is None:
            return None
        p = self.prior[eid]
        self.entities[eid] = {"id": eid, "type": p["type"], "from": self.anchor(snapped),
                              "names": [{"value": p["names"][0], "kind": "primary", "from": self.anchor(snapped)}],
                              "facets": []}
        self.entity_from[eid] = snapped
        self.stats["returning entities"] += 1
        return eid

    def match_known(self, name: str, etype: str | None = None) -> str | None:
        """Find an existing entity for a name. In order, first unique answer wins:
        1. the same name (ignoring titles, plural and word order), unless the titles say otherwise;
        2. for things, a known name of two or more words found whole inside this one;
        3. for people: a first name or fuller form ("Dior" / "Dior LaChance"); then a surname that one
           known person goes by ("Snape" or "Professor Snape" for "Severus Snape", "Hagrid" for
           "Rubeus Hagrid"), unless several people share it as a family name."""
        core = self._core(name)
        if not core:
            return None
        ids = self._ids()
        same = [eid for eid in ids if any((self._core(n) == core or merge.same_words(self._core(n), core))
                                          and merge.compatible(name, n) for n in self._names(eid))]
        if len(same) == 1:
            return same[0]
        if len(same) > 1:
            typed = [eid for eid in same if self._type(eid) == etype]
            return typed[0] if len(typed) == 1 else same[0]
        if etype not in (None, "person"):
            for eid in ids:
                if self._type(eid) != etype:
                    continue
                for n in self._names(eid):
                    k = self._core(n)
                    if len(k) >= 2 and any(core[i:i + len(k)] == k for i in range(len(core) - len(k) + 1)):
                        return eid
            return None
        people = [eid for eid in ids if self._type(eid) == "person"]
        family = merge.family_names([{"entities": [{"id": x, "type": "person", "names": [{"value": n} for n in self._names(x)]}
                                                   for x in people]}])
        if len(core) == 1:
            hits = [eid for eid in people if any(self._core(n)[-1:] == core and len(self._core(n)) > 1 and merge.compatible(name, n)
                                                 for n in self._names(eid))]
            if len(hits) == 1 and core[0] not in family:
                return hits[0]
        # A fuller or shorter form of one known person's name ("Dior" / "Dior LaChance").
        hits = [eid for eid in people if any(merge.compatible(name, n) and not merge.titled_surname(name, n)
                                             and merge.extends(name, n) for n in self._names(eid))]
        if len(hits) == 1:
            return hits[0]
        if hits:
            return None
        # A full name for someone known so far only by surname ("Professor Snape", "Hagrid").
        if len(core) > 1 and core[-1] not in family:
            hits = [eid for eid in people if any(self._core(n) == core[-1:] and merge.compatible(name, n)
                                                 for n in self._names(eid))]
            if len(hits) == 1:
                return hits[0]
        return None

    # ---- kin descriptions ("Gabriel's sister") -----------------------------------------------

    def _all_relations(self) -> list[dict]:
        """This book's ties and the earlier books' (a book-two "Darrow's mother" is the mother book one named)."""
        return [*self.prior_relations, *self.relations]

    def _sex(self, eid: str) -> str | None:
        return sex_of(self._names(eid), self._all_relations(), eid)

    def _named(self, eid: str) -> bool:
        """The entity has a name of its own, not only descriptions and kin words."""
        return any(not is_description(n) and not bare_kin_word(n) for n in self._names(eid))

    def kin_ties(self, owner: str, parsed: dict) -> list[tuple[str, dict]]:
        """The named people the companion already ties to `owner` as the kin word says (`kin_ties`)."""
        return kin_ties(self._all_relations(), owner, parsed, self._sex, lambda x: x in self._ids() and self._named(x))

    def kin_relatives(self, owner: str, parsed: dict) -> list[str]:
        return list(dict.fromkeys(x for x, _ in self.kin_ties(owner, parsed)))

    def kin_match(self, name: str, known=None) -> tuple[str, list[str]]:
        """What a possessive kin description ("Gabriel's sister") stands for: ("none", []) when it is not one,
        ("no owner", []) when its owner is not known at all, ("unknown", []) when the owner is known (named or not) and
        no tie fits, else ("one", [id]) or ("several", ids). `known(name)` finds the owner (default `match_known`)."""
        kd = kin_description(name)
        if not kd:
            return "none", []
        owner = known(kd[0]) if known else self.match_known(kd[0], "person")
        if not owner:
            return "no owner", []
        if not self._named(owner):
            return "unknown", []   # "the innkeeper's wife": the owner is a known description; it needs a part like any
        hits = self.kin_relatives(owner, kd[1])
        return ("one" if len(hits) == 1 else "several" if hits else "unknown"), hits

    def _fold_kin_descriptions(self) -> None:
        """A tie that makes a named person "<X>'s <kin>" settles an earlier description entity ("Gabriel's sister")
        as that person: the named entity is folded into the description (which keeps its id, so no id ever carries
        a name the reader has not reached) when
        - exactly one description of this kind exists for X and exactly one named person fits (`kin_ties`);
        - the named person is this book's own, not an earlier book's (those files are not rewritten);
        - the tie that identifies them was revealed at or before the named person's own first appearance, so no
          position shows both names without the tie (a tie stated chapters later is a twist, not a fold);
        - `_may_merge` allows it and the text does not keep the identity back (`hidden_identity`).
        Names and facets keep their own `from`, so the description shows from where it was first used and the
        name from where the book gives it."""
        groups: dict[tuple, list[tuple[str, dict]]] = {}
        for eid, e in list(self.entities.items()):
            if e["type"] != "person" or eid in self.prior or self._named(eid):
                continue
            for n in self._names(eid):
                if (kd := kin_description(n)) and (owner := self.match_known(kd[0], "person")) and self._named(owner):
                    groups.setdefault((owner, kd[1]["role"], _gender(kd[1]["word"]), identity_modifiers(kd[1]["modifiers"])),
                                      []).append((eid, kd[1]))
                    break
        for (owner, *_), found in groups.items():
            if len(found) != 1:
                continue
            desc, parsed = found[0]
            ties = [(x, r) for x, r in self.kin_ties(owner, parsed) if x != desc]
            fits = list(dict.fromkeys(x for x, _ in ties))
            if len(fits) != 1 or fits[0] not in self.entities or fits[0] in self.prior:
                continue
            named = fits[0]
            first = min((self.item_seq.get(r["id"], 1 << 30) for x, r in ties), default=1 << 30)
            if first > self.entity_from.get(named, -1):
                continue   # the tie came after the person did: showing both names would give the twist away
            if not self._may_merge([named, desc]) or hidden_identity(
                    [f["text"] for f in self.entities[desc]["facets"]], self.events, desc, named):
                continue
            self._merge_entities(desc, named)
            self.stats["merged: kin description into the named relative"] += 1

    def _guard_names(self) -> None:
        """The last line of defence, after every part, whichever path wrote a name (a new entity, an added
        name, a merge or fold inside the run, an index resumed from an older run): a name anchored before the
        book first uses it moves forward to that first use when it lies inside the text indexed so far, else
        it goes. An earlier book's name for the entity is exempt. The entity's `from` stays its earliest name,
        and its facets, ties and events never come before it; an entity left with no name goes with what it
        alone held up (its ties; its place in events)."""
        for eid, e in list(self.entities.items()):
            kept, changed = [], False
            for n in e["names"]:
                s = self.seq_of.get(n["from"])
                had = (eid, n["value"].casefold()) in self._had_names
                to = s if s is None else self.name_seq(n["value"], s, eid, new=not had)
                if to is not None and to != s:
                    snapped = self.snap_forward(to)
                    if snapped is not None:
                        n["from"] = self.anchor(snapped)
                        self.stats[NAME_MOVED] += 1
                    to = snapped
                if to is None:
                    self.stats[NAME_LATER] += 1
                    changed = True
                    continue
                changed = changed or to != s
                kept.append(n)
            if not changed:
                continue
            if not kept:
                self._drop_entity(eid)
                continue
            e["names"] = kept
            first = min(self.seq_of[n["from"]] for n in kept)
            e["from"], self.entity_from[eid] = self.anchor(first), first
            self._not_before(eid, first)

    def _not_before(self, eid: str, first: int) -> None:
        """Move what belongs to an entity, or names it, forward to the entity's `from` (later only)."""
        a = self.anchor(first)
        def move(item: dict) -> None:
            if self.seq_of.get(item["from"], first) < first:
                item["from"] = a
                if item.get("id") in self.item_seq:
                    self.item_seq[item["id"]] = first
        for f in self.entities[eid]["facets"]:
            move(f)
        for r in self.relations:
            if eid in (r["src"], r["dst"]):
                move(r)
        for ev in self.events:
            if eid in ev["entities"] or (ev.get("setting") or {}).get("place") == eid:
                move(ev)

    def _drop_entity(self, eid: str) -> None:
        """Take an entity out of the run: its ties go, events and settings stop naming it."""
        self.entities.pop(eid, None)
        self.entity_from.pop(eid, None)
        gone = {r["id"] for r in self.relations if eid in (r["src"], r["dst"])}
        self.relations[:] = [r for r in self.relations if r["id"] not in gone]
        for r in self.relations:
            if set(r.get("replaces", [])) & gone:
                r["replaces"] = [x for x in r["replaces"] if x not in gone]
                if not r["replaces"]:
                    del r["replaces"]
        for ev in self.events:
            if eid in ev["entities"]:
                ev["entities"] = [x for x in ev["entities"] if x != eid]
            if (ev.get("setting") or {}).get("place") == eid:
                ev["setting"] = {k: v for k, v in ev["setting"].items() if k != "place"}

    # ---- names that fit more than one entity -----------------------------------------------

    def _family(self) -> set[str]:
        people = [eid for eid in self._ids() if self._type(eid) == "person"]
        return merge.family_names([{"entities": [{"id": x, "type": "person", "names": [{"value": n} for n in self._names(x)]}
                                                 for x in people]}])

    def ambiguous(self, name: str, etype: str | None = None) -> tuple[list[str], bool]:
        """The people a name could be when two or more fit: (ids, same_name). Same-name hits share
        a whole name; the others are first names, fuller forms and surnames (a bare or titled surname
        for each known person whose name ends with it, unless it is a family name). Empty when at
        most one fits: match_known covers that."""
        core = self._core(name)
        if etype not in (None, "person") or not core or merge.POSSESSIVE.search(name):
            return [], False
        people = [eid for eid in self._ids() if self._type(eid) == "person"]
        same = [eid for eid in people if any((self._core(n) == core or merge.same_words(self._core(n), core))
                                             and merge.compatible(name, n) for n in self._names(eid))]
        if same:
            return (same, True) if len(same) > 1 else ([], False)
        family = self._family()
        hits: list[str] = []
        if len(core) == 1 and core[0] not in family:
            hits += [eid for eid in people if any(self._core(n)[-1:] == core and len(self._core(n)) > 1
                                                  and merge.compatible(name, n) for n in self._names(eid))]
        hits += [eid for eid in people if any(merge.compatible(name, n) and not merge.titled_surname(name, n)
                                              and merge.extends(name, n) for n in self._names(eid))]
        if len(core) > 1 and core[-1] not in family:
            hits += [eid for eid in people if any(self._core(n) == core[-1:] and merge.compatible(name, n)
                                                  for n in self._names(eid))]
        hits = list(dict.fromkeys(hits))
        return (hits, False) if len(hits) > 1 else ([], False)

    def first_name_candidates(self, name: str, chunk: Chunk) -> list[str]:
        """People in the chunk known only by a title and surname ("Mr. Holmwood") who a new first name
        ("Arthur") might be, when nobody known has that first name yet."""
        core = self._core(name)
        if len(core) != 1 or merge._titles(name) or merge.POSSESSIVE.search(name) or not name[:1].isupper():
            return []
        people = [eid for eid in self._ids() if self._type(eid) == "person"]
        if any(self._core(n)[:1] == core for eid in people for n in self._names(eid)):
            return []
        titled = [eid for eid in self.mentioned(chunk) if eid in people
                  and all(merge._titles(n) and len(self._core(n)) == 1 for n in self._names(eid))]
        return titled[:MAX_DISAMBIGUATE]

    def _linked(self, a: str, b: str) -> bool:
        return any({r["src"], r["dst"]} == {a, b} for r in self.relations)

    def _all_match(self, ids: list[str]) -> bool:
        """Every one of these entities goes by a name that fits every other (not titles of the other sex)."""
        return all(merge.same_names(self._names(a), self._names(b))
                   for n, a in enumerate(ids) for b in ids[n + 1:])

    def _full_names(self, eid: str, bridge: str | None) -> list[tuple[str, ...]]:
        out = []
        for n in self._names(eid):
            c = self._core(n)
            if len(c) >= 2 and merge.proper_name(n) and not (bridge and c == self._core(bridge)):
                out.append(c)
        return out

    def _may_merge(self, ids: list[str], bridge: str | None = None) -> bool:
        """No reason against folding these into one: at most one comes from an earlier book (their files
        are not rewritten), nobody ruled any two different, no relation ties two together, and no
        titles say two of them are different sexes."""
        if sum(1 for i in ids if i in self.prior) > 1:
            return False
        for n, a in enumerate(ids):
            for b in ids[n + 1:]:
                if frozenset((a, b)) in self.opts.distinct or self._linked(a, b):
                    return False
                if not all(merge.compatible(x, y) for x in self._names(a) for y in self._names(b)):
                    return False
                # Two people who each carry a full name with a different surname are two people
                # ("Arthur Holmwood", "Quincey P. Morris"), unless that name is the bridge itself.
                if any(x[-1] != y[-1] for x in self._full_names(a, bridge) for y in self._full_names(b, bridge)):
                    return False
        return True

    def _pick_keep(self, ids: list[str]) -> str:
        """The entity introduced first: an earlier book's, else the one with the earliest first name."""
        earlier = [i for i in ids if i in self.prior]
        if earlier:
            return earlier[0]
        order = {eid: n for n, eid in enumerate(self.entities)}
        return min(ids, key=lambda i: (self.entity_from.get(i, 1 << 30), order.get(i, 0)))

    def _merge_group(self, ids: list[str], at: int) -> str | None:
        """Fold entities that are one individual into the earliest; returns the survivor (None when an
        earlier book's entity could not be brought into this one)."""
        keep = self._pick_keep(ids)
        if keep not in self.entities:
            first = min([at, *(self.entity_from[i] for i in ids if i in self.entity_from)])
            if self._localize(keep, first) is None:
                return None
        for drop in ids:
            if drop != keep:
                self._merge_entities(keep, drop)
        return keep

    def _merge_entities(self, keep: str, drop: str, name: str | None = None) -> None:
        """Fold entity `drop` into `keep` everywhere this run holds ids: names and facets (each keeps its
        own `from`, so nothing shows before the book used it), relations, events, first-mention
        positions and the ids the current chunk still refers to. The survivor's `from` is its earliest
        name; its display name is the best-ranked (merge.rank_names) unless `name` is given."""
        if keep == drop or keep not in self.entities or drop not in self.entities:
            return
        label = self._names(drop)[0]
        doc = {"anchors": [{"id": self.anchors[s]} for s in sorted(self.anchors)],
               "entities": list(self.entities.values()), "relations": self.relations, "events": self.events}
        merge.merge([doc], keep, drop, name)
        self.entities.pop(drop, None)
        self.relations[:] = doc["relations"]
        self.entity_from[keep] = min(self.entity_from.get(keep, self.entity_from[drop]), self.entity_from.pop(drop))
        for k, v in list(self._redirect.items()):
            if v == drop:
                self._redirect[k] = keep
        self._redirect[drop] = keep
        self.added.append({"kind": "merge", "keep": keep, "drop": drop, "name": label,
                           "text": f"{label} is the same as {self._names(keep)[0]}."})

    def _entry(self, letter: str, eid: str) -> str:
        profile = self.current_profile(eid)
        about = [profile["text"]] if profile else [f["text"] for f in self._current_facets(eid)[-3:]]
        nm = lambda x: self._names(x)[0]  # noqa: E731
        rels = [f"{nm(r['src'])} {r['label']} {nm(r['dst'])}" for r in self.relations
                if eid in (r["src"], r["dst"]) and r["src"] in self._ids() and r["dst"] in self._ids()][-5:]
        return (f"{letter}: {'; '.join(self._names(eid))}. " + " ".join(about)
                + (f" Ties: {'; '.join(rels)}." if rels else "")).strip()

    def _ask(self, name: str, cands: list[str], chunk: Chunk, at: int) -> str | None:
        """Ask the model which of these entities a name is: an id, "both", "none", or None when no
        answer was asked for or usable. Sees only the paragraphs around the name and the entries."""
        if self._asked >= MAX_DISAMBIGUATE:
            return None
        self._asked += 1
        letters = [chr(65 + i) for i in range(len(cands))]
        lo, hi = max(chunk.start, at - 1), min(chunk.end, at + 1)
        context = "\n\n".join(self.book.blocks[s].raw for s in range(lo, hi + 1))
        schema = _obj({"choice": {"type": "string", "enum": [*letters, "both", "none"]}}, ["choice"])
        try:
            out = self.llm.complete(SYSTEM, DISAMBIGUATE.format(
                name=name, context=context,
                entries="\n".join(self._entry(c, e) for c, e in zip(letters, cands))), schema)
        except Cancelled:
            raise
        except Exception:
            self.stats["disambiguation failed"] += 1
            return None
        choice = str(out.get("choice", "")).strip() if isinstance(out, dict) else ""
        if choice.upper() in letters:
            return cands[letters.index(choice.upper())]
        if choice.lower() in ("both", "none"):
            return choice.lower()
        self.stats["disambiguation failed"] += 1
        return None

    def _apply_choice(self, cands: list[str], choice: str | None, at: int,
                      bridge: str | None = None) -> tuple[bool, str | None]:
        """Act on the model's answer: (settled, entity). Not settled means fall back to plain matching."""
        if choice in cands:
            self.stats["disambiguated: attached"] += 1
            return True, choice
        if choice == "none":
            self.stats["disambiguated: new"] += 1
            return True, None
        if choice == "both":
            if self._may_merge(cands, bridge):
                keep = self._merge_group(cands, at)
                if keep:
                    self.stats["disambiguated: merged"] += 1
                    return True, keep
            self.stats["disambiguated: attached"] += 1
            return True, cands[0]
        return False, None

    def resolve_name(self, name: str, etype: str | None, chunk: Chunk, at: int) -> str | None:
        """The entity a proposed new name belongs to, or None for a new one. A name that fits several
        people never creates a third: when they all match each other it merges them (a name that
        bridges them proves they are one); otherwise the model is asked which one it is."""
        hits, same = self.ambiguous(name, etype)
        if hits:
            if self._all_match(hits) and self._may_merge(hits, name):
                keep = self._merge_group(hits, at)
                if keep:
                    self.stats["merged by a bridging name"] += 1
                    return keep
            elif not same:
                done, eid = self._apply_choice(hits, self._ask(name, hits, chunk, at), at, name)
                if done:
                    return eid
            return self.match_known(name, etype)
        eid = self.match_known(name, etype)
        if eid is None and etype in (None, "person"):
            cands = self.first_name_candidates(name, chunk)
            if cands:
                done, eid2 = self._apply_choice(cands, self._ask(name, cands, chunk, at), at, name)
                if done:
                    return eid2
        return eid

    def _apply_redirect(self, cands: list[Candidate]) -> None:
        """Point candidates built before a merge at the surviving entity."""
        if not self._redirect:
            return
        to = lambda x: self._redirect.get(x, x)  # noqa: E731
        for c in cands:
            for k in ("entity", "src", "dst"):
                if k in c.data and isinstance(c.data[k], str):
                    c.data[k] = to(c.data[k])
            if isinstance(c.data.get("entities"), list):
                c.data["entities"] = list(dict.fromkeys(to(x) for x in c.data["entities"]))

    def mentioned(self, chunk: Chunk) -> list[str]:
        """Known entities named in the chunk, by any name or, for people, a surname unique among them."""
        words = [w for s in range(chunk.start, chunk.end + 1) for w in self.book.blocks[s].words]
        joined = " " + " ".join(words) + " "
        surnames = Counter(self._core(n)[-1] for eid in self._ids() if self._type(eid) == "person"
                           for n in {self._names(eid)[0]} if len(self._core(n)) > 1)
        out = []
        for eid in self._ids():
            forms = {" ".join(self._core(n)) for n in self._names(eid)}
            if self._type(eid) == "person":
                forms |= {self._core(n)[-1] for n in self._names(eid)
                          if len(self._core(n)) > 1 and surnames[self._core(n)[-1]] == 1}
            if any(f and f" {f} " in joined for f in forms):
                out.append(eid)
        return out

    def _name_kind(self, eid: str, name: str) -> str:
        """"primary" when the new name is now the best one for the entity (merge.rank_names): its actual
        name over a title ("Fabién Voss" over "the Forever King"), a fuller form over a short one
        ("Dior LaChance" over "Dior"). It becomes the display name from where it is revealed."""
        people = [{"id": x, "type": self._type(x), "names": [{"value": n} for n in self._names(x)]} for x in self._ids()]
        best = merge.rank_names([*self._names(eid), name], {}, merge.family_names([{"entities": people}]))[0]
        return "primary" if best == name else "alias"

    # ---- where a name may be anchored ------------------------------------------------------
    # A name's first use is the first block of the book, a table of contents or cast list aside
    # (`validate.counts_as_use`), whose words hold the name's words as a contiguous run: the rule
    # `validate.first_uses` and `registry.spoiler_gate` apply to a finished index. A name is never
    # anchored before it, so no position shows a name the reader has not read yet.

    def _uses(self) -> set[int]:
        if self._use_seqs is None:
            self._use_seqs = validate.counts_as_use(self.book.blocks, self.book.chapters)
        return self._use_seqs

    def _has(self, seq: int, t) -> bool:
        if not t or seq not in self._uses():
            return False
        w, t = self.book.blocks[seq].words, list(t)
        return any(w[i:i + len(t)] == t for i in range(len(w) - len(t) + 1))

    def _own(self, eid: str | None) -> tuple[str, ...]:
        """The names a relative use is read against: a person's or creature's own names, else none."""
        if not eid or eid not in self._ids() or self._type(eid) not in ("person", "creature"):
            return ()
        return tuple(self._names(eid))

    def _relative(self, name: str, own: tuple[str, ...], seq: int) -> bool:
        """Block `seq` uses `name` for a relative of the entity with these names, not for it ("the Hon. Arthur
        Holmwood, only son of Lord Godalming"): `validate.relative_use`, the validator's and the repair's rule."""
        if not own:
            return False
        said = [x for x in validate.sentences(self.book.blocks[seq].raw) if self._words_in(name, x)]
        return bool(said) and all(validate.is_relative_use(name, list(own), x) for x in said)

    @staticmethod
    def _words_in(name: str, sentence: str) -> bool:
        t, w = text.words(name), text.words(sentence)
        return bool(t) and any(w[i:i + len(t)] == t for i in range(len(w) - len(t) + 1))

    def first_use(self, name: str, eid: str | None = None) -> int | None:
        """The seq of the name's first use in the whole book, or None when the book never uses it. With a
        person or creature `eid`, its own first use: a block naming that entity's relative by it does not count."""
        t = tuple(text.words(name))
        if not t:
            return None
        own = self._own(eid)
        if own:
            key = (t, name, own)
            if key not in self._own_first:
                general = self.first_use(name)
                seqs = [] if general is None else [q for q in self._seqs_with(t) if q >= general]
                self._own_first[key] = next((q for q in seqs if self._has(q, t) and not self._relative(name, own, q)),
                                            None)
            return self._own_first[key]
        if t not in self._first_use:
            self._first_use[t] = next((q for q in self._seqs_with(t) if self._has(q, t)), None)
        return self._first_use[t]

    def _seqs_with(self, t: tuple) -> list[int]:
        """Counted blocks holding the rarest of these words, in reading order (a superset of the uses)."""
        if self._word_seqs is None:
            self._word_seqs = {}
            for seq in sorted(self._uses()):
                for w in set(self.book.blocks[seq].words):
                    self._word_seqs.setdefault(w, []).append(seq)
        return min((self._word_seqs.get(w, []) for w in set(t)), key=len)

    def _prior_name(self, eid: str | None, name: str) -> bool:
        """An earlier book already gives this entity this name: the reader has met it, wherever this book uses it."""
        if self._prior_names is None:
            self._prior_names = validate.prior_names(self.opts.prior)   # the validator's exemption, carried names too
        return bool(eid) and name.casefold() in self._prior_names.get(eid, set())

    def name_seq(self, name: str, seq: int, eid: str | None = None, new: bool = True) -> int | None:
        """Where a name may be revealed when something asks for `seq`, or None for nowhere:
        - an earlier book's name for this entity: at `seq`;
        - the book's first use of the name (`first_use`) after `seq`: forward to it when it lies inside the text
          indexed so far, else nowhere; a name the book never uses stays at `seq`;
        - for a person or creature, its own first use (a block naming its relative by the name does not count,
          "only son of Lord Godalming" beside "Arthur Holmwood"): forward to the first own use after `seq` inside
          the indexed text. With none there, a `new` name (joining the entity now) goes, while one the entity
          already had (from an earlier part or a resumed index) stays where it was asked for, never moved onto a
          block that names its relative."""
        if self._prior_name(eid, name):
            return seq
        first = self.first_use(name)
        end = getattr(self, "_indexed_end", len(self.book.blocks) - 1)
        asked = seq
        if first is not None and first > seq:
            if first > end:
                return None
            seq = first
        if first is None or not self._own(eid):
            return seq
        own = self.first_use(name, eid)
        if own is not None and own <= seq:
            return seq
        if own is not None and own <= end:
            return own
        # No own use inside the indexed text: a name joining now goes. One the entity already had stays where it
        # was, never slid onto the block that names its relative; a later part moves it to the own use.
        return None if new else asked

    def _core_ok(self, name: str, seq: int, eid: str | None = None) -> bool:
        """May a block holding only the name's core ("Dracula", "chapel") carry the name? For a name with a title
        or an article, only once the book has used it as written ("Count Dracula") at or before that block: its
        bare rest ("Harker" for "Mrs. Harker") may be someone else, and may be all the passage says. For a name
        with neither, also when the book never uses it as written (a note: "Quincey (the American)")."""
        first = self.first_use(name, eid)
        if merge._titles(name):
            return first is not None and first <= seq
        return first is None or first <= seq

    def find(self, name: str, chunk: Chunk) -> int | None:
        """The first block of the chunk that uses this name: as written, or by its core alone where
        `_core_ok` allows it."""
        exact, core = text.words(name), list(self._core(name))
        for seq in range(chunk.start, chunk.end + 1):
            if self._has(seq, exact) or (core and self._has(seq, core) and self._core_ok(name, seq)):
                return seq
        return None

    def earliest_mention(self, name: str, at: int) -> int:
        """The first block, in the part of the book being indexed, that uses this name as a name:
        the exact capitalized form, and a one-word name only mid-sentence ("said Fang", not "Fang
        marks…" at a sentence start, where any word is capitalized). Never before the name's first
        use: a bare form found earlier ("Holmes" for "Sherlock Holmes") does not count."""
        bare = " ".join(w for w in name.split() if merge._plain(w.rstrip(".").casefold()) not in HONORIFICS) or name
        # A titled name is found only as written: the bare rest ("Harker" in "Mrs. Harker") may be someone else.
        forms = {name} if merge._titles(name) else {name, bare}
        pats = [re.compile((r"(?<=[a-z,;:] )" if len(f.split()) == 1 else r"(?<![\w'’])") + re.escape(f) + r"(?![\w'’])")
                for f in forms if f[:1].isupper()]
        first = self.first_use(name)
        start = self.scope_start if first is None else max(self.scope_start, first)
        for seq in range(start, at):
            if seq in self._uses() and any(p.search(self.book.blocks[seq].raw) for p in pats):
                return seq
        return at

    def first_mention(self, name: str, chunk: Chunk, also: str | None = None, eid: str | None = None) -> int | None:
        """The first block of the chunk that uses the name as written. Failing that, a block that uses the
        couple it was named in (`also`: "Mr. and Mrs. Dursley") when the book has used the name itself by then
        or never does, or its core where `_core_ok` allows it. None when no block of the chunk may
        carry it: the model's cited paragraph is never taken on trust, since it may only say "Harker". With
        `eid`, a block that names that person's relative by the name does not count (`_relative`)."""
        exact, own = text.words(name), self._own(eid)
        for seq in range(chunk.start, chunk.end + 1):
            if self._has(seq, exact) and not self._relative(name, own, seq):
                return seq
        first = self.first_use(name, eid)
        if also:
            for seq in range(chunk.start, chunk.end + 1):
                if self._has(seq, text.words(also)):
                    return seq if first is None or first <= seq else None
        core = list(self._core(name))
        for seq in range(chunk.start, chunk.end + 1):
            if core and self._has(seq, core) and self._core_ok(name, seq, eid):
                return seq
        return None

    def new_entity_id(self, name: str) -> str:
        base = slug(name)
        eid, n = base, 2
        while eid in self.entities or eid in self.prior:
            eid, n = f"{base}-{n}", n + 1
        return eid

    # ---- prompts ---------------------------------------------------------------------------

    def _passage(self, chunk: Chunk) -> str:
        """Passage with local paragraph numbers 1..n (short, and the same in every call)."""
        return PASSAGE.format(passage="\n\n".join(
            f"[{i + 1}] {self.book.blocks[s].raw}" for i, s in enumerate(range(chunk.start, chunk.end + 1))))

    def bridge_text(self, chunk: Chunk) -> str:
        """The end of the previous part (its last two blocks, at most BRIDGE_WORDS words), as context only."""
        if not chunk.bridge:
            return ""
        raw = " ".join(self.book.blocks[s].raw for s in range(chunk.bridge[0], chunk.bridge[1] + 1))
        if len(raw.split()) > BRIDGE_WORDS:
            raw = self.book.blocks[chunk.bridge[1]].raw
        w = raw.split()
        return ("… " + " ".join(w[-BRIDGE_WORDS:])) if len(w) > BRIDGE_WORDS else raw

    def _current_facets(self, eid: str) -> list[dict]:
        replaced = {r for e in self.entities.values() for f in e["facets"] for r in f.get("replaces", [])}
        facets = self.prior.get(eid, {}).get("facets", []) + self.entities.get(eid, {}).get("facets", [])
        return [f for f in facets if f["id"] not in replaced]

    def current_profile(self, eid: str) -> dict | None:
        """The entity's latest profile: this book's, else the one an earlier book ended with."""
        mine = [f for f in self.entities.get(eid, {}).get("facets", []) if f.get("kind") == "profile"]
        if mine:
            return mine[-1]
        prior = [f for f in self.prior.get(eid, {}).get("facets", []) if f.get("kind") == "profile"]
        return prior[-1] if prior else None

    def _context(self, chunk: Chunk) -> tuple[str, str]:
        known = self._ids()[-MAX_KNOWN_LIST:]

        def who(eid: str) -> str:
            # People and creatures carry a few words on who they are, so the model can tell that
            # "Uncle Vernon" or "her father" is someone already listed under another name.
            if self._type(eid) not in ("person", "creature", "group"):
                return f"{eid}: {self._names(eid)[0]}"
            about = (self.current_profile(eid) or next(iter(self._current_facets(eid)), None) or {}).get("text", "")
            about = (about[:70].rsplit(" ", 1)[0] + "…") if len(about) > 70 else about
            return f"{eid}: {self._names(eid)[0]}" + (f" ({about})" if about else "")
        known_s = "; ".join(who(eid) for eid in known) or "(nothing yet)"
        lines = []
        mentioned = self.mentioned(chunk)
        ties = self._ties(set(mentioned))
        for eid in mentioned:
            lines.append(f"- {eid} ({self._type(eid)}; {', '.join(self._names(eid))})")
            profile = self.current_profile(eid)
            if profile:
                lines.append(f"    profile: {profile['text']}")
            for f in [f for f in self._current_facets(eid) if f.get("kind") not in ("profile", "arc")][-MAX_CONTEXT_FACTS:]:
                lines.append(f"    [{f['id']}] {f['text']}")
            if ties.get(eid):
                lines.append("    ties: " + "; ".join(ties[eid][-MAX_CONTEXT_TIES:]))
        return known_s, "\n".join(lines) or "(none)"

    def _ties(self, of: set[str]) -> dict[str, list[str]]:
        """entity → its current relations as sentences ("prisoner of Count Dracula"), so the model
        reports a tie once rather than in a new wording every chunk."""
        replaced = {r for rel in self.relations for r in rel.get("replaces", [])}
        out: dict[str, list[str]] = {}
        for rel in self.relations:
            if rel["id"] in replaced:
                continue
            for me, other in ((rel["src"], rel["dst"]), (rel["dst"], rel["src"])):
                if me in of:
                    name = (self._names(other) or [other])[0]
                    out.setdefault(me, []).append(f"{rel['label']} {name}" if me == rel["src"]
                                                  else f"{name} ({rel['label']} this entry)")
        return out

    # ---- one chunk -------------------------------------------------------------------------

    def process(self, chunk: Chunk) -> dict:
        """Run one chunk: one extraction call, then checks. Returns the change in stats. A reply cut off at the
        backend's output limit (empty, or none of the expected keys) splits the part in two and processes the halves;
        a half that fails again is logged and marked done, never silently."""
        try:
            return self._process_part(chunk)
        except _CutOff:
            pass
        mid = self._split_point(chunk)
        if mid is None:
            self.log(f"  blocks {chunk.start}-{chunk.end}: extraction reply was cut off and the part is a single paragraph; skipped")
            self.stats["dropped: reply cut off"] += 1
            self.done.append(chunk.key)
            return {"dropped: reply cut off": 1}
        self.log("  extraction reply was cut off; splitting the part in two")
        first = Chunk(chunk.chapter, chunk.start, mid - 1, bridge=chunk.bridge)
        second = Chunk(chunk.chapter, mid, chunk.end, bridge=(max(first.start, first.end - 1), first.end) if chunk.chapter >= 0 else None)
        total: Counter = Counter()
        added: list[dict] = []
        for half in (first, second):
            try:
                total.update(self._process_part(half))
                added += self.added
            except _CutOff:
                self.log(f"  blocks {half.start}-{half.end}: extraction reply was cut off again; skipped")
                self.stats["dropped: reply cut off"] += 1
                self.done.append(half.key)
                total["dropped: reply cut off"] += 1
        self.done.append(chunk.key)
        self.added = added
        return dict(total)

    def _split_point(self, chunk: Chunk) -> int | None:
        """The first block of the second half: the latest heading-like block before the middle, else the middle paragraph."""
        blocks = self.book.blocks
        if chunk.end <= chunk.start:
            return None
        total = sum(len(blocks[s].words) for s in range(chunk.start, chunk.end + 1))
        acc, heading, mid = 0, None, None
        for s in range(chunk.start, chunk.end + 1):
            if mid is None and acc * 2 >= total and s > chunk.start:
                mid = s
            if s > chunk.start and acc * 2 < total and is_scene_break(blocks[s].raw, len(blocks[s].words)):
                heading = s
            acc += len(blocks[s].words)
        return heading or mid or chunk.end

    def _process_part(self, chunk: Chunk) -> dict:
        t0 = time.time()
        self.added = []
        self._asked, self._redirect = 0, {}
        self.scope_start = min(self.scope_start, chunk.start) if hasattr(self, "scope_start") else chunk.start
        depth = DEPTHS.get(self.opts.depth, DEPTHS["standard"])
        words = sum(len(self.book.blocks[s].words) for s in range(chunk.start, chunk.end + 1))
        n_events = min(MAX_EVENTS, max(6, round(words / 200))) if self.opts.events else 0   # every development, not a highlight reel
        known, context = self._context(chunk)
        passage = self._passage(chunk)
        self._chunk_len = chunk.end - chunk.start + 1
        self._indexed_end = chunk.end
        # Names each entity already had: the guard leaves one of these with no own use where it is.
        self._had_names = {(eid, n["value"].casefold()) for eid, e in self.entities.items() for n in e["names"]}
        self.on_phase("extract")
        self._bridge = self.bridge_text(chunk)
        raw = self.llm.complete(SYSTEM, EXTRACT.format(
            where=(f"This passage is the whole of: {self.chapter_title(chunk)}" if chunk.whole
                   else f"This passage is from: {self.chapter_title(chunk)}"),
            this="THIS chapter, as the chapter's summary" if chunk.whole else "THIS passage",
            bridge=(f"Where the previous part left off (context only: the paragraphs are not numbered, so never cite "
                    f"them and never report anything from them as new; they just show where the story stood):\n"
                    f"{self._bridge}\n\n" if self._bridge else ""),
            recap=self.recap_text or "(the book is just beginning)",
            known=known, context=context,
            previous=self.summary_text or "(none)",
            summary=f"{max(3, min(8, round(words / 700)))} to {max(4, min(12, round(words / 450)))}",
            types="; ".join(f"{k} = {v}" for k, v in TYPES.items()), who=depth["who"],
            per_entity=min(MAX_DETAILS, depth["per_entity"](words)), events=n_events, profiles=max(8, min(16, round(words / 300))),   # room for every new entity plus the ones that grew
            relations=("\n- relations: lasting ties between two entities, what one IS to the other, as a (label) b, e.g. "
                       "a=\"Murray\", label=\"orderly of\", b=\"Watson\". The label reads from a to b in at most 6 words. "
                       "A tie is a standing state (sister of, employer of, guest of, enemy of, lives at), never one action "
                       "(stakes, seals the tomb against, gives a transfusion to): actions are events. Only ties this passage "
                       "states or plainly shows between those two. \"kind\" = family, romance, friendship, alliance, "
                       "service, hostility, acquaintance or place. For family use mother of, father of, son of, daughter of, "
                       "brother of, sister of, husband of, wife of, married to, grandmother of, aunt of, nephew of, cousin of, "
                       "guardian of, with younger/elder/half/step/adoptive/late before the word when the book says so. "
                       "\"p\" = paragraph that shows it. At most one tie of each "
                       "kind per pair, as the passage leaves it. Only ties the companion does not have yet: a tie already listed under an entity's ties above "
                       "is reported again only if this passage changes it (a prisoner is freed, an ally turns, a fiancée "
                       "becomes a wife)."
                       if depth["relations"] else "")),
            extract_schema(depth["relations"]), prefix=passage)
        if not isinstance(raw, dict) or not any(k in raw for k in EXTRACT_SCHEMA["properties"]):
            raise _CutOff()
        before = Counter(self.stats)
        n = chunk.end - chunk.start + 1
        # Local paragraph number → block seq; None when the model cites a paragraph that isn't there.
        seq = lambda p: chunk.start + p - 1 if isinstance(p, int) and 1 <= p <= n else None  # noqa: E731

        # New entities and names are structural: applied directly, never fact-checked.
        new_by_name: dict[tuple[str, ...], str] = {}
        couples: dict[tuple[str, ...], list[str]] = {}   # "Lily and James Potter" → both of them
        cands: list[Candidate] = []
        def here(n: str) -> str | None:
            """An entity named earlier in this passage, unless the titles say it's someone else."""
            eid = new_by_name.get(self._core(n))
            eid = self._redirect.get(eid, eid) if eid else eid
            return eid if eid and all(merge.compatible(n, x) for x in self._names(eid)) else None

        proposals = []
        for ne in raw.get("new", []):
            parts = split_couple(clean_name(ne.get("name", ""))) if ne.get("type") == "person" else None
            proposals += [{**ne, "name": part, "_couple": clean_name(ne["name"])} for part in parts] if parts else [ne]
        def has_part(name: str) -> bool:
            """The response gives this description a part: a detail, a tie or an event names it."""
            refs = [u.get("id") for u in raw.get("updates", []) if isinstance(u, dict)]
            refs += [r.get(k) for r in (raw.get("relations") or []) if isinstance(r, dict) for k in ("a", "b")]
            refs += [x for ev in raw.get("events", []) if isinstance(ev, dict) for x in (ev.get("who") or [])]
            mine = self._core(name)
            return any(isinstance(x, str) and (self._core(x) == mine or x.strip().casefold() == name.casefold()) for x in refs)

        # Descriptions after the names, so "Gabriel's father" finds a "Gabriel" proposed in the same reply.
        proposals.sort(key=lambda ne: bool(kin_description(clean_name(ne.get("name", "")))))
        def propose(i: int, ne: dict) -> None:
            proposed = clean_name(ne.get("name", ""))
            if ne.get("type") == "person" and bare_kin_word(ne.get("name", "")):   # raw: a note may name them
                self.stats[KIN_NOT_NAME] += 1   # "Father", "Mama", "the boy": never a person of their own
                return
            verdict, value = triage_name(ne.get("name", ""), ne.get("type"),
                                         lambda n: here(n) or self.match_known(n, ne.get("type")))
            if verdict == "drop":
                self.stats[f"dropped: {value}"] += 1
                return
            matched, kin_matched = "descriptions matched to a known entity", False
            if verdict == "name" and ne.get("type") == "person" and is_description(value):
                found, hits = self.kin_match(value, lambda n: here(n) or self.match_known(n, "person"))
                if found == "one":
                    verdict, value, matched = "known", hits[0], "kin descriptions matched to a known relative"
                    kin_matched = True
                elif found == "several":
                    self.stats["dropped: kin description fits several"] += 1
                    return
                elif found == "no owner":
                    self.stats["dropped: unnamed relative of no one known"] += 1
                    return
                elif not has_part(value) and not has_part(proposed):
                    self.stats["dropped: unnamed relative with no part" if kin_description(value)
                               else "dropped: unnamed person with no part"] += 1
                    return
            name = value if verdict == "name" else proposed
            at = seq(ne.get("p"))
            if not name or len(name) > 120 or at is None:
                self.stats["dropped: bad entity"] += 1
                return
            if verdict == "name" and self.find(ne.get("_couple") or name, chunk) is None:
                # A name the passage never uses comes from outside it (memory of the book or its
                # sequels): it could name someone before the text does.
                self.stats["dropped: not named in the passage"] += 1
                return
            used = self.first_mention(name, chunk, also=ne.get("_couple"))
            if used is None and verdict == "name":
                self.stats["dropped: not named in the passage"] += 1   # the cited paragraph may say only "Harker"
                return
            # A description wrapped around a known entity adds no name: the cited paragraph only says where it joins.
            at = at if used is None else used
            if verdict == "known":
                # A description wrapped around someone known ("Celene's brother Gabriel"): that entity.
                eid = value if value in self.entities else self._localize(value, at)
                if not eid:
                    self.stats["dropped: no anchor"] += 1
                    return
                self.stats[matched] += 1
            else:
                eid = self.resolve_name(name, ne.get("type"), chunk, at)
                if eid and eid not in self.entities:
                    eid = self._localize(eid, at)
            if verdict == "known":
                pass
            elif eid:
                self._add_name(eid, name, self._name_kind(eid, name), at)
            else:
                # Introduced where the text first uses the name, even if the model only picked it up
                # now: showing a name the reader has already read is never a spoiler.
                at = self.name_seq(name, self.earliest_mention(name, at))
                if at is None:
                    self.stats[NAME_LATER] += 1
                    return
                if (at := self._off_front(name, at, chunk)) is None:
                    self.stats[CREDITS] += 1
                    return
                snapped = self.snap_forward(at)
                if snapped is None:
                    self.stats["dropped: no anchor"] += 1
                    return
                eid = self.new_entity_id(name)
                etype = ne.get("type") if ne.get("type") in TYPES else "concept"
                self.entities[eid] = {"id": eid, "type": etype, "from": self.anchor(snapped),
                                      "names": [{"value": name, "kind": "primary", "from": self.anchor(snapped)}],
                                      "facets": []}
                self.entity_from[eid] = snapped
                self.stats["entities"] += 1
                self.added.append({"kind": "entity", "id": eid, "name": name, "type": etype})
            new_by_name[self._core(name)] = new_by_name[self._core(proposed)] = eid   # updates may use either
            if ne.get("_couple"):
                couples.setdefault(self._core(ne["_couple"]), []).append(eid)
                new_by_name.setdefault(self._core(ne["_couple"]), eid)
            if kin_matched and str(ne.get("desc", "")).strip():
                self.stats["dropped: desc of a matched relative"] += 1   # it would replace the relative's own profile
            elif str(ne.get("desc", "")).strip():
                desc_at = seq(ne.get("desc_p"))
                desc_at = max(at, desc_at if desc_at is not None else chunk.end)
                c = self._candidate("facet", f"n{i}", ne["desc"], desc_at, [], [eid], 280)
                if c:
                    c.data = {"entity": eid, "basis": "stated", "_desc": True}
                    cands.append(c)

        for i, ne in enumerate(proposals):
            propose(i, ne)

        def resolve(ref: str, at: int | None) -> str | None:
            """An id or name → an entity of this book; returning entities join it at `at`."""
            ref = str(ref or "").strip()
            ref = self._redirect.get(ref, ref)
            eid = ref if (ref in self.entities or ref in self.prior) else (
                here(ref) or self.match_known(ref))
            if eid is None and (kin := self.kin_match(ref, lambda n: here(n) or self.match_known(n, "person")))[0] == "one":
                eid = kin[1][0]   # "Gabriel's father" in an event, when the companion knows who that is
            if eid and eid not in self.entities:
                return self._localize(eid, at) if at is not None else None
            return eid

        def resolve_all(ref: str, at: int | None) -> list[str | None]:
            """Like resolve, but a couple named together ("Mr. and Mrs. Dursley") is both of them."""
            both = couples.get(self._core(str(ref or "")))
            return [self._redirect.get(x, x) for x in both] if both else [resolve(ref, at)]

        for nn in raw.get("names", []):
            at = seq(nn.get("p"))
            eid = resolve(nn.get("id", ""), at)
            if nn.get("name") and eid and self._type(eid) == "person" and bare_kin_word(nn["name"]):
                self.stats[KIN_NOT_NAME] += 1   # "Mama" is a different person to each character
                continue
            if nn.get("name") and eid and self._type(eid) == "person" and self._another_persons(eid, clean_name(nn["name"])):
                # Not an alias, and not lost: proposed as a new entity of its own (it resolves to the entry that
                # already is that person, else gets its own), under the same name and anchor rules.
                self.stats[ANOTHER_PERSON] += 1
                propose(len(proposals) + len(cands), {"name": clean_name(nn["name"]), "type": "person", "p": nn.get("p"),
                                                       "desc": "", "desc_p": nn.get("p")})
                continue
            if nn.get("name"):
                # The same rules as for a new entity's name; and a possessive ("Mina Harker's Journal") is
                # never another name for someone who is already in the companion.
                verdict, value = triage_name(nn["name"], None, lambda n: here(n) or self.match_known(n))
                if verdict == "drop" or (verdict == "known" and value == eid) or (
                        verdict == "name" and merge.POSSESSIVE.search(value)):
                    self.stats["dropped: description, not a name"] += 1
                    continue
                if verdict == "known":
                    self.stats["dropped: description, not a name"] += 1   # it is another entry, not an alias
                    continue
                nn = {**nn, "name": value}
            if nn.get("name") and self.find(nn["name"], chunk) is None:
                self.stats["dropped: not named in the passage"] += 1
                continue
            if eid and at is not None and nn.get("name"):
                # A claim like any other: the checker must find the passage using this name for this individual.
                at_name = self.first_mention(nn["name"], chunk, eid=eid)
                if at_name is None:
                    self.stats["dropped: not named in the passage"] += 1
                    continue
                cands.append(Candidate("name", f"nm{len(cands)}", clean_name(nn["name"]), at_name, [at_name],
                                       {"entity": eid}))

        for i, u in enumerate(raw.get("updates", [])):
            at = seq(u.get("p"))
            if at is None:
                self.stats["dropped: citation outside passage"] += 1
                continue
            for k, eid in enumerate(resolve_all(u.get("id", ""), at)):
                c = self._candidate("facet", f"u{i}" + (f"-{k}" if k else ""), u.get("desc", ""), at, [], [eid] if eid else None, 280)
                if c:
                    c.data = {"entity": eid, "basis": "stated", "replaces": str(u.get("corrects") or "").strip("[] ")}
                    cands.append(c)
        chunk_text = " ".join(self.book.blocks[s].raw for s in range(chunk.start, chunk.end + 1))
        # Profiles: one per entity (the last offered), replacing its current profile, whichever
        # book that came from, so a series character keeps one description that grows.
        offered: dict[str, tuple[int, dict, int]] = {}
        for i, pr in enumerate(raw.get("profiles", []) if isinstance(raw.get("profiles"), list) else []):
            at = seq(pr.get("p"))
            if at is None:
                self.stats["dropped: citation outside passage"] += 1
                continue
            for eid in resolve_all(pr.get("id", ""), at):
                if eid is None:
                    self.stats["dropped: unknown entity"] += 1
                    continue
                offered[eid] = (i, pr, at)
        for eid, (i, pr, at) in offered.items():
            if MOMENTARY.search(str(pr.get("text", ""))):
                self.stats["dropped: profile describes the moment"] += 1   # the previous profile stays
                continue
            if unsupported_tie(str(pr.get("text", "")), chunk_text, *(x["text"] for x in self._current_facets(eid)),
                               (self.current_profile(eid) or {}).get("text", "")):
                self.stats["dropped: tie not in the text"] += 1
                continue
            c = self._candidate("facet", f"p{i}", pr.get("text", ""), at, [], [eid], 480)
            if c:
                prev = self.current_profile(eid)
                c.data = {"entity": eid, "basis": "stated", "profile": True, "replaces": prev["id"] if prev else "",
                          "known": [x["text"] for x in ([prev] if prev else [])
                                    + [f for f in self._current_facets(eid) if f.get("kind") not in ("profile", "arc")][-MAX_CONTEXT_FACTS:]]}
                cands.append(c)
        # A new entity's `desc` is a description: with a profile in the same response it is a
        # duplicate and goes; without one it becomes the entity's first profile, not a plain fact.
        profiled = {c.data["entity"] for c in cands if c.data.get("profile")}
        for c in [c for c in cands if c.data.get("_desc")]:
            eid = c.data["entity"]
            if eid in profiled:
                cands.remove(c)
                self.stats["dropped: description duplicates the profile"] += 1
            elif MOMENTARY.search(c.text):
                c.data.pop("_desc")
            elif (tie := unsupported_tie(c.text, chunk_text, *(x["text"] for x in self._current_facets(eid)),
                                         (self.current_profile(eid) or {}).get("text", ""))):
                cands.remove(c)
                self.stats["dropped: tie not in the text"] += 1
            else:
                prev = self.current_profile(eid)
                c.data = {"entity": eid, "basis": "stated", "profile": True, "replaces": prev["id"] if prev else "",
                          "known": [x["text"] for x in ([prev] if prev else [])
                                    + [f for f in self._current_facets(eid) if f.get("kind") not in ("profile", "arc")][-MAX_CONTEXT_FACTS:]]}
                profiled.add(eid)
        # One tie per pair and kind in a passage, the one shown latest: a chapter can turn a guest into a prisoner
        # (two kinds, both kept), and a second "keeps prisoner" after "holds captive" says nothing new.
        rels = [r for r in (raw.get("relations", []) if depth["relations"] else []) if isinstance(r, dict)]
        for i, r in enumerate(rels):
            # Kinship labels come in one canonical form and are always `family` (a family tree reads them).
            canon = kinship.normalize(r.get("label"))
            if canon:
                rels[i] = {**r, "label": canon, "kind": "family"}
        # A spouse label and a romance tie for one pair in the same passage ("engaged to" + "wife of"): keep the spouse tie.
        pair_of = lambda r: frozenset((str(r.get("a", "")).casefold(), str(r.get("b", "")).casefold()))
        spouses = {pair_of(r) for r in rels if kinship.is_spouse(r.get("label"))}
        n_rels = len(rels)
        rels = [r for r in rels if not (r.get("kind") == "romance" and pair_of(r) in spouses
                                        and not kinship.is_spouse(r.get("label")))]
        self.stats["dropped: second tie for a pair"] += n_rels - len(rels)
        latest: dict[tuple, int] = {}
        for i, r in enumerate(rels):
            k = (frozenset((str(r.get("a", "")).casefold(), str(r.get("b", "")).casefold())), r.get("kind"),
                 self._family_role(r.get("kind"), r.get("label"), str(r.get("a", "")).casefold(), str(r.get("b", "")).casefold()))
            if k not in latest or (isinstance(r.get("p"), int) and r["p"] >= (rels[latest[k]].get("p") or 0)):
                latest[k] = i
        keep_rel = set(latest.values())
        self.stats["dropped: second tie for a pair"] += len(rels) - len(keep_rel)
        paired: set[tuple] = set()
        for i, r in enumerate(rels):
            if i not in keep_rel:
                continue
            at = seq(r.get("p"))
            a, b = resolve(r.get("a", ""), at), resolve(r.get("b", ""), at)
            if at is None:
                self.stats["dropped: citation outside passage"] += 1
                continue
            if len(text.words(str(r.get("label", "")))) > MAX_TIE_WORDS:
                self.stats["dropped: not a tie"] += 1   # "Un-Dead, calls Arthur her husband" is a sentence
                continue
            kind = r.get("kind") if r.get("kind") in RELATION_KINDS else None
            role = self._family_role(kind, r.get("label"), a, b)
            if a and b and (frozenset((a, b)), kind, role) in paired:   # two names for one entity said the same tie twice
                self.stats["dropped: second tie for a pair"] += 1
                continue
            c = self._candidate("relation", f"r{i}", r.get("label", ""), at, [],
                                [a, b] if a and b and a != b else None, 80)
            if c:
                paired.add((frozenset((a, b)), kind, role))
                # A newer tie of the same kind between the same two replaces the current one: "fiancée of"
                # becomes history once "wife of" is revealed, and "holds captive" doesn't sit beside "keeps prisoner".
                prev = self._current_tie(a, b, kind, c.text) if kind else None
                if not prev and kinship.is_spouse(c.text):   # "wife of" ends a courtship tie
                    prev = self._current_tie(a, b, "romance")
                c.data = {"src": a, "dst": b, "basis": "stated", **({"kind": kind} if kind else {}),
                          **({"replaces": prev["id"]} if prev else {})}
                cands.append(c)
        for i, ev in enumerate(raw.get("events", [])[:n_events]):
            at = seq(ev.get("p"))
            if at is None:
                self.stats["dropped: citation outside passage"] += 1
                continue
            ents = list(dict.fromkeys(e for x in ev.get("who", []) for e in resolve_all(x, at) if e))
            c = self._candidate("event", f"e{i}", ev.get("text", ""), at, [], ents or None, 280)
            if c:
                weight = ev.get("weight")
                c.data = {"entities": ents, **({"kind": weight} if weight in EVENT_KINDS else {})}
                cands.append(c)
                st = self._setting_candidate(c, ev.get("where"), passage)
                if st:
                    cands.append(st)
        summary = raw.get("summary") if isinstance(raw.get("summary"), list) else []
        for i, sentence in enumerate(summary[:14]):
            # Each sentence is checked on its own, so one bad detail doesn't cost the whole summary.
            c = self._candidate("summary", f"s{i}", sentence, chunk.end, [], [], 300)
            if c:
                cands.append(c)
        recap = " ".join(str(raw.get("recap", "")).split())
        if recap:
            # A recap covers the whole passage, so it is revealed at the passage's end.
            c = self._candidate("recap", "recap", recap, chunk.end, [], [], 1200)
            if c:
                cands.append(c)

        self._apply_redirect(cands)
        cands = self._dedupe(cands)
        cands = self._fix_copies(cands)
        if self.opts.verify and cands:
            self.on_phase("verify")
            cands = self._verify(cands, passage, chunk.start)
        cands = self._attach_settings(cands)
        self.summary_parts = []
        self._events_at_chunk_start = len(self.events)
        for c in cands:
            self._commit(c)
        self._commit_summary(chunk)
        self._fold_kin_descriptions()
        self._guard_names()
        self.done.append(chunk.key)

        delta = {k: v - before.get(k, 0) for k, v in self.stats.items() if v != before.get(k, 0)}
        kept = ", ".join(f"+{delta.get(k, 0)} {k}" for k in ("entities", "facets", "relations", "events"))
        dropped = sum(v for k, v in delta.items() if k.startswith("dropped"))
        self.log(f"  blocks {chunk.start}-{chunk.end}: {kept}; dropped {dropped} ({time.time() - t0:.0f}s)")
        return delta

    def _candidate(self, kind, cid, claim, at_seq, evidence, entities, max_len) -> Candidate | None:
        claim = " ".join(str(claim or "").split())
        if entities is None:
            self.stats["dropped: unknown entity"] += 1
            return None
        if not claim or len(claim) > max_len:
            self.stats["dropped: empty or too long"] += 1
            return None
        if HINDSIGHT.search(claim):
            self.stats["dropped: hindsight wording"] += 1
            return None
        if kind in ("recap", "summary") and ABOUT_THE_TEXT.search(claim):
            self.stats["dropped: talks about the text"] += 1   # the previous recap stays
            return None
        if kind in ("summary", "event") and len(text.words(claim)) < MIN_SENTENCE_WORDS:   # "unresolved" is a label, not a sentence
            self.stats["dropped: not a sentence"] += 1
            return None
        cited = [at_seq, *evidence]
        # Reveal no earlier than the last cited paragraph and the entities involved.
        from_seq = max([*cited, *(self.entity_from[e] for e in entities)])
        return Candidate(kind, cid, claim, from_seq, sorted(set(cited)))

    def _setting_candidate(self, ev: Candidate, where, passage: str) -> Candidate | None:
        """The place an event happens, as a claim of its own so the fact-check can drop it and keep the event."""
        s = " ".join(str(where or "").split()).strip(" .,;:\"'()[]")
        s = SETTING_LEAD.sub("", s).strip()
        if not s or s.casefold() in NO_SETTING:
            return None
        if len(s.split()) > MAX_SETTING_WORDS:   # whitespace tokens, as the schema counts them ("the hall & the stairs")
            self.stats["dropped: setting too long"] += 1
            return None
        first = s.split()[0]
        if first[0].isupper() and (not first.isupper() or first.casefold() in LOWER_FIRST):   # "A" is all capitals too
            low = first[0].lower() + first[1:]
            mid = re.search(r"[a-z,;] " + re.escape(first) + r"\b", passage)   # capitalised away from a sentence start
            if first.casefold() in LOWER_FIRST or (not mid and re.search(r"\b" + re.escape(low) + r"\b", passage)):
                s = low + s[len(first):]
        c = Candidate("setting", "st" + ev.cid[1:], s, ev.from_seq, list(ev.evidence),
                      {"event": ev.cid, "event_text": ev.text})
        return c

    def _place_for(self, setting: str, at: int) -> str | None:
        """The place entity of this index that the setting names (`match_place`), among the places revealed at
        or before the event (`at`): a link to a later place, or through a name the book had not yet used,
        would make the index invalid or give the place away. Free and deterministic: no model call."""
        places = []
        for eid in self.entities:
            if self._type(eid) != "place" or self.entity_from.get(eid, at + 1) > at:
                continue
            names = [n["value"] for n in self.entities[eid]["names"]
                     if self.seq_of.get(n.get("from"), at + 1) <= at]
            places.append((eid, names))
        others = [n for eid in self.entities if self._type(eid) != "place" and self.entity_from.get(eid, at + 1) <= at
                  for n in self._names(eid)]
        return match_place(setting, places, others)

    def _words_through(self, seq: int) -> set[str]:
        """Every word the book has used in blocks 0..seq (cached, grown forward)."""
        done, words = getattr(self, "_used_words", (-1, set()))
        if seq < done:
            done, words = -1, set()
        for s in range(done + 1, seq + 1):
            words.update(self.book.blocks[s].words)
        self._used_words = (max(done, seq), words)
        return words

    def _invented_word(self, setting: str, at: int) -> str | None:
        """A capitalised word of the setting that the book hasn't used by block `at`: the model's memory."""
        used = None
        for w in setting.split():
            if w[:1].isupper() and not w.isupper() or (w.isupper() and len(w) > 1):
                for t in text.words(w):
                    if used is None:
                        used = self._words_through(at)
                    if t not in used and t.removesuffix("s") not in used and t + "s" not in used:
                        return w
        return None

    def _attach_settings(self, cands: list[Candidate]) -> list[Candidate]:
        """Checked settings move onto the events that survived; a setting whose event went is simply gone."""
        events = {c.cid: c for c in cands if c.kind == "event"}
        out = []
        for c in cands:
            if c.kind != "setting":
                out.append(c)
            elif (ev := events.get(c.data["event"])):
                if c.from_seq > ev.from_seq:   # the checker found the place only later: the event can't show it yet
                    self.stats["dropped: setting revealed later than its event"] += 1
                elif (w := self._invented_word(c.text, ev.from_seq)):
                    self.stats["dropped: setting names a word the book hasn't used"] += 1
                else:
                    place = self._place_for(c.text, ev.from_seq)
                    ev.data["setting"] = {"text": c.text, **({"place": place} if place else {})}
        return out

    @staticmethod
    def _family_role(kind, label, a, b):
        """The role a `family` tie states between a and b (None for other kinds and for labels that are not
        kinship). Two family ties are the same tie only when their roles match: cousins who marry keep both."""
        if kind != "family" or not a or not b:   # an end that matches no entity has no role to compare
            return None
        return kinship.role_key(label, a, b)

    def _current_tie(self, a: str, b: str, kind: str, label: str = "") -> dict | None:
        """The newest relation of this kind between a and b (either direction) that nothing replaces yet. For a
        `family` tie it must also have the same role after modifiers ("brother of" → "half-brother of"; not
        "cousin of" → "wife of"); a label that is not kinship ("related to") matches any."""
        replaced = {x for r in self.relations for x in r.get("replaces", [])}
        same = [r for r in self.relations if {r["src"], r["dst"]} == {a, b} and r.get("kind") == kind and r["id"] not in replaced]
        if kind == "family":
            new = self._family_role(kind, label, a, b)
            same = [r for r in same if new is None or (old := self._family_role(kind, r["label"], r["src"], r["dst"])) is None
                    or old == new]
        return same[-1] if same else None

    def _dedupe(self, cands: list[Candidate]) -> list[Candidate]:
        seen = {(e["id"], f["text"].casefold()) for e in self.entities.values() for f in e["facets"]}
        seen |= {ev["summary"].casefold() for ev in self.events}
        seen |= {(r["src"], r["dst"], r["label"].casefold()) for r in self.relations}
        out = []
        for c in cands:
            if c.kind in ("summary", "setting"):   # a summary may restate an event: that's what summaries do; many events share a place
                out.append(c)
                continue
            key = (("name", c.data["entity"], c.text.casefold()) if c.kind == "name"
                   else (c.data["src"], c.data["dst"], c.text.casefold()) if c.kind == "relation"
                   else (c.data["entity"], c.text.casefold()) if c.kind == "facet" else c.text.casefold())
            if key in seen:
                self.stats["dropped: duplicate"] += 1
                continue
            seen.add(key)
            out.append(c)
        kept = {c.cid for c in out}
        return [c for c in out if c.kind != "setting" or c.data.get("event") in kept]   # a dropped event's setting goes too

    def _copied(self, s: str) -> bool:
        return bool(text.copied_runs(s, self.book_shingles, MAX_COPY))

    def _fix_copies(self, cands: list[Candidate]) -> list[Candidate]:
        bad = [c for c in cands if self._copied(c.text)]
        if bad:
            self.on_phase("rephrase")
            out = self.llm.complete(SYSTEM, REPHRASE.format(
                items="\n".join(f'{c.cid}: "{c.text}"' for c in bad)), REPHRASE_SCHEMA)
            fixes = {i["id"]: " ".join(i["text"].split()) for i in out.get("items", [])}
            for c in bad:
                c.text = fixes.get(c.cid, c.text)
        keep = []
        for c in cands:
            if self._copied(c.text) or HINDSIGHT.search(c.text):
                self.stats["dropped: copies the book"] += 1
            else:
                keep.append(c)
        return keep

    def _claim_text(self, c: Candidate, chunk_start: int) -> str:
        name = lambda eid: self._names(eid)[0]  # noqa: E731
        n = c.from_seq - chunk_start + 1
        where = f"({c.kind}) " if c.kind in ("recap", "summary") else f"({c.kind}, cited at paragraph {n}) "
        if c.kind == "name":
            prof = self.current_profile(c.data["entity"]) or next(iter(self._current_facets(c.data["entity"])), None)
            return (f'(name, cited at paragraph {n}) {name(c.data["entity"])} is also called "{c.text}" in this passage'
                    f'\n    known: {prof["text"] if prof else "nothing yet"}')
        if c.kind == "facet" and c.data.get("profile"):
            known = "; ".join(c.data.get("known") or []) or "nothing yet"
            return f"(profile, cited at paragraph {n}) {name(c.data['entity'])}: {c.text}\n    known: {known}"
        if c.kind == "facet":
            return f"(fact, cited at paragraph {n}) {name(c.data['entity'])}: {c.text}"
        if c.kind == "relation":
            kind = f" ({c.data['kind']} tie)" if c.data.get("kind") else ""
            return f"{where}{name(c.data['src'])}, {c.text}, {name(c.data['dst'])}{kind}"
        if c.kind == "setting":
            return f'(setting, cited at paragraph {n}) The event "{c.data["event_text"]}" happens in: {c.text}'
        return where + c.text

    def _verify(self, cands: list[Candidate], passage: str, chunk_start: int) -> list[Candidate]:
        claims = "\n".join(f"{c.cid}: {self._claim_text(c, chunk_start)}" for c in cands)
        # Recaps and summaries legitimately draw on earlier chapters: show them, newest kept whole.
        chapters, used = [], 0
        for rc in reversed([r for r in self.recaps if r.get("scope") == "chapter"]):
            line = f"- {rc.get('title') or ''}: {rc['text']}"
            if used + len(line) > EARLIER_CHAPTERS:
                break
            chapters.append(line)
            used += len(line)
        checker = self.opts.check_llm or self.llm
        out = checker.complete(SYSTEM, VERIFY.format(recap=self.recap_text or "(none)", claims=claims,
                                                     bridge_note=("The passage was read with a few lines of the previous part as context. "
                                                                  "They are not part of the passage and support nothing: judge only on the passage.\n"
                                                                  if getattr(self, "_bridge", "") else ""),
                                                     chapters="\n".join(reversed(chapters)) or "(none)"),
                               VERIFY_SCHEMA, prefix=passage)
        verdicts = out.get("verdicts") if isinstance(out, dict) else None
        if not isinstance(verdicts, list):
            # No usable verdict (e.g. a declined request): keep nothing rather than keep unchecked claims.
            self.stats["dropped: not checked"] += len(cands)
            return []
        why: dict[str, tuple[str, str]] = {}
        for v in verdicts:
            if isinstance(v, dict) and v.get("verdict") in ("supported", "unsupported", "unsure"):
                why[str(v.get("id", "")).strip()] = (v["verdict"], " ".join(str(v.get("because", "")).split())[:300])
        bad = {cid for cid, (verdict, _) in why.items() if verdict == "unsupported"}
        # An "unsure" claim is kept (the checker could not point to a contradiction) but reported, so a
        # reader of the report can see what the text left open.
        for c in cands:
            if why.get(c.cid, ("",))[0] == "unsure":
                self.stats["kept: checker unsure"] += 1
                if len(self.unsure) < 500:
                    self.unsure.append({"kind": c.kind, "claim": self._claim_text(c, chunk_start), "because": why[c.cid][1]})
        # Facts that narrate a moment are right, but belong among events; a description is not a moment.
        moments = {str(x).strip() for x in out.get("moments") or []} - bad
        for cid in moments:
            c = next((c for c in cands if c.cid == cid and c.kind == "facet" and not c.data.get("profile")), None)
            if c and not DESCRIPTIVE.search(c.text):
                c.kind, c.data = "event", {"entities": [c.data["entity"]]}
                self.stats["facts moved to events"] += 1
        # A "tie" that is one action is not a tie; the action itself is the passage's event to report.
        acts = {c.cid for c in cands if c.kind == "relation" and c.cid in moments}
        self.stats["dropped: an action, not a tie"] += len(acts)
        for cid in acts:
            why[cid] = ("unsupported", "one action between the two, not a lasting tie")
        bad |= acts
        n = self._chunk_len
        for r in out.get("later") or []:
            c = next((c for c in cands if c.cid == str(r.get("id", "")).strip()), None)
            p = r.get("p")
            if c and c.cid not in bad and isinstance(p, int) and 1 <= p <= n:
                new_seq = chunk_start + p - 1
                if new_seq > c.from_seq:   # only ever later: moving a reveal later is spoiler-safe
                    c.from_seq = new_seq
                    c.evidence = sorted({*c.evidence, new_seq})
                    self.stats["moved later by fact-check"] += 1
        keep = [c for c in cands if c.cid not in bad]
        for c in cands:
            if c.cid in bad and len(self.rejected) < 500:
                self.rejected.append({"kind": c.kind, "claim": self._claim_text(c, chunk_start), "because": why[c.cid][1]})
        gone = [c for c in cands if c.cid in bad]
        settings = sum(1 for c in gone if c.kind == "setting")
        self.stats["dropped: setting not in the text"] += settings
        self.stats["dropped: not supported"] += len(gone) - settings
        return keep

    def chapter_title(self, chunk: Chunk) -> str:
        return self.book.chapters[chunk.chapter].title if chunk.chapter >= 0 else "Opening"

    def _commit_summary(self, chunk: Chunk) -> None:
        """The checked summary sentences become this passage's chapter recap, revealed at its end. When the
        model gave none (small models often answer a quiet passage with nothing or a bare label), the
        passage's own checked events, minor moments left out, stand in for it: a chapter never goes unsummarized."""
        parts, text_ = self.summary_parts, ""
        if not parts:
            parts = [ev["summary"] for ev in self.events[getattr(self, "_events_at_chunk_start", 0):] if ev.get("kind") != "minor"]
            if parts:
                self.stats["chapter recap from events"] += 1
        for part in parts:
            if len(text_) + len(part) + 1 > 2000:
                break
            text_ = f"{text_} {part}".strip()
        # Revealed at the chapter's end, not in the next chapter when the chapter closes on a short line (recap_ends).
        from_seq = recap_ends.end_block(self.book, self._eligible, chunk.end)
        if not text_ or from_seq is None:
            return
        self.recaps.append({"id": self._next_id(f"{self.key}.chapter"), "from": self.anchor(from_seq),
                            "text": text_, "evidence": [self.anchor(from_seq)],
                            "scope": "chapter", "title": self.chapter_title(chunk)[:120]})
        self.summary_text = text_
        self.stats["chapter recaps"] += 1

    def _matter(self) -> tuple[set[int], set[int]]:
        """(publication matter, story uses): the book's title page, imprint, dedication and licence, and the
        blocks that count as a use of a name outside it (`identity_repair.front_blocks`, one rule for the
        generator and the repair)."""
        if getattr(self, "_matter_sets", None) is None:
            from . import identity_repair
            front = identity_repair.front_blocks(self.book.blocks, self.book.chapters)
            self._matter_sets = (front, identity_repair.story_uses(self.book.blocks, self.book.chapters, front))
        return self._matter_sets

    def _off_front(self, name: str, at: int, chunk: Chunk) -> int | None:
        """Where a new entity may be introduced: `at`, or, when that is publication matter, the first block of
        the part that uses the name in the story. None when the part's only evidence is the book's credits (an
        author on the title page, a dedicatee, a licence): not cast. A name first used there and later in the story
        is introduced at the story use."""
        front, story = self._matter()
        if at not in front:
            return at
        words = text.words(name)
        return next((q for q in range(chunk.start, chunk.end + 1) if q in story and self._has(q, words)), None)

    def _another_persons(self, eid: str, name: str) -> bool:
        """True when `name` is not another name for the entry `eid`: a full personal name that conflicts with
        the entry's own (`merge.two_people`), or a bare given name that opens another entry's full name while
        the entry has no name with that first word."""
        if self._type(eid) != "person":
            return False
        own = self._names(eid)
        if any(name in pair for pair in merge.two_people([*own, name])):
            return True
        core = merge.core(name)
        if len(core) == 1 and not merge._titles(name) and merge.clean(name) and name[:1].isupper():
            if any(merge.core(n)[:1] == core for n in own):
                return False
            return any(o != eid and self._type(o) == "person" and any(
                       len(merge.core(n)) > 1 and merge.core(n)[0] == core[0] and merge._full_personal(n) for n in self._names(o))
                       for o in self._ids())
        return False

    def _add_name(self, eid: str, name: str, kind: str, seq: int) -> None:
        e = self.entities[eid]
        if any(n["value"].casefold() == name.casefold() for n in e["names"]):
            return
        if e["type"] == "person" and bare_kin_word(name):
            self.stats[KIN_NOT_NAME] += 1
            return
        mine = self._core(name)
        if any(o != eid and any(self._core(n) == mine and merge.compatible(name, n) for n in self._names(o))
               for o in self._ids() if self._type(o) == e["type"]):
            self.stats["dropped: name belongs to another entry"] += 1
            return
        if self._another_persons(eid, name):
            self.stats[ANOTHER_PERSON] += 1
            return
        if e["type"] == "person":
            start, end = getattr(self, "scope_start", 0), min(len(self.book.blocks), seq + 2)
            near = [self.book.blocks[q].raw for q in range(max(start, seq - 1), end)]
            # Any sentence read so far that names the two apart settles it, not only the cited paragraph's.
            said = [b.raw for b in self.book.blocks[start:end] if name in b.raw] if merge._titles(name) else []
            # A titled surname beside the entry's own full name with that surname ("Mrs. Westenra" for "Lucy
            # Westenra"): wherever the book, read so far, uses it for someone's relative ("her mother Mrs.
            # Westenra"), even in an earlier part and with none of the entry's names in that sentence, it is
            # a relative's (`merge.relatives_titled`; an entry holding no such full name is judged as before).
            own_names = [n["value"] for n in e["names"]]
            titled_here = name in merge.relatives_titled([*own_names, name])
            if titled_here:
                near = near + [b.raw for b in self.book.blocks[:end] if name in b.raw]
            bare = len(text.words(name)) == 1 and not merge._titles(name)
            if bare and names_beside_own(name, own_names, near):
                self.stats[ANOTHER_PERSON] += 1   # "Jack" beside "Arthur" in the cited paragraph
                return
            if names_a_relative(name, near + [f["text"] for f in e.get("facets", [])], titled_here) or \
                    names_two_people(name, own_names, said):
                # The checker passed "Mrs. Westenra" for Lucy, whose own notes call her "daughter of Mrs. Westenra".
                self.stats["dropped: name of a relative"] += 1
                return
        words = text.words(name)
        if len(words) == 1 and e["type"] == "person" and words[0] in self._family():
            # "Harker" is Jonathan and Mina alike: a family name says nothing about who this is.
            self.stats["dropped: family surname, not a name"] += 1
            return
        at = self.name_seq(name, max(seq, self.entity_from[eid]), eid)
        if at is None:
            self.stats[NAME_LATER] += 1   # the book uses it only past the text indexed so far
            return
        snapped = self.snap_forward(at)
        if snapped is None:
            return
        e["names"].append({"value": name, "kind": kind if kind in ("alias", "title", "nickname", "primary")
                           else "alias", "from": self.anchor(snapped)})

    def _next_id(self, prefix: str) -> str:
        self.counters[prefix] += 1
        return f"{prefix}.{self.counters[prefix]}"

    def _commit(self, c: Candidate) -> None:
        from_seq = self.snap_forward(c.from_seq)
        if from_seq is None:
            self.stats["dropped: no anchor"] += 1
            return
        if c.kind == "name":
            e = c.data["entity"]
            if e in self.entities:
                self._add_name(e, c.text, self._name_kind(e, c.text), c.from_seq)
            return
        evidence = [self.anchor(s) for s in sorted({self.snap_forward(e) for e in c.evidence} - {None})]
        if c.kind == "summary":
            self.summary_parts.append(c.text)
            return
        if c.kind == "recap":
            # The story so far, like a chapter recap, is revealed at its chapter's end (recap_ends).
            at = recap_ends.end_block(self.book, self._eligible, c.from_seq)
            if at is not None and at < from_seq:
                from_seq = at
                evidence = [self.anchor(s) for s in sorted({min(at, x) for x in
                                                            ({self.snap_forward(e) for e in c.evidence} - {None})})]
            self.recaps.append({"id": self._next_id(f"{self.key}.recap"), "from": self.anchor(from_seq),
                                "text": c.text, "evidence": evidence})
            self.recap_text = c.text
            self.stats["recaps"] += 1
            return
        item = {"from": self.anchor(from_seq), "basis": c.data.get("basis", "stated"), "evidence": evidence}
        replaces = c.data.get("replaces")
        if replaces and ((self.item_kind.get(replaces) == c.kind and self.item_seq[replaces] <= from_seq)
                         or self.prior_items.get(replaces) == c.kind):   # earlier books always come first
            item["replaces"] = [replaces]
        if c.kind == "facet":
            eid = c.data["entity"]
            profile = {"kind": "profile"} if c.data.get("profile") else {}
            item = {"id": self._next_id(f"{self.key}.{eid}"), **profile, **item, "text": c.text}
            self.entities[eid]["facets"].append(item)
            self.item_seq[item["id"]], self.item_kind[item["id"]] = from_seq, "facet"
            self.added.append({"kind": "facet", "id": item["id"], "entity": eid,
                               "name": self._names(eid)[0], "text": c.text})
            self.stats["profiles" if profile else "facets"] += 1
        elif c.kind == "relation":
            item = {"id": self._next_id(f"{self.key}.rel"), "src": c.data["src"], "dst": c.data["dst"],
                    "label": c.text, **item, **({"kind": c.data["kind"]} if c.data.get("kind") else {})}
            if item.get("replaces"):
                self.stats["ties replaced by a newer one"] += 1
            self.relations.append(item)
            self.item_seq[item["id"]], self.item_kind[item["id"]] = from_seq, "relation"
            self.added.append({"kind": "relation", "id": item["id"], "src": self._names(c.data["src"])[0],
                               "dst": self._names(c.data["dst"])[0], "text": c.text})
            self.stats["relations"] += 1
        else:
            self.events.append({"id": self._next_id(f"{self.key}.ev"), "from": item["from"], "summary": c.text,
                                "entities": c.data["entities"], "evidence": item["evidence"],
                                **({"kind": c.data["kind"]} if c.data.get("kind") else {}),
                                **({"setting": c.data["setting"]} if c.data.get("setting") else {})})
            self.added.append({"kind": "event", "id": self.events[-1]["id"], "text": c.text,
                               **({"setting": c.data["setting"]["text"]} if c.data.get("setting") else {}), **({"weight": c.data["kind"]} if c.data.get("kind") else {})})
            self.stats["events"] += 1
            if c.data.get("kind") == "turn":
                self.stats["turning points"] += 1
            if c.data.get("setting"):
                self.stats["event settings"] += 1
                if c.data["setting"].get("place"):
                    self.stats["settings linked to a place"] += 1

    # ---- output ----------------------------------------------------------------------------

    def index(self, complete: bool, through_seq: int) -> dict:
        through = self.snap_back(through_seq)
        item_seqs = [self.seq_of[a] for a in self._all_from()]
        through = max([s for s in [through, *item_seqs] if s is not None])
        self.anchor(through)
        anchors = [{"id": self.anchors[s], "fp": self.book.blocks[s].fingerprint, "seq": s}
                   for s in sorted(self.anchors) if s <= through]
        epub_bytes = self.epub_path.read_bytes()
        doc = {
            "lorekeeper": "0.1",
            "kind": "index",
            "bookKind": self.kind.kind,
            "id": self.opts.index_id or (f"{self.opts.series_id}.{self.key}" if self.opts.series_id else self.key),
            "work": {"title": self.book.title or self.key, "authors": self.book.authors or ["Unknown"],
                     "language": self.book.language or "und"},
            "editions": [{"textHash": text.text_hash(b.words for b in self.book.blocks),
                          "fileHash": hashlib.sha256(epub_bytes).hexdigest(),
                          "label": self.epub_path.name, "builtFrom": True}],
            "coverage": {"complete": complete, "through": self.anchors[through]},
            "provenance": {
                "generator": {"name": "lorekeeper-generate", "version": GENERATOR_VERSION,
                              "model": self.llm.name, "promptSet": PROMPT_VERSION},
                "contributors": [{"name": f"{self.llm.name} via lorekeeper-generate", "role": "generator"}],
                "review": [{"by": "lorekeeper-generate", "date": self.created[:10], "status": "unreviewed"}],
                "created": self.created,
                "updated": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                "license": self.opts.license,
            },
            "anchors": anchors,
            "entities": sorted(self._kept_entities(), key=lambda e: (self.entity_from[e["id"]], e["id"])),
            "relations": self.relations,
            "events": self._events_out(self._kept_entities()),
            "recaps": self.recaps,
        }
        if self.opts.series_id:
            doc["series"] = {"id": self.opts.series_id, "book": self.key}
        return doc

    def _kept_entities(self) -> list[dict]:
        """Entities worth publishing: anything described or referenced; at deep depth, everything."""
        if self.opts.depth == "deep":
            return list(self.entities.values())
        used = {r[k] for r in self.relations for k in ("src", "dst")} | {x for ev in self.events for x in ev["entities"]}
        return [e for e in self.entities.values() if e["facets"] or e["id"] in used]

    def _events_out(self, kept: list[dict]) -> list[dict]:
        """The events as written: a place link to an entity that isn't published goes (the text stays)."""
        ids = {e["id"] for e in kept}
        out = []
        for ev in self.events:
            st = ev.get("setting")
            if st and st.get("place") and st["place"] not in ids:
                ev = {**ev, "setting": {k: v for k, v in st.items() if k != "place"}}
            out.append(ev)
        return out

    def _all_from(self) -> list[str]:
        kept = self._kept_entities()
        out = [e["from"] for e in kept]
        out += [n["from"] for e in kept for n in e["names"]]
        out += [f["from"] for e in kept for f in e["facets"]]
        out += [x["from"] for x in [*self.relations, *self.events, *self.recaps]]
        return out

    # ---- resume ----------------------------------------------------------------------------

    def state(self) -> dict:
        return {"chunk_mode": self.opts.chunk_mode, "done": self.done, "recap": self.recap_text, "summary": self.summary_text, "stats": dict(self.stats),
                "counters": dict(self.counters), "created": self.created,
                "entity_from": self.entity_from, "item_seq": self.item_seq, "item_kind": self.item_kind}

    def restore(self, index: dict, state: dict) -> None:
        self.anchors = {a["seq"]: a["id"] for a in index["anchors"]}
        self.seq_of = {v: k for k, v in self.anchors.items()}
        self.entities = {e["id"]: e for e in index["entities"]}
        self.relations, self.events, self.recaps = index["relations"], index["events"], index["recaps"]
        self.done, self.recap_text = state["done"], state["recap"]
        self.summary_text = state.get("summary", "")
        self.stats, self.counters = Counter(state["stats"]), Counter(state["counters"])
        self.created, self.entity_from = state["created"], state["entity_from"]
        self.item_seq, self.item_kind = state["item_seq"], state["item_kind"]


NON_STORY_NOTICE = "building a story index for a {kind} book; {kind} extraction comes in a later phase"


def _settle_kind(gen: "Generator", book: Book, llm: LLM, opts: Options, out: Path, resume: bool, log) -> None:
    """Decide the book kind once per run: chosen, kept from the run being resumed, or inferred (model last)."""
    prev = json.loads(out.read_text()).get("bookKind") if resume and not opts.book_kind and out.exists() else None
    if opts.book_kind:
        pass
    elif prev:
        gen.kind = bookkind.Inference(prev, "resumed", "kept from the run being resumed")
    else:
        gen.kind = bookkind.infer(book, llm)
    # A model's reason may know the book, and the Runs monitor shows the log while discoveries are hidden:
    # the reason stays in the .report for that basis.
    why = "" if gen.kind.basis == "model" else f": {gen.kind.why}"
    log(f"book kind: {gen.kind.kind} ({gen.kind.basis}{why})")
    if gen.kind.kind != "fiction":
        log(NON_STORY_NOTICE.format(kind=gen.kind.kind))


def _keep_ids(out: Path, opts: Options, log) -> None:
    """Give the finished index the ids the version it replaces used for the same things (a renaming only)."""
    doc = json.loads(out.read_text())
    if not stableids.same_edition(doc, opts.previous):
        log("kept ids: the earlier version is another edition of the book, so no ids were kept")
        return
    doc, report = stableids.stabilize(doc, opts.previous, prior=opts.prior, distinct=opts.distinct)
    out.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    log(stableids.line(report))


def run(book: Book, llm: LLM, opts: Options, epub_path: str | Path, out: str | Path,
        resume: bool = False, log: Callable[[str], None] = print,
        on_event: Callable[[dict], None] | None = None,
        should_stop: Callable[[], bool] | None = None) -> dict:
    """Generate (or resume) an index, writing it and a sidecar state file after every chunk.

    on_event receives structured progress for UIs (start, chunk, phase, chunk_done, recap, stopped).
    should_stop is polled between chunks; a stopped run can be continued with resume=True.
    """
    emit = on_event or (lambda e: None)
    out = Path(out)
    state_path = out.with_suffix(out.suffix + ".state")
    gen = Generator(book, llm, opts, epub_path, log)
    gen.on_phase = lambda phase: emit({"type": "phase", "phase": phase})
    if should_stop is not None and hasattr(llm, "cancel"):
        llm.cancel = should_stop   # stop mid-call, not just between chunks
    if resume and out.exists() and state_path.exists():
        gen.restore(json.loads(out.read_text()), json.loads(state_path.read_text()))
        log(f"resuming: {len(gen.done)} chunks already done")

    chunks = gen.chunks()
    if not chunks:
        raise ValueError("nothing to process: check --chapters against `lorekeeper toc`")
    gen.scope_start = chunks[0].start   # names are introduced no earlier than the indexed text
    full_book = opts.chapters is None or opts.whole_story
    total_t = time.time()
    words = lambda c: sum(len(book.blocks[s].words) for s in range(c.start, c.end + 1))  # noqa: E731
    usage = getattr(llm, "usage", None)
    emit({"type": "start", "chunks": len(chunks), "done": sum(c.key in gen.done for c in chunks),
          "words": sum(words(c) for c in chunks), "words_done": sum(words(c) for c in chunks if c.key in gen.done)})
    _settle_kind(gen, book, llm, opts, out, resume, log)
    stopped = False
    for i, chunk in enumerate(chunks):
        if chunk.key in gen.done:
            continue
        if should_stop and should_stop():
            stopped = True
            break
        title = book.chapters[chunk.chapter].title if chunk.chapter >= 0 else "front matter"
        log(f"[{i + 1}/{len(chunks)}] {title}")
        emit({"type": "chunk", "index": i, "chunks": len(chunks), "chapter": title,
              "start": chunk.start, "end": chunk.end, "words": words(chunk)})
        t0 = time.time()
        stats_before = (gen.stats["recaps"], gen.stats["chapter recaps"])
        try:
            delta = gen.process(chunk)
        except Cancelled:
            # Nothing from this chunk was written; resume redoes it from the last checkpoint.
            stopped = True
            break
        added = gen.added
        if (gen.stats["recaps"], gen.stats["chapter recaps"]) != stats_before:
            emit({"type": "recap", "chapter": title, "text": gen.recap_text,
                  "summary": gen.summary_text if gen.stats["chapter recaps"] > stats_before[1] else None})
        complete = full_book and i + 1 == len(chunks)
        doc = gen.index(complete, chunk.end)
        out.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
        state_path.write_text(json.dumps(gen.state(), indent=2))
        emit({"type": "chunk_done", "index": i, "chunks": len(chunks), "seconds": round(time.time() - t0, 1),
              "words": words(chunk), "delta": delta, "stats": dict(gen.stats), "added": added,
              "usage": dict(usage.__dict__) if usage else None})
    if stopped:
        log("stopped; run again with resume to continue")
        emit({"type": "stopped"})
    if not out.exists():   # stopped before the first chunk finished
        return {"model": llm.name, "chunks": len(chunks), "stopped": True, "seconds": 0,
                "stats": {}, "validation_errors": [], "usage": None}

    if not stopped and opts.previous:
        _keep_ids(out, opts, log)
    doc = json.loads(out.read_text())
    errors = [str(e) for e in validate.check_index(doc) + validate.check_against_book(doc, book.blocks, chapters=book.chapters)
              if e.level == "error"]
    usage = getattr(llm, "usage", None)
    report = {"model": llm.name, "chunks": len(chunks), "stopped": stopped, "bookKind": gen.kind.as_dict(),
              "seconds": round(time.time() - total_t),
              "stats": dict(gen.stats), "validation_errors": errors, "rejected": gen.rejected, "unsure": gen.unsure,
              "usage": usage.__dict__ if usage else None}
    out.with_suffix(out.suffix + ".report").write_text(json.dumps(report, indent=2) + "\n")
    return report
