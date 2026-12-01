"""Repair the identity of entries in an existing index, with no model (`lorekeeper repair-identity`).

Three faults the generator used to make (see `merge.two_people`, `merge.relatives_titled`):

1. An entry that holds the names of two people ("Arthur Holmwood" and "Quincey P. Morris"). The names that belong
   to the other person (by core words: "Quincey", "Morris", "Mr. Morris") leave and form their own entry, or fold
   into the one entry that already is that person (`merge.merge`). The entry keeps the group its id is made of
   (else its display name, else the one most facets name).
   A facet or tie moves with them only when its text names the other person and none of the names that stay; an
   event listing the entry lists the new entry instead when its summary names only the other person, both when
   it names both, and is left alone when it names neither. A bare given name that fits no group ("Jack") is
   reported, never moved: the names alone cannot say whose it is.
2. A relative's titled name on the entry ("Mrs. Westenra" on "Lucy Westenra", `merge.relatives_titled`). It leaves
   when the book uses it as a second person beside the entry's own names (`generate.names_two_people`, or a kin
   phrase, `generate.names_a_relative`) and never as an apposition ("Lucy, Mrs. Westenra"). It then folds into the
   one entry that already carries it, else becomes its own entry. `merge.canonicalize` then picks the display name.
3. An entry made only from the book's credits (`credits_only`): every name appears only in publication matter
   (`front_blocks`: the blocks before the first toc entry, a short "To ..." block on a page of short blocks or in
   a dedication section, and every toc section the build's own story rule, `web.jobs.mark_story`, does not read as
   story: title page, copyright, map, a licence, a cast list, "About the author", trailing back matter; a prologue
   or a named chapter is story) and the story text never uses any of them. It is removed with its
   ties and its place in events (an event left with no entity is removed too). Every type is covered: a licence
   boilerplate "group" is as much a credit as an author "person".

No id and no text of what survives changes. Anchors only move later (`repair._propagate`, which keeps entity
`from`, facets, ties and events in the order the index rules want), never earlier. Hand edits (`web/editor.py`)
are replayed by id or original text: an edit aimed at a removed entry is skipped there (`_retarget` finds no entity),
and one that adds an entity is the person's own and is applied as written.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field

from . import generate, merge, repair, text, validate
from . import anchors as anchor_mod
from .epub import Block, Book

# Section kinds that stay in the story's voice even though the web app's NOT_STORY rule lists them as "not story by
# default": an author's note, a preface, an introduction. Their names count as the story's (the brief: "an author's
# note or a preface written in the story's voice still counts").
VOICE = re.compile(r"^(introduction|author[’']?s note|foreword|preface|afterword)", re.I)


DEDICATION_WORDS = 15
DEDICATION_PAGE_WORDS = 40
DEDICATION_OPENERS = ("to", "for", "dedicated")


def _toc(chapters) -> list[tuple[str, int]]:
    return sorted(((c["title"], c["start"]) if isinstance(c, dict) else (c.title, c.start) for c in chapters or []),
                  key=lambda t: t[1])


def story_sections(blocks: list[Block], chapters) -> list[dict]:
    """The toc's sections with the build's own story rule applied (`web.jobs.mark_story`, over each section's real
    word count, as `jobs.describe` passes them): `{title, start, end, words, story, titled}` in reading order. The rule that
    decided what was extracted is the one that decides what is publication matter."""
    from .web.jobs import mark_story
    n = len(blocks)
    toc = [(t, s) for t, s in _toc(chapters) if 0 <= s < n]
    secs = [{"title": t or "", "start": s, "end": toc[k + 1][1] if k + 1 < len(toc) else n} for k, (t, s) in enumerate(toc)]
    for sec in secs:
        sec["words"] = sum(len(b.words) for b in blocks[sec["start"]:sec["end"]])
    mark_story(secs)
    # the same rule by title alone: a short chapter (under `is_story`'s word floor) is not publication matter
    # unless it comes before the story began; the generator reads short chapters, the web build just skips them
    titled = [{"title": sec["title"], "words": max(sec["words"], 60)} for sec in secs]
    mark_story(titled)
    for sec, t in zip(secs, titled):
        sec["titled"] = t["story"]
    return secs


def front_blocks(blocks: list[Block], chapters=None) -> set[int]:
    """The seqs of the book's publication matter: the blocks before the first toc entry, and every toc section the
    build's own story rule (`web.jobs.mark_story`) does not read as story (title page, copyright, a dedication, a
    map, "About the author", a licence, a cast list, trailing back matter), except an author's note, preface or
    introduction in the story's voice (`VOICE`). Before the first story section a section counts only in its own
    spine document: a block after a contents list that sits in no section of its own is read as story text. A
    prologue or a named chapter is story, whatever the toc calls the first "Chapter" or "Part". With no toc: the
    blocks before the first block of over `validate.PROSE_WORDS` words."""
    n = len(blocks)
    toc = _toc(chapters)
    if not toc:
        first = next((b.seq for b in blocks if len(b.words) > validate.PROSE_WORDS), n)
        secs: list[dict] = []
    else:
        secs = story_sections(blocks, chapters)
        first = next((s["start"] for s in secs if s["story"]), next((s["start"] for s in secs if s["titled"]), n))
    out: set[int] = set()
    # a dedication: a short block before the first story section that opens "To ...", "For ..." or "Dedicated ...",
    # and either sits on a page of short blocks only (its spine document holds none over DEDICATION_PAGE_WORDS words)
    # or in a toc section titled as a dedication; "For three days they rode..." beside long paragraphs is story
    long_spines = {b.spine for b in blocks if len(b.words) > DEDICATION_PAGE_WORDS}

    def titled_dedication(seq: int) -> bool:
        title = next((t for t, st in reversed(toc) if st <= seq), "")
        return bool(re.search(r"dedicat", title or "", re.I))
    out.update(b.seq for b in blocks[:min(first, n)] if b.words and len(b.words) <= DEDICATION_WORDS
               and b.words[0] in DEDICATION_OPENERS and (b.spine not in long_spines or titled_dedication(b.seq)))
    out.update(range(0, min(secs[0]["start"] if secs else first, n)))
    for sec in secs:
        if sec["story"] or VOICE.search(sec["title"].strip()):
            continue
        if sec["titled"] and sec["start"] >= first:   # only too short to count; the story has begun
            continue
        start, end = sec["start"], sec["end"]
        if start < first:
            spine = blocks[start].spine
            out.update(b.seq for b in blocks[start:min(end, first)] if b.spine == spine)
        else:
            out.update(range(start, end))
    return out


def story_uses(blocks: list[Block], chapters=None, front: set[int] | None = None) -> set[int]:
    """The blocks that count as a use of a name (`validate.counts_as_use`) and are not publication matter."""
    return validate.counts_as_use(blocks, chapters) - (front_blocks(blocks, chapters) if front is None else front)


def _used(names: list[list[str]], blocks: list[Block], seqs: set[int]) -> list[bool]:
    """For each name (its words), whether a block in `seqs` uses it: as a run of words, or, for a name of six letters
    or more, with its spacing and hyphens ignored ("Hommy-Beg" written "HOMMY BEG" or "Hommybeg")."""
    found = validate.first_use_of(names, blocks, seqs)
    out = []
    for nw in names:
        hit = found.get(tuple(nw)) is not None
        sq = "".join(nw)
        if not hit and len(sq) >= 6:
            hit = any(b.seq in seqs and sq in "".join(b.words) for b in blocks)
        out.append(hit)
    return out


def credits_only(entity: dict, blocks: list[Block], chapters=None, anchors: list[dict] | None = None,
                 front: set[int] | None = None, story: set[int] | None = None) -> bool:
    """True when the entity is the book's credits, not a character or a thing in the story: some name of it is used
    in publication matter (`front_blocks`), none is used in the story text, and no facet cites a block outside
    publication matter (`anchors` are the index's, to place facet evidence; without them facets are not looked at).
    A name no block uses at all is not enough: it may just be a name the text spells another way. Any type."""
    front = front_blocks(blocks, chapters) if front is None else front
    story = story_uses(blocks, chapters, front) if story is None else story
    names = [text.words(n.get("value", "")) for n in entity.get("names", [])]
    names = [w for w in names if w]
    if not names:
        return False
    if any(_used(names, blocks, story)):
        return False
    if not any(_used(names, blocks, front)):
        return False
    if anchors is not None:
        where = anchor_mod.resolve(anchors, blocks)
        for f in entity.get("facets", []):
            for a in [f.get("from"), *f.get("evidence", [])]:
                if where.get(a) is not None and where[a] not in front:
                    return False
    return True


# ---- the result -----------------------------------------------------------------------------------------------

@dataclass
class Step:
    kind: str            # "split", "relative", "credits", "left"
    entity: str          # the entry the change is on
    lines: list[str] = field(default_factory=list)

    def text(self) -> str:
        return "\n".join(f"  {x}" for x in self.lines)


@dataclass
class Result:
    doc: dict
    steps: list[Step] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def changed(self) -> bool:
        return any(s.kind != "left" for s in self.steps)

    def count(self, kind: str) -> int:
        return sum(1 for s in self.steps if s.kind == kind)

    def summary(self) -> str:
        left = self.count("left")
        out = (f"{self.count('split')} entries split, {self.count('relative')} relatives' names moved, "
               f"{self.count('credits')} credits removed")
        return out + (f", {left} left for a person to decide" if left else "")


# ---- helpers --------------------------------------------------------------------------------------------------

def _holds(raw: str, name: str) -> bool:
    return validate._holds(text.words(raw), text.words(name))


def _id_for(doc: dict, name: str) -> str:
    taken = {e["id"] for e in doc["entities"]}
    base = generate.slug(name)
    eid, n = base, 1
    while eid in taken:
        n += 1
        eid = f"{base}-{n}"
    return eid


def _find_existing(doc: dict, skip: str, names: list[str]) -> str | None:
    """The one other person entry that is the person these names describe (a full name of theirs extends one of
    its names), else None; several fits count as none."""
    full = [n for n in names if merge._full_personal(n)]
    hits = [e["id"] for e in doc["entities"] if e["id"] != skip and e["type"] == "person"
            and any(merge.extends(a, b.get("value", "")) for a in full for b in e.get("names", [])
                    if merge._full_personal(b.get("value", "")))]
    return hits[0] if len(hits) == 1 else None


def _ords(doc: dict) -> dict[str, int]:
    return {a["id"]: i for i, a in enumerate(doc["anchors"])}


def _earliest(names: list[dict], o: dict[str, int]) -> dict:
    return min(names, key=lambda n: o.get(n["from"], 0))


def _split_groups(ent: dict, o: dict[str, int], doc: dict | None = None) -> tuple[list[str], list[list[dict]], list[dict]]:
    """For an entry with `merge.two_people` conflicts: (stay, [other people's name lists], undecided names).
    Each full personal name in a conflict starts a group. A name joins the one group whose identifying words hold
    its core; a name fitting none or several is undecided and stays. The group that keeps the entry's id is chosen
    by, in order: the identifying words the id is made of (titles, particles and initials ignored), the entry's
    display name, the most facets naming it; never by anchor order."""
    names = ent["names"]
    pairs = merge.two_people([n["value"] for n in names])
    involved = {x for p in pairs for x in p}
    groups: list[list[dict]] = []
    for n in names:
        if n["value"] not in involved:
            continue
        for g in groups:
            if any(merge.extends(n["value"], m["value"]) or merge.same_person_name(n["value"], m["value"])
                   or merge._identifying(n["value"]) & merge._identifying(m["value"]) for m in g):
                g.append(n)
                break
        else:
            groups.append([n])
    words = [set().union(*(merge._identifying(m["value"]) for m in g)) for g in groups]
    for n in names:
        if n["value"] in involved:
            continue
        core = merge._identifying(n["value"])
        fits = [i for i, w in enumerate(words) if core and core <= w]
        if len(fits) == 1:
            groups[fits[0]].append(n)
    # The group that keeps the entry's id, in order: the identifying words the id is made of (titles, particles and
    # initials of the id ignored: "mr-holmwood" is "holmwood"); the group of the entry's display name; the group
    # most of the entry's facets name. A tie never goes to the earlier anchor.
    idwords = {w for w in re.split(r"[^a-z0-9]+", ent["id"].lower())
               if len(w) > 1 and w not in merge.HONORIFICS and w not in merge.PARTICLES}
    shown = merge.rank_names([n["value"] for n in names], merge.word_counts([doc]) if doc else {})[0]

    def score(i: int):
        g = groups[i]
        return (-len(words[i] & idwords),
                not any(m["value"] == shown for m in g),
                -sum(1 for f in ent.get("facets", []) if _name_hits(f["text"], [m["value"] for m in g])),
                i)
    home = min(range(len(groups)), key=score)
    placed = {id(m) for g in groups for m in g}
    undecided = [n for n in names if id(n) not in placed]
    others = [g for i, g in enumerate(groups) if i != home]
    return groups[home], others, undecided


def _spans(words: list[str], name: str) -> list[tuple[int, int]]:
    nw = text.words(name)
    k = len(nw)
    return [(i, i + k) for i in range(len(words) - k + 1) if k and words[i:i + k] == nw]


def beside_as_two(a: list[str], b: list[str], blocks: list[Block], uses: set[int]) -> bool:
    """True when some counted sentence uses a name of `a` and a name of `b` as two separate mentions, not touching
    (more than two words between: "Mina, Wilhelmina Murray" is one person) and not overlapping ("Arthur Holmwood
    walked with Quincey Morris"). Two entries' names that never meet like that cannot be told apart by the text,
    so a person decides."""
    for blk in blocks:
        if blk.seq not in uses:
            continue
        for sent in validate.sentences(blk.raw):
            w = text.words(sent)
            for x in a:
                for (i, j) in _spans(w, x):
                    for y in b:
                        for (k, m) in _spans(w, y):
                            if m <= i - 3 or k >= j + 3:
                                return True
    return False


def _name_hits(raw: str, names: list[str]) -> bool:
    return any(_holds(raw, n) for n in names if text.words(n))


def _move_items(doc: dict, src: dict, dst_id: str, other: list[str], stay: list[str], res: list[str]) -> None:
    """Facets, ties and events that name only the people who left go with them (see the module docstring)."""
    dst = next(e for e in doc["entities"] if e["id"] == dst_id)
    facet_ids = {f["id"] for f in src.get("facets", [])}
    linked = set()
    for f in src.get("facets", []):
        for r in f.get("replaces", []):
            if r in facet_ids:
                linked.add((f["id"], r))
    moving = [f for f in src.get("facets", []) if _name_hits(f["text"], other) and not _name_hits(f["text"], stay)]
    mid = {f["id"] for f in moving}
    # a chain of replacements moves whole or not at all
    moving = [f for f in moving if all((a in mid) == (b in mid) for a, b in linked if f["id"] in (a, b))]
    mid = {f["id"] for f in moving}
    for f in moving:
        src["facets"].remove(f)
        dst.setdefault("facets", []).append(f)
        res.append(f"facet {f['id']} moves with them: {f['text'][:70]!r}")
    stay_n = sum(1 for f in src.get("facets", []) if _name_hits(f["text"], other) and f["id"] not in mid)
    if stay_n:
        res.append(f"{stay_n} facet(s) name them too but also the entry (or sit in a chain): they stay")
    for r in doc.get("relations", []):
        if src["id"] not in (r["src"], r["dst"]):
            continue
        if _name_hits(r["label"], other) and not _name_hits(r["label"], stay):
            if r["src"] == src["id"]:
                r["src"] = dst_id
            else:
                r["dst"] = dst_id
            res.append(f"tie {r['id']} moves with them: {r['label']!r}")
    for ev in doc.get("events", []):
        if src["id"] not in ev["entities"]:
            continue
        a, b = _name_hits(ev["summary"], other), _name_hits(ev["summary"], stay)
        if a and not b:
            ev["entities"] = list(dict.fromkeys(dst_id if x == src["id"] else x for x in ev["entities"]))
            res.append(f"event {ev['id']} lists them instead of the entry")
        elif a and b:
            ev["entities"] = list(dict.fromkeys([*ev["entities"], dst_id]))
            res.append(f"event {ev['id']} lists both")
    dst["facets"] = sorted(dst.get("facets", []), key=lambda f: _ords(doc).get(f["from"], 0))


def _make_entity(doc: dict, src: dict, names: list[dict], lines: list[str]) -> tuple[str, bool]:
    """Put `names` (taken off `src`) in the one existing entry that is that person (folded with `merge.merge`), else
    in a new entry in the index's id scheme. Returns (the id, folded)."""
    o = _ords(doc)
    values = [n["value"] for n in names]
    existing = _find_existing(doc, src["id"], values)
    shown = ", ".join(repr(v) for v in values)
    if existing is None:
        # the fullest plain personal name, the earliest first
        whole = [n for n in names if merge._full_personal(n["value"]) and not merge._titles(n["value"])]
        display = max(whole or names, key=lambda n: (len(merge.core(n["value"])), -o.get(n["from"], 0)))["value"]
        eid = _id_for(doc, display)
        doc["entities"].append({"id": eid, "type": src["type"], "from": _earliest(names, o)["from"],
                                "names": [dict(n) for n in names], "facets": []})
        merge.canonicalize([doc], eid, display)
        lines.append(f"new entry {eid} ({display!r}) holds: {shown}")
        return eid, False
    doc["entities"].append({"id": "__split__", "type": src["type"], "from": _earliest(names, o)["from"],
                            "names": [dict(n) for n in names], "facets": []})
    lines.append(f"{shown} fold into the existing entry {existing}")
    return existing, True


def _blocks_using(name: str, blocks: list[Block], uses: set[int]) -> list[Block]:
    nw = text.words(name)
    return [b for b in blocks if b.seq in uses and validate._holds(b.words, nw)]


_HIDE = lambda x: re.sub(r"\b(Mr|Mrs|Ms|Messrs|Dr|St|Prof|Rev|Capt|Col|Gen|Lt|Sgt|Mme|Mlle)\.", r"\1", x)  # noqa: E731


def _apposition(name: str, own: list[str], raw: str) -> bool:
    """One of the entry's own names right beside `name` ("Mina, Mrs. Harker"): the same person under a title."""
    me = re.escape(_HIDE(name))
    for o in own:
        if merge._titles(o):
            continue
        for form in {o, o.split()[0]}:
            f = re.escape(_HIDE(form))
            if re.search(rf"(?<![\w'’]){f}[ ,]{{1,3}}{me}(?![\w'’])|(?<![\w'’]){me}[ ,]{{1,3}}{f}(?![\w'’])", _HIDE(raw)):
                return True
    return False


SECOND_PERSON_BLOCKS = 2


def second_person_blocks(name: str, own: list[str], blocks: list[Block], uses: set[int]) -> int:
    """In how many counted blocks the book uses the titled `name` as a second person beside the entry's own names
    (a sentence that puts it next to one as two mentions, or in a kin phrase); -1 when it is ever used as an
    apposition of them ("Mina, Mrs. Harker"), which shows it is theirs."""
    used = _blocks_using(name, blocks, uses)
    if any(_apposition(name, own, b.raw) for b in used):
        return -1
    return sum(1 for b in used if generate.names_two_people(name, own, [b.raw]) or generate.names_a_relative(name, [b.raw]))


# ---- the repair -----------------------------------------------------------------------------------------------

def _issues(doc: dict, book: Book, prior: list[dict] | None) -> set[str]:
    """Every issue (errors and warnings) as its full string, with list positions replaced by ids so that adding or
    removing an entry does not make an old issue look new."""
    def key(m):
        kind, i = m.group(1), int(m.group(2))
        items = doc.get(kind, [])
        return f"{kind}[{items[i]['id']}]" if i < len(items) else m.group(0)
    out = set()
    for iss in validate.check_index(doc, prior) + validate.check_against_book(doc, book.blocks, book.chapters, prior):
        where = re.sub(r"\b(entities|relations|events|recaps)\[(\d+)\]", key, iss.where)
        m = re.match(r"entities\[([^\]]+)\]\.facets\[(\d+)\]", where)
        if m:
            ent = next((e for e in doc["entities"] if e["id"] == m.group(1)), None)
            j = int(m.group(2))
            if ent and j < len(ent.get("facets", [])):
                where = f"facet[{ent['facets'][j]['id']}]"      # by id alone: a facet may change owner
        where = re.sub(r"^entities\[[^\]]+\]\.names\[\d+\].*$", "a name", where)   # the message names it; it may change owner
        out.add(f"{iss.level}: {where}: {iss.message}")
    return out


def repair_identity(index: dict, book: Book, prior: list[dict] | None = None) -> Result:
    """Repair a copy of `index` against `book` (`prior` as `repair.repair`)."""
    doc = copy.deepcopy(index)
    res = Result(doc)
    if "series" in doc and prior is None:
        res.problems.append("a series book: give the series and the earlier books' indexes")
        return res
    blocks, chapters = book.blocks, book.chapters
    before = _issues(index, book, prior)
    prior_ids = {e["id"] for p in prior or [] for e in p.get("entities", [])}
    front = front_blocks(blocks, chapters)
    story = story_uses(blocks, chapters, front)
    uses = validate.counts_as_use(blocks, chapters)

    # 1. credits are not cast
    gone: list[str] = []
    for e in doc["entities"]:
        if e["id"] not in prior_ids and credits_only(e, blocks, chapters, doc["anchors"], front, story):
            gone.append(e["id"])
            step = Step("credits", e["id"], [f"{e['id']} {[n['value'] for n in e['names']]!r}: only in the book's "
                                            "credits (publication matter), never in the story: removed"])
            rel = [r["id"] for r in doc.get("relations", []) if e["id"] in (r["src"], r["dst"])]
            evs = [ev["id"] for ev in doc.get("events", []) if e["id"] in ev["entities"]
                   or (ev.get("setting") or {}).get("place") == e["id"]]
            if e.get("facets"):
                step.lines.append(f"{len(e['facets'])} facet(s) go with it")
            if rel:
                step.lines.append(f"ties removed: {', '.join(rel)}")
            if evs:
                step.lines.append(f"events that list it: {', '.join(evs)}")
            res.steps.append(step)
    if gone:
        drop = set(gone)
        doc["entities"] = [e for e in doc["entities"] if e["id"] not in drop]
        removed_ids = {f["id"] for e in index["entities"] if e["id"] in drop for f in e.get("facets", [])}
        rels = [r for r in doc.get("relations", []) if not ({r["src"], r["dst"]} & drop)]
        removed_ids |= {r["id"] for r in doc.get("relations", [])} - {r["id"] for r in rels}
        doc["relations"] = rels
        events = []
        for ev in doc.get("events", []):
            ev["entities"] = [x for x in ev["entities"] if x not in drop]
            if (ev.get("setting") or {}).get("place") in drop:
                ev["setting"] = {k: v for k, v in ev["setting"].items() if k != "place"} or None
                if ev["setting"] is None:
                    del ev["setting"]
            if ev["entities"]:
                events.append(ev)
            else:
                removed_ids.add(ev["id"])
        doc["events"] = events
        _forget(doc, removed_ids)

    # 2. another person's names leave the entry
    for e in list(doc["entities"]):
        if e["type"] != "person" or e["id"] in prior_ids or not merge.two_people([n["value"] for n in e["names"]]):
            continue
        o = _ords(doc)
        stay, others, undecided = _split_groups(e, o, doc)
        step = Step("split", e["id"], [])
        done = 0
        stay_values = [n["value"] for n in stay]
        for g in others:
            lines: list[str] = []
            gv = [n["value"] for n in g]
            if not beside_as_two(gv, [n["value"] for n in e["names"] if n["value"] not in gv], blocks, uses):
                res.steps.append(Step("left", e["id"], [
                    f"{e['id']}: {', '.join(repr(v) for v in gv)} look like another person's, but the book never shows "
                    "them beside the entry's names as two people: left for a person to decide"]))
                continue
            done += 1
            target, folded = _make_entity(doc, e, g, lines)
            leave = {id(n) for n in g}
            e["names"] = [n for n in e["names"] if id(n) not in leave]
            keep_names = [n["value"] for n in e["names"]]
            if folded:
                merge.merge([doc], target, "__split__")
            _move_items(doc, e, target, gv, keep_names, lines)
            step.lines += lines
        for n in undecided:
            if merge._full_personal(n["value"]) or len(merge.core(n["value"])) != 1 or merge._titles(n["value"]):
                continue
            w = merge.core(n["value"])[0]
            if any(x.startswith(w) for v in stay_values for x in merge.core(v)):
                continue          # "Art" for "Arthur": a short form of the entry's own name
            res.steps.append(Step("left", e["id"], [f"{e['id']} {n['value']!r} (a bare given name) is not moved: "
                                                    "the names alone cannot say whose it is"]))
        if done:
            e["from"] = _earliest(e["names"], o)["from"]
            step.lines.insert(0, f"{e['id']} holds the names of {1 + done} people")
            merge.canonicalize([doc], e["id"])
            res.steps.append(step)

    # 3. a relative's titled name leaves the entry
    for e in list(doc["entities"]):
        if e["type"] != "person" or e["id"] in prior_ids:
            continue
        values = [n["value"] for n in e["names"]]
        for name in sorted(merge.relatives_titled(values)):
            own = [v for v in values if v != name]
            seen = second_person_blocks(name, own, blocks, uses)
            if 0 < seen < SECOND_PERSON_BLOCKS:
                res.steps.append(Step("left", e["id"], [f"{e['id']} {name!r}: one block shows it beside the entry's "
                                                        "names as a second person, which is not enough to move it"]))
            if seen < SECOND_PERSON_BLOCKS:
                continue
            moved = [n for n in e["names"] if n["value"] == name]
            lines: list[str] = []
            existing = None
            hits = [x["id"] for x in doc["entities"] if x["id"] != e["id"] and x["type"] == "person"
                    and any(b["value"].casefold() == name.casefold() for b in x["names"])]
            if len(hits) == 1:
                existing = hits[0]
            o = _ords(doc)
            e["names"] = [n for n in e["names"] if n["value"] != name]
            if existing:
                doc["entities"].append({"id": "__split__", "type": "person", "from": moved[0]["from"],
                                        "names": [dict(moved[0], kind="alias")], "facets": []})
                merge.merge([doc], existing, "__split__")
                lines.append(f"{name!r} leaves {e['id']} and folds into {existing}")
                target = existing
            else:
                target = _id_for(doc, name)
                doc["entities"].append({"id": target, "type": "person", "from": moved[0]["from"],
                                        "names": [dict(moved[0], kind="primary")], "facets": []})
                lines.append(f"{name!r} leaves {e['id']} and becomes its own entry {target}")
            _move_items(doc, e, target, [name], [v for v in values if v != name], lines)
            e["from"] = _earliest(e["names"], o)["from"]
            merge.canonicalize([doc], e["id"])
            res.steps.append(Step("relative", e["id"], lines))

    if res.changed:
        # entity `from`, facets, ties and events never come before what they need: only ever later
        repair._propagate(doc, prior or [], {}, repair.Result(doc))
        after = _issues(doc, book, prior)
        new = sorted(after - before)
        if new:
            res.problems += new
    return res


def _forget(doc: dict, ids: set[str]) -> None:
    """Drop `replaces` links to removed items."""
    for kind, _, item in validate._items(doc):
        if kind in ("entity", "name") or "replaces" not in item:
            continue
        item["replaces"] = [r for r in item["replaces"] if r not in ids]
        if not item["replaces"]:
            del item["replaces"]
