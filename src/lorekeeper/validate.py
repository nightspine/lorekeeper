"""Index validation: schema plus the mechanical rules of SPEC.md §6 and §10.

Checks that need only the index run always. Checks that need the book text
(anchor resolution, verbatim-quote limits) run when blocks are supplied.
Cross-book checks run when a series and its other indexes are supplied.
"""

from __future__ import annotations

import dataclasses
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from functools import cache
from importlib import resources
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from . import anchors as anchor_mod
from . import chapters as chapters_mod
from . import merge
from . import text
from .epub import Block

MAX_VERBATIM_WORDS = 8


@dataclass(frozen=True)
class Issue:
    level: str  # "error" | "warning"
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.level}: {self.where}: {self.message}"


def _schema_dir() -> Path:
    packaged = resources.files("lorekeeper") / "schema"
    if packaged.is_dir():
        return Path(str(packaged))
    return Path(__file__).resolve().parents[2] / "schema"


@cache
def schema(name: str) -> dict:
    return json.loads((_schema_dir() / f"{name}.schema.json").read_text())


@cache
def _registry() -> Registry:
    """Every schema under its $id, so one schema can $ref another ("index.schema.json#/$defs/sha256")."""
    reg = Registry()
    for p in sorted(_schema_dir().glob("*.schema.json")):
        doc = json.loads(p.read_text())
        reg = reg.with_resource(doc["$id"], Resource.from_contents(doc))
    return reg


def check_schema(doc, name: str, definition: str | None = None) -> list[Issue]:
    """Validate doc against schema/<name>.schema.json, or against one of its $defs."""
    root = schema(name)
    target = {"$ref": f"{root['$id']}#/$defs/{definition}"} if definition else root
    v = Draft202012Validator(target, registry=_registry(),
                             format_checker=Draft202012Validator.FORMAT_CHECKER)
    return [Issue("error", "/" + "/".join(str(p) for p in e.absolute_path), e.message)
            for e in sorted(v.iter_errors(doc), key=lambda e: list(e.absolute_path))]


def _items(index: dict):
    """Yield (kind, where, item) for every gated item in an index."""
    for i, e in enumerate(index.get("entities", [])):
        yield "entity", f"entities[{i}]", e
        for j, n in enumerate(e.get("names", [])):
            yield "name", f"entities[{i}].names[{j}]", n
        for j, f in enumerate(e.get("facets", [])):
            yield "facet", f"entities[{i}].facets[{j}]", f
    for i, r in enumerate(index.get("relations", [])):
        yield "relation", f"relations[{i}]", r
    for i, ev in enumerate(index.get("events", [])):
        yield "event", f"events[{i}]", ev
    for i, rc in enumerate(index.get("recaps", [])):
        yield "recap", f"recaps[{i}]", rc


def check_index(index: dict, prior: list[dict] | None = None) -> list[Issue]:
    """Rules that need only this index (and, for series, the indexes of earlier books).

    prior=None means the earlier books were not supplied, so references that
    could point into them are downgraded to warnings.
    """
    issues = check_schema(index, "index")
    if issues:
        return issues
    unknown_prior = "series" in index and prior is None
    prior = prior or []

    ords: dict[str, int] = {}
    for i, a in enumerate(index["anchors"]):
        if a["id"] in ords:
            issues.append(Issue("error", f"anchors[{i}]", f"duplicate anchor id {a['id']!r}"))
        ords[a["id"]] = i
    seqs = [a["seq"] for a in index["anchors"] if "seq" in a]
    if seqs != sorted(seqs) or len(set(seqs)) != len(seqs):
        issues.append(Issue("error", "anchors", "seq hints must be strictly increasing"))

    def ref(where: str, anchor: str) -> int | None:
        if anchor not in ords:
            issues.append(Issue("error", where, f"unknown anchor {anchor!r}"))
            return None
        return ords[anchor]

    through = ref("coverage.through", index["coverage"]["through"])
    if index["coverage"]["complete"] and through is not None and through != len(ords) - 1:
        issues.append(Issue("error", "coverage.through", "a complete index must cover through its last anchor"))

    prior_entities = {e["id"] for p in prior for e in p.get("entities", [])}
    prior_items = {x["id"]: k for p in prior for k, _, x in _items(p) if k in ("facet", "relation")}
    profiles = {x["id"] for p in [*prior, index] for k, _, x in _items(p) if k == "facet" and x.get("kind") == "profile"}
    # Arcs (§4.6): an arc replaces only an earlier arc of the same entity in the same book.
    own_arcs = {f["id"]: e["id"] for e in index["entities"] for f in e.get("facets", [])
                if f.get("kind") == "arc"}
    prior_arcs = {f["id"] for p in prior for e in p.get("entities", []) for f in e.get("facets", [])
                  if f.get("kind") == "arc"}
    entity_from = {e["id"]: ords.get(e["from"]) for e in index["entities"]}
    types = {**{e["id"]: e["type"] for p in prior for e in p.get("entities", [])},
             **{e["id"]: e["type"] for e in index["entities"]}}
    owner = {f["id"]: e["id"] for e in index["entities"] for f in e.get("facets", [])}
    item_kind: dict[str, str] = {}
    item_from: dict[str, int | None] = {}

    for kind, where, item in _items(index):
        if kind in ("entity", "name"):
            continue
        if item["id"] in item_kind or item["id"] in prior_items:
            issues.append(Issue("error", where, f"duplicate item id {item['id']!r}"))
        item_kind[item["id"]] = kind
        item_from[item["id"]] = ords.get(item["from"])

    for kind, where, item in _items(index):
        f = ref(f"{where}.from", item["from"])
        if f is None:
            continue
        if through is not None and f > through:
            issues.append(Issue("error", where, "revealed after coverage.through"))
        for k, ev in enumerate(item.get("evidence", [])):
            e = ref(f"{where}.evidence[{k}]", ev)
            if e is not None and e > f:
                issues.append(Issue("error", f"{where}.evidence[{k}]",
                                    f"evidence {ev!r} comes after the reveal point {item['from']!r}"))
        if kind == "entity":
            parts = [ords.get(x["from"]) for x in item["names"] + item["facets"]]
            if not item["names"] and item["id"] not in prior_entities:
                issues.append(Issue("warning" if unknown_prior else "error", where,
                                    "entity has no names"))
            if any(p is not None and p < f for p in parts):
                issues.append(Issue("error", where, "a name or facet is revealed before the entity"))
            if item["names"] and min(ords.get(n["from"], f) for n in item["names"]) != f \
                    and item["id"] not in prior_entities:
                issues.append(Issue("error", where, "entity.from must equal its earliest name"))
        if kind in ("relation", "event"):
            targets = [item["src"], item["dst"]] if kind == "relation" else item["entities"]
            for t in targets:
                if t in entity_from:
                    tf = entity_from[t]
                    if tf is not None and tf > f and t not in prior_entities:
                        issues.append(Issue("warning" if unknown_prior else "error", where,
                                            f"references {t!r} before it is revealed"))
                elif t not in prior_entities:
                    issues.append(Issue("warning" if unknown_prior else "error", where,
                                        f"unknown entity {t!r}"))
        if kind == "event" and "place" in item.get("setting", {}):
            pid = item["setting"]["place"]
            if pid not in types:
                issues.append(Issue("warning" if unknown_prior else "error", f"{where}.setting.place",
                                    f"unknown entity {pid!r}"))
            elif types[pid] != "place":
                issues.append(Issue("error", f"{where}.setting.place", f"{pid!r} is not a place"))
            elif pid in entity_from and entity_from[pid] is not None and entity_from[pid] > f \
                    and pid not in prior_entities:
                issues.append(Issue("warning" if unknown_prior else "error", f"{where}.setting.place",
                                    f"references {pid!r} before it is revealed"))
        is_arc = kind == "facet" and item.get("kind") == "arc"
        for r in item.get("replaces", []):
            if r == item["id"]:
                issues.append(Issue("error", where, "an item cannot replace itself"))
                continue
            if kind == "facet" and (is_arc or r in own_arcs or r in prior_arcs):
                problem = _arc_replacement(r, owner[item["id"]], is_arc, own_arcs, prior_arcs,
                                           r in item_kind or r in prior_items)
                if problem:
                    issues.append(Issue("error", where, problem))
            elif kind == "facet" and (r in profiles) != (item.get("kind") == "profile") and (r in item_kind or r in prior_items):
                issues.append(Issue("warning", where, "a profile should replace only profiles, and details only details"))
            if r in item_kind:
                if item_kind[r] != kind:
                    issues.append(Issue("error", where, f"{kind} cannot replace {item_kind[r]} {r!r}"))
                elif (item_from[r] or 0) > f:
                    issues.append(Issue("error", where, f"replaces {r!r}, which is revealed later"))
            elif r in prior_items:
                if prior_items[r] != kind:
                    issues.append(Issue("error", where, f"{kind} cannot replace {prior_items[r]} {r!r}"))
            else:
                issues.append(Issue("warning" if unknown_prior else "error", where,
                                    f"replaces unknown item {r!r}"))
    return issues


def _arc_replacement(r: str, entity: str, is_arc: bool, own_arcs: dict[str, str],
                     prior_arcs: set[str], known: bool) -> str | None:
    """Why a facet may not replace `r` under the arc rules of §4.6, or None when it may."""
    if not is_arc:
        return f"only an arc can replace the arc {r!r}"
    if r in prior_arcs:
        return f"an arc cannot replace {r!r}, an arc of another book"
    if r in own_arcs:
        return None if own_arcs[r] == entity else f"an arc cannot replace {r!r}, an arc of another entity"
    return f"an arc can replace only arcs, not {r!r}" if known else None   # unknown: reported below


# ---- first uses of names (shared by the name check, `registry.spoiler_gate` and `repair`) -------------------

# A toc section that lists the book rather than telling it: a table of contents, a list of the people in it.
_CONTENTS_TITLE = re.compile(r"\bcontents\b", re.I)                    # only before the first story chapter
_CONTENTS_EXACT = re.compile(r"^(?:table\s+of\s+)?contents\W*$", re.I)  # anywhere
_CAST_TITLE = re.compile(r"dramatis\s+person|cast\s+of\s+characters|list\s+of\s+characters|"
                         r"^(?:principal\s+)?characters\W*$", re.I)
CONTENTS_LINE_WORDS = 20      # a contents line is short
CONTENTS_RUN = 3              # at least this many chapter lines in a row make a contents list
PROSE_WORDS = 40              # without a toc, a contents list is looked for only before the first block this long


def _title_start(c) -> tuple[str, int]:
    return (c["title"], c["start"]) if isinstance(c, dict) else (c.title, c.start)


def counts_as_use(blocks: list[Block], chapters=None) -> set[int]:
    """The seqs of the blocks that may hold a name's first use: every block except a table of contents or a
    cast list. Title page, dedication, an author's note and the like still count: they are read.

    Skipped:
    1. The blocks of a toc section titled as a contents or a cast list ("Contents", "Table of Contents",
       "Dramatis Personae"; a title merely holding "contents" only before the first story chapter), limited to
       the spine document the section starts in, since such a section often runs on into the next document.
    2. A contents list with no toc entry of its own: before the first story chapter (the first toc entry that
       `chapters.classify` calls a chapter or a divider; without a toc, the first block of more than
       `PROSE_WORDS` words), a run of short lines that read as headings (`chapters.classify` chapter, divider or
       named) holding at least `CONTENTS_RUN` chapter lines, plus a short "Contents" heading just before it. The
       run ends before a chapter line whose number drops with no divider between (the first chapter's own
       heading right after the list).
    `chapters` is the book's toc in reading order (`epub.Chapter`s or dicts with `title` and `start`), or None.
    """
    toc = sorted((_title_start(c) for c in (chapters or [])), key=lambda t: t[1])
    n = len(blocks)
    first_story = next((s for t, s in toc if chapters_mod.classify(t or "") in ("chapter", "divider")),
                       n if toc else next((b.seq for b in blocks if len(b.words) > PROSE_WORDS), n))
    skip: set[int] = set()
    for k, (title, start) in enumerate(toc):
        t = (title or "").strip()
        if not (_CAST_TITLE.search(t) or _CONTENTS_EXACT.match(t) or (start < first_story and _CONTENTS_TITLE.search(t))):
            continue
        end = toc[k + 1][1] if k + 1 < len(toc) else n
        if not 0 <= start < n:
            continue
        spine = blocks[start].spine
        skip.update(b.seq for b in blocks[start:max(start, min(end, n))] if b.spine == spine)

    def heading_kind(b: Block) -> str | None:
        if len(b.words) > CONTENTS_LINE_WORDS:
            return None
        kind = chapters_mod.classify(b.raw)
        return kind if kind in ("chapter", "divider", "named") else None

    i = 0
    while i < min(first_story, n):
        if heading_kind(blocks[i]) is None:
            i += 1
            continue
        j = i
        lines = 0
        last = None           # the previous line's chapter number; a drop with no divider is the first chapter's own heading
        while j < min(first_story, n) and (kind := heading_kind(blocks[j])) is not None:
            if kind == "chapter":
                num = chapters_mod.own_number(blocks[j].raw)
                if num is not None and last is not None and num <= last and lines >= CONTENTS_RUN:
                    break
                last = num if num is not None else last
                lines += 1
            elif kind == "divider":
                last = None
            j += 1
        if lines >= CONTENTS_RUN:
            skip.update(range(i, j))
            if i > 0 and len(blocks[i - 1].words) <= 3 and _CONTENTS_TITLE.search(blocks[i - 1].raw):
                skip.add(i - 1)
        i = j
    return {b.seq for b in blocks} - skip


def first_use_of(names: list[list[str]], blocks: list[Block], uses: set[int]) -> dict[tuple, int | None]:
    """For each name (its `text.words`), the first block in `uses` whose words hold it as a contiguous run,
    else None. One pass over the book with a trie of the names' words: the cost is the book's words times the
    longest match actually present, however many names (or names sharing a first word) there are."""
    root: list = [{}, None, False]       # [children, first seq, ends a name]
    wanted: dict[tuple, list] = {}
    for nw in names:
        key = tuple(nw)
        if not key or key in wanted:
            continue
        node = root
        for w in key:
            node = node[0].setdefault(w, [{}, None, False])
        node[2] = True
        wanted[key] = node
    pending = len({id(v) for v in wanted.values()})
    for b in blocks:
        if not pending:
            break
        if b.seq not in uses:
            continue
        ws = b.words
        for i in range(len(ws)):
            node = root[0].get(ws[i])
            j = i
            while node is not None:
                if node[2] and node[1] is None:
                    node[1] = b.seq
                    pending -= 1
                j += 1
                node = node[0].get(ws[j]) if j < len(ws) else None
    return {k: v[1] for k, v in wanted.items()}


def first_uses(index: dict, blocks: list[Block], chapters=None, uses: set[int] | None = None) -> dict[tuple, int | None]:
    """`{tuple(name words): seq or None}` for every name of every entity of `index`: the first block that counts
    as a use (`counts_as_use`) holding the name's `text.words` as a contiguous run; None when the story text never
    uses it. A name with no words is left out."""
    if uses is None:
        uses = counts_as_use(blocks, chapters)
    return first_use_of([text.words(nm.get("value", "")) for e in index.get("entities", [])
                         for nm in e.get("names", [])], blocks, uses)


# ---- relative uses: "son of Lord Godalming" names the father, not the son -------------------------------------

# Words that put a name on somebody else ("her mother Mrs. Westenra", "daughter of Mrs. Westenra"). The generator's
# `generate.KIN_WORDS` is the same list (`generate.TIE_WORDS` plus these), tested equal.
RELATIVE_WORDS = ("wife", "husband", "fiancé", "fiancée", "betrothed", "intended", "engaged", "married", "widow",
                  "widower", "bride", "groom", "lover", "mistress", "mother", "father", "parents", "son", "daughter",
                  "brother", "sister", "uncle", "aunt", "nephew", "niece", "cousin", "heir",
                  "grandmother", "grandfather", "stepmother", "stepfather", "servant", "maid", "master")
RELATIVE_KINDS = ("person", "creature")     # only these have relatives a name could belong to
# A full stop after one of these (or after a single letter, an initial) does not end a sentence.
_ABBREVIATIONS = {"mr", "mrs", "ms", "dr", "st", "hon", "prof", "rev", "capt", "col", "gen", "lt", "sgt", "sr", "jr",
                  "mme", "mlle", "messrs", "esq", "no", "vol"}


def kin_phrase(name: str, texts, kin=RELATIVE_WORDS, kin_first=None) -> bool:
    """True when any of `texts` uses `name` in a kin phrase, for a relative or companion of someone ("her mother
    Mrs. Westenra", "daughter of Mrs. Westenra", "Mrs. Westenra's daughter"). `generate.names_a_relative` is this."""
    words = "|".join(sorted(kin, key=len, reverse=True))
    first = "|".join(sorted(kin if kin_first is None else kin_first, key=len, reverse=True))   # "his <kin>, Name"
    n = re.escape(name)
    pats = (rf"\b(?:her|his|their|its|my|your|our)\s+(?:{first})s?\s*,?\s+{n}(?![\w'’])",
            rf"\b(?:{words})s?\s+(?:of|to)\s+(?:the\s+late\s+)?{n}(?![\w'’])",
            rf"(?<![\w'’]){n}['’]s\s+(?:{words})\b")
    return any(re.search(p, t, re.I) for t in texts if t for p in pats)


def sentences(raw: str) -> list[str]:
    """A block's text cut into sentences, at . ! or ? before a space, except after a title abbreviation or an
    initial ("Mr. Holmwood", "the Hon. Arthur", "J. Harker"). A cut missed only joins two sentences."""
    out, start = [], 0
    for m in re.finditer(r"[.!?][”’\"')\]]*\s+", raw or ""):
        before = re.search(r"([A-Za-z]+)\.$", raw[start:m.start() + 1])
        if before and (before[1].lower() in _ABBREVIATIONS or len(before[1]) == 1):
            continue
        out.append(raw[start:m.end()].strip())
        start = m.end()
    if (raw or "")[start:].strip():
        out.append(raw[start:].strip())
    return out


def _holds(sent_words: list[str], name_words: list[str]) -> bool:
    k = len(name_words)
    return k > 0 and any(sent_words[i:i + k] == name_words for i in range(len(sent_words) - k + 1))


def is_relative_use(name: str, own_names, sentence: str) -> bool:
    """True when `sentence` uses `name` in a kin phrase (`kin_phrase`) and also holds another of the entry's own
    names that is not part of `name` and does not hold it ("Arthur Holmwood, only son of Lord Godalming" for an entry
    named "Arthur Holmwood" and "Lord Godalming"; "Godalming" does not count for "Lord Godalming"): the kin phrase is
    about the entry, so `name` there is a relative's."""
    if not kin_phrase(name, [sentence]):
        return False
    nw = text.words(name)
    sw = text.words(sentence)
    for other in own_names:
        ow = text.words(other)
        if not ow or ow == nw or _holds(nw, ow) or _holds(ow, nw):
            continue
        if _holds(sw, ow):
            return True
    return False


def relative_use(name: str, own_names, raw: str) -> bool:
    """True when every sentence of a block that uses `name` is a relative use (`is_relative_use`), and one does:
    that block is no use of the name for the entry."""
    nw = text.words(name)
    using = [s for s in sentences(raw) if _holds(text.words(s), nw)]
    return bool(using) and all(is_relative_use(name, own_names, s) for s in using)


def own_first_uses(index: dict, blocks: list[Block], chapters=None, uses: set[int] | None = None,
                   firsts: dict[tuple, int | None] | None = None,
                   prior: list[dict] | None = None) -> dict[tuple[str, tuple], int | None]:
    """`{(entity id, tuple(name words)): seq or None}` for the names of persons and creatures whose first use
    (`first_uses`) is a relative use for them (`relative_use`, with the entry's own names and the names earlier
    books in `prior` list for it): the first counted block using the name that is not one, None when every use
    is. Names whose first use is their own are not listed; their own first use is `first_uses`'."""
    if uses is None:
        uses = counts_as_use(blocks, chapters)
    if firsts is None:
        firsts = first_uses(index, blocks, chapters, uses)
    known = prior_names(prior)
    out: dict[tuple[str, tuple], int | None] = {}
    for ent in index.get("entities", []):
        if ent.get("type") not in RELATIVE_KINDS:
            continue
        own = [n.get("value", "") for n in ent.get("names", [])] + sorted(known.get(ent["id"], ()))
        for nm in ent.get("names", []):
            name = nm.get("value", "")
            nw = text.words(name)
            first = firsts.get(tuple(nw))
            if first is None or not relative_use(name, own, blocks[first].raw):
                continue
            seq = None
            for b in blocks[first + 1:]:
                if b.seq in uses and _holds(b.words, nw) and not relative_use(name, own, b.raw):
                    seq = b.seq
                    break
            out[(ent["id"], tuple(nw))] = seq
    return out


def prior_names(prior: list[dict] | None) -> dict[str, set[str]]:
    """Entity id → the casefolded names earlier series books list for it (their own names and carried ones)."""
    out: dict[str, set[str]] = {}
    for p in prior or []:
        for e in [*p.get("entities", []), *p.get("carried", [])]:
            out.setdefault(e["id"], set()).update(
                (n.get("value") if isinstance(n, dict) else n or "").casefold() for n in e.get("names", []))
    return out


def early_names(index: dict, blocks: list[Block], chapters=None, prior: list[dict] | None = None,
                firsts: dict[tuple, int | None] | None = None) -> list[dict]:
    """Every name revealed before the book first uses it, or never used at all, as
    `{entity, e, n, name, from, at, first, relative}`: `e`/`n` its place in `entities`/`names`, `at` the block its
    `from` anchor gates at (anchors.resolve + effective_locations, as gating does; None when never reached), `first`
    its first use for this entry (None: the story text never uses it for the entry), `relative` the seq of the
    name's first use when that one is for a relative (`own_first_uses`), else None. Names an earlier series book in `prior` lists for the
    same entity (casefolded) are left out; so is a name whose anchor is unknown (the index check reports that)."""
    resolved = anchor_mod.resolve(index["anchors"], blocks)
    eff = anchor_mod.effective_locations(index["anchors"], resolved)
    loc = {a["id"]: eff[i] for i, a in enumerate(index["anchors"])}
    uses = counts_as_use(blocks, chapters)
    firsts = firsts if firsts is not None else first_uses(index, blocks, chapters, uses)
    own = own_first_uses(index, blocks, chapters, uses, firsts, prior)
    known = prior_names(prior)
    out: list[dict] = []
    for ei, ent in enumerate(index.get("entities", [])):
        for ni, nm in enumerate(ent.get("names", [])):
            nw = text.words(nm.get("value", ""))
            if not nw or nm.get("value", "").casefold() in known.get(ent["id"], ()):
                continue
            at = loc.get(nm.get("from"))
            if at is None:
                continue
            plain = firsts.get(tuple(nw))
            relative = (ent["id"], tuple(nw)) in own
            first = own[(ent["id"], tuple(nw))] if relative else plain
            if first is None or at < first:
                out.append({"entity": ent["id"], "e": ei, "n": ni, "name": nm["value"], "from": nm["from"],
                            "at": None if at == anchor_mod.INFINITY else int(at), "first": first,
                            "relative": plain if relative else None})
    return out


def check_names(index: dict, blocks: list[Block], chapters=None, prior: list[dict] | None = None) -> list[Issue]:
    """A name must not be revealed before the book first uses it (`counts_as_use`, so never by a table of contents
    or a cast list), and for a person or creature before the book first uses it for them (`own_first_uses`: "son of
    Lord Godalming" beside "Arthur Holmwood" is the father's name). An error per early name, a warning per name the
    story text never uses, or uses only for a relative. Names an earlier book
    in `prior` lists for the entity are exempt; with `prior=None` on a series book (earlier books not supplied) an
    early name may be a returning one, so it is a warning."""
    unknown_prior = "series" in index and prior is None
    issues = []
    for x in early_names(index, blocks, chapters, prior):
        where = f"entities[{x['e']}].names[{x['n']}] ({x['entity']})"
        if x["first"] is None and x["relative"] is not None:
            issues.append(Issue("warning", where, f"name {x['name']!r} is used only for a relative in the story "
                                f"text (first at seq {x['relative']})"))
        elif x["first"] is None:
            issues.append(Issue("warning", where, f"name {x['name']!r} is never used in the story text"))
        elif x["at"] is not None:
            whose = " for this entry" if x["relative"] is not None else ""
            issues.append(Issue("warning" if unknown_prior else "error", where,
                                f"spoiler: name {x['name']!r} is revealed before the book first uses it{whose} "
                                f"(first used at seq {x['first']})"))
    return issues


def refusing(issues: list[Issue]) -> list[Issue]:
    """The errors that refuse a share or a community index: every error except the `spoiler: ` findings, which
    callers report beside the spoiler gate instead."""
    return [i for i in issues if i.level == "error" and not i.message.startswith("spoiler: ")]


# Hindsight that generate.HINDSIGHT misses: a possessive that looks ahead ("her later marriage",
# "his future wife", "their eventual fate"). Proposed for generate.HINDSIGHT; kept here until then.
LOOKS_AHEAD = re.compile(r"\b(his|her|their|its|whose) (later|future|eventual)\b", re.IGNORECASE)
_CAPS = re.compile(r"[A-Z][a-z]{2,}")
_SENTENCE_START = re.compile(r"(?:^|(?<=[.!?:;\"“(])\s+)(?=[A-Z])")
# "Mr. Hawkins" does not end a sentence at "Mr.": the period goes before the text is read. The titles a book
# abbreviates are the short ones of `merge.HONORIFICS` (mr, mrs, ms, dr, st), not ordinary words like "the".
_ABBREVIATED = re.compile(r"\b(%s)\.(?=\s+[A-Z])" % "|".join(
    sorted((h.capitalize() for h in merge.HONORIFICS if len(h) <= 3 and h not in {"the", "old", "sir"}))))
# What the generator's own rule (`generate.ABOUT_THE_TEXT`, "this passage") misses: the notes the companion was
# written from. Proposed for generate.ABOUT_THE_TEXT; kept here until then.
ABOUT_BOOK_NOTES = re.compile(r"\bthe passages\b|\bthe companion\b(?![-\w])", re.IGNORECASE)
_UPPER = re.compile(r"\b[A-Z]{3,}\b")


def _fold(s: str) -> str:
    """Accents off ("Zoölogical" is "Zoological"), so a word is compared as it is spelled."""
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def _capitalised(raw: str) -> set[str]:
    """The capitalised words of a block as the unknown-name rule compares them. A word set in
    capitals ("JONATHAN HARKER’S JOURNAL", a heading) counts as its capitalised form."""
    raw = _fold(raw)
    return set(_CAPS.findall(raw)) | {w.capitalize() for w in _UPPER.findall(raw)}


def early_text(index: dict, blocks: list[Block], chapters=None, prior: list[dict] | None = None,
               earlier: list[list[Block]] = (), uses: set[int] | None = None) -> list[Issue]:
    """What an item says before the book does (SPEC §6.1, §6.2), as warnings starting "spoiler:".

    - A facet (profile, detail, arc), event summary, recap sentence or tie label whose text uses a capitalised, name-like word, the generator's
      own unknown-name rule (`portraits._PROPER`), that no block the reader has reached by the
      facet's `from` uses: the book has not said it yet. The table of contents and cast lists never
      count as a use (`counts_as_use`), the title page and dedication do.
    - Hindsight wording (`generate.HINDSIGHT`, `LOOKS_AHEAD`) in any item's text.
    - An item whose evidence lies only in the table of contents or a cast list, and (a separate warning)
      evidence that does not resolve in this edition.
    - Text that talks about the text, not the story: `generate.ABOUT_THE_TEXT` ("this passage") and
      `ABOUT_BOOK_NOTES` ("the passages never show", "the companion's notes").
    An event's `setting.text` is read like its summary.

    Anchors are placed as gating places them: an unresolved anchor takes the next resolved one's
    block, and an item whose anchor is never reached is not checked. A series book's reader has met
    the earlier books before this one begins: every word of their names (`prior`, their indexes, as
    in `check_names`) and, when given, of their text (`earlier`, their blocks) counts as used.
    """
    from .generate import ABOUT_THE_TEXT, HINDSIGHT
    from .portraits import _PROPER

    issues: list[Issue] = []
    used = uses if uses is not None else counts_as_use(blocks, chapters)
    resolved = anchor_mod.resolve(index["anchors"], blocks)
    eff = anchor_mod.effective_locations(index["anchors"], resolved)
    loc = {a["id"]: eff[i] for i, a in enumerate(index["anchors"])}
    found = {a["id"]: resolved.get(a["id"]) is not None for a in index["anchors"]}
    first: dict[str, int] = {}                  # capitalised word → first block that uses it
    for b in blocks:
        if b.seq in used:
            for w in _capitalised(b.raw):
                first.setdefault(w, b.seq)
    for bs in earlier:                          # an earlier series book: all of it is read
        for b in bs:
            for w in _capitalised(b.raw):
                first[w] = -1
    for p in prior or []:
        for e in [*p.get("entities", []), *p.get("carried", [])]:
            for n in e.get("names", []):
                for w in _capitalised(n.get("value", "") if isinstance(n, dict) else str(n)):
                    first[w] = -1

    def first_use(w: str) -> int | None:
        seqs = [first[x] for x in (w, w + "s", w.removesuffix("s")) if x in first]
        return min(seqs) if seqs else None

    # A word that opens a sentence is not name-like by itself (`_PROPER` skips it: "The", "He"), but it is one
    # when it begins a run that is a name the index itself lists for an entity ("Van Helsing arrives"). Names,
    # the item's text and the book's words are all compared with accents folded.
    named: dict[str, list[tuple[str, ...]]] = {}
    for ent in index.get("entities", []):
        for nm in ent.get("names", []):
            nw = tuple(text.words(_fold(nm.get("value", ""))))
            if nw and nw not in named.get(nw[0], []) \
                    and not all(first_use(w) == -1 for w in _capitalised(nm.get("value", ""))):  # an earlier book's
                named.setdefault(nw[0], []).append(nw)
    for v in named.values():
        v.sort(key=len, reverse=True)
    folded = [dataclasses.replace(b, words=[_fold(w) for w in b.words]) if not b.raw.isascii() else b
              for b in blocks] if named else blocks
    name_first = first_use_of([nw for v in named.values() for nw in v], folded, used)

    def opening_names(body: str):
        """(name as written, its words) for each listed name a sentence of `body` opens with."""
        for m in _SENTENCE_START.finditer(body):
            rest = body[m.end():m.end() + 160]
            ws = text.words(rest)
            for nw in named.get(ws[0], []) if ws else ():
                if tuple(ws[:len(nw)]) == nw:
                    yield " ".join(rest.split()[:len(nw)]).rstrip(".,;:!?\"”’"), nw
                    break

    def words_of(where: str, at, body: str) -> None:
        seen: set[str] = set()
        for shown, nw in opening_names(body):
            q = name_first.get(nw)
            if shown in seen or (q is not None and q <= at):
                continue
            seen.add(shown)
            seen.update(shown.split())
            when = f"first used at seq {q}" if q is not None else "never used in the story text"
            issues.append(Issue("warning", where, f"spoiler: text uses {shown} before the book does ({when})"))
        for m in _PROPER.finditer(body):
            w = m.group(0)
            q = first_use(w)
            if w in seen or (q is not None and q <= at):
                continue
            seen.add(w)
            when = f"first used at seq {q}" if q is not None else "never used in the story text"
            issues.append(Issue("warning", where, f"spoiler: text uses {w} before the book does ({when})"))

    fields = {"facet": "text", "event": "summary", "recap": "text", "relation": "label"}
    for kind, _, item in _items(index):
        field = fields.get(kind)
        if field is None:
            continue
        where = item["id"]
        at = loc.get(item["from"])
        # What a reader sees: an event's setting too. "Mr. " is not the end of a sentence.
        bodies = [_ABBREVIATED.sub(r"\1", _fold(" ".join(str(t).split())))
                  for t in (item.get(field, ""), item.get("setting", {}).get("text", "")) if t]
        for body in bodies:
            bad = HINDSIGHT.search(body) or LOOKS_AHEAD.search(body)
            if bad:
                issues.append(Issue("warning", where, f'spoiler: hindsight wording "{bad.group(0)}"'))
            about = ABOUT_THE_TEXT.search(body) or ABOUT_BOOK_NOTES.search(body)
            if about:
                issues.append(Issue("warning", where,
                                    f'spoiler: talks about the text, not the story "{about.group(0)}"'))
        for e in item.get("evidence", []):
            if e in found and not found[e]:
                issues.append(Issue("warning", where, f"evidence anchor {e!r} is not found in this edition"))
        ev = [loc.get(e) for e in item.get("evidence", []) if found.get(e)]
        if ev and all(e is not None and e not in used for e in ev):
            issues.append(Issue("warning", where, "spoiler: evidence only in the table of contents"))
        if at is None:
            continue
        for body in bodies:
            words_of(where, at, body)
    return issues


def check_against_book(index: dict, blocks: list[Block], chapters=None,
                       prior: list[dict] | None = None, earlier: list[list[Block]] = ()) -> list[Issue]:
    """Rules that need the book text: anchors resolve, hints match, no long verbatim runs, no name before the book
    uses it (`check_names`; `chapters` the book's toc, `prior` the earlier series books' indexes as in
    `check_index`), and no text before the book says it (`early_text`, warnings; `earlier` the earlier series
    books' blocks, when supplied)."""
    issues: list[Issue] = []
    resolved = anchor_mod.resolve(index["anchors"], blocks)
    book_hash = text.text_hash(b.words for b in blocks)
    exact = any(e["textHash"] == book_hash and e.get("builtFrom") for e in index["editions"])
    fp_count = Counter(b.fingerprint for b in blocks)      # once, not once per anchor
    for i, a in enumerate(index["anchors"]):
        loc = resolved[a["id"]]
        if loc is None:
            issues.append(Issue("error", f"anchors[{i}]", f"anchor {a['id']!r} not found in this edition"))
            continue
        if len(blocks[loc].words) < text.MIN_ANCHOR_WORDS:
            issues.append(Issue("error", f"anchors[{i}]",
                                f"anchor block has fewer than {text.MIN_ANCHOR_WORDS} words"))
        if fp_count[a["fp"]] > 1:
            issues.append(Issue("warning", f"anchors[{i}]", "fingerprint is not unique in this edition"))
        if exact and "seq" in a and a["seq"] != loc:
            issues.append(Issue("error", f"anchors[{i}]", f"seq hint {a['seq']} but found at {loc}"))

    n = MAX_VERBATIM_WORDS + 1
    book = text.shingles([w for b in blocks for w in b.words], n)
    for kind, where, item in _items(index):
        field = {"facet": "text", "event": "summary", "recap": "text", "relation": "label"}.get(kind)
        if field is None:
            continue
        runs = text.copied_runs(item[field], book, n)
        if runs:
            issues.append(Issue("error", where,
                                f"quotes more than {MAX_VERBATIM_WORDS} consecutive words: {runs[0]!r}"))
    issues += check_names(index, blocks, chapters, prior)
    issues += early_text(index, blocks, chapters, prior, earlier)
    return issues


def series_prior(series: dict, indexes: list[dict], i: int) -> list[dict] | None:
    """The indexes of the books before `indexes[i]`'s book in every declared order of `series`, for the
    `prior` of `check_index` / `check_against_book`: None when one of those books was not supplied (or the index
    is not a book of this series), `[]` when there are none."""
    keys = [b.get("key") for b in series.get("books", [])]
    book = (indexes[i].get("series") or {}).get("book")
    if (indexes[i].get("series") or {}).get("id") != series.get("id") or book not in keys:
        return None
    before = set(keys)
    for order in series.get("orders", {}).values():
        if book in order:
            before &= set(order[: order.index(book)])
    by_book = {(ix.get("series") or {}).get("book"): ix for ix in indexes
               if (ix.get("series") or {}).get("id") == series.get("id")}
    if any(k not in by_book for k in before):
        return None
    return [by_book[k] for k in keys if k in before]


def check_series(series: dict, indexes: list[dict]) -> list[Issue]:
    """Validate a series manifest and each index against the books before it."""
    issues = check_schema(series, "series")
    if issues:
        return issues
    keys = [b["key"] for b in series["books"]]
    for name, order in series["orders"].items():
        for k in order:
            if k not in keys:
                issues.append(Issue("error", f"orders.{name}", f"unknown book {k!r}"))
    if series["defaultOrder"] not in series["orders"]:
        issues.append(Issue("error", "defaultOrder", "not one of the declared orders"))
    by_book = {}
    for ix in indexes:
        s = ix.get("series")
        if not s or s["id"] != series["id"]:
            issues.append(Issue("error", ix.get("id", "?"), "index does not belong to this series"))
            continue
        by_book[s["book"]] = ix
    # An item may only depend on books that come before it in every declared order.
    for k, ix in by_book.items():
        before = set(keys)
        for order in series["orders"].values():
            if k in order:
                before &= set(order[: order.index(k)])
        prior = [by_book[p] for p in keys if p in before and p in by_book]
        for issue in check_index(ix, prior):
            issues.append(Issue(issue.level, f"{k}: {issue.where}", issue.message))
    return issues
