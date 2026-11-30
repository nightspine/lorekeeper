"""Give an existing index's events a `setting` and its people a tie to their group, without rebuilding the book.

Settings (`backfill`): the cheap model proposes `{where, place}` per event with no setting, from the scene up to the
event's own anchor (never a word past it); `Generator._setting_candidate` normalises it, a word the book had not used by
the event drops it, the same fact-check (`generate.VERIFY`, asked only about the place) judges it, and the place is
linked to the offered place entity the model named, else `match_place`. Group ties (`backfill_groups`): for each person or
creature, the paragraphs naming it and the book's group entities are offered, the model names the groups the text
says it belongs to and the paragraph that says so; the tie is revealed no earlier than that paragraph. Nothing else in
the index is touched: ids, anchors and every `from` stay."""
from __future__ import annotations

import json
import os
import re
import shutil
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import anchors as anchors_mod
from . import carry, generate, merge, text, validate
from .generate import Candidate, Generator

SCENE_WORDS = 600          # words of the scene sent before the event's cited paragraph
MAX_WINDOW_WORDS = 3 * SCENE_WORDS   # a window is never longer than this, whatever the gap to the anchor
OUT_TOKENS = 40            # per ask, for the estimate
CHECK_OUT_TOKENS = 25
CHECK_WORDS = 150          # the claim the check adds
TOK_PER_WORD = 1.35
PERSON_WORDS = 900         # most of the paragraphs about a person that are sent
OVERHEAD_WORDS = len((generate.SYSTEM + generate.VERIFY).split())   # the fact-check's own instruction, each check
SYSTEM_WORDS = len(generate.SYSTEM.split())
GROUP_CHECK_RATE = 0.2     # share of people the estimate assumes get a tie to check

ASK = """Event: {event}

The event happens at the end of the passage below (the numbered paragraph marked ">>" is where it is told). The
passage runs from the start of the scene, so a place named earlier in the scene counts when the scene is still there.

Answer "where": the place the event happens, as a short noun phrase in the book's own words, at most {max} words
("the deck of the Demeter"). Count the words: a longer answer is thrown away, so name only the place, never the action.
Use only what the passage states or clearly implies. Answer "none" when it does not say, or the event covers days or a
journey, or the scene has moved on to a place the passage does not name.
Answer "place": the id of the known place below that "where" is, or "none". Use only ids from this list, and only when
the passage shows it is that place; never choose a place from memory of the book.

Known places:
{places}
"""
ASK_SCHEMA = generate._obj({"where": generate._STR, "place": generate._STR}, ["where", "place"])

CLAIM = ('(setting, cited at paragraph {n}) At paragraph {n} of this passage the scene is at: {place}. Judge only the '
         'place: whether the passage states or clearly implies the scene is there at that point. The event itself is not on trial.')

ROLES = ("member", "former member", "leader", "other")
ROLE_LABEL = {"member": "member of", "former member": "former member of", "leader": "leader of"}   # what the Reader shows
CLAIM_ROLE = {"member": "is a member of", "former member": "was a member of", "leader": "leads, and so belongs to,"}

ASK_GROUPS = """Person or creature: {names}

Below are paragraphs of the book that mention them, in reading order, and the known groups of this book (a caste, a
people, a house, an order, a house of a school, a crew, a company). Say which of those groups this one belongs to,
when the passages state it or clearly imply it ("she is a Gold", "a Belter", "Gryffindor first-year"). Only a group
from the list, only what the passages show, never from memory of the book, never from a name alone, never a group
that someone else in the passage belongs to or that is only visited, fought or served. Several groups are fine;
answer an empty list when none.

For each tie give "group" (the id from the list), "para" (the number of the paragraph that states it), "role" and "label".
"role" is "member" (belongs to it now), "former member", "leader" (leads it, which makes them part of it: "Laerd of
the Dyvok") or "other" (anything else: fought, served, founded without belonging, descends from, was raised by, commands
a group of its own, only met or opposed it). "label" is the words the passage uses for how they belong (it is not shown, only checked), at most 4 words ("member of", "a Gold", "pupil of", "former member of"). The label is never a sentence,
never about someone else, never what they did. When a paragraph only says they fought, served, met, visited or opposed
the group, or the group is only named near them, give no tie. One group per tie: when two entries on the list are the
same body under two names, give only the one the passage uses.

Known groups:
{groups}
"""
GROUPS_SCHEMA = generate._obj({"ties": generate._ARR(generate._obj(
    {"group": generate._STR, "para": generate._INT, "role": {"enum": list(ROLES)}, "label": generate._STR},
    ["group", "para", "role", "label"]))}, ["ties"])

# A label that says kinship or a role under someone is not membership of a group.
KIN_LABEL_WORDS = set(generate.KIN_WORDS) | {"child", "children", "sibling", "twin", "ward", "guardian", "parent", "grandchild",
                                              "grandson", "granddaughter", "stepson", "stepdaughter", "kin", "wed"}
_WORD = re.compile(r"[a-zé']+")


def kin_label(label: str) -> bool:
    for w in _WORD.findall(label.casefold()):
        if w in KIN_LABEL_WORDS or w.removesuffix("s") in KIN_LABEL_WORDS:
            return True
    return False


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Refused(Exception):
    """The index must not be written (a running job, a community copy)."""


def check_writable(path: Path, data: Path) -> None:
    """Refuse an index a running job is writing, and a community (read-only) one."""
    p = path.resolve()
    if (data / "community").resolve() in p.parents or ("community" in p.parts and "indexes" in p.parts):
        raise Refused(f"{path.name} is a community index (read-only)")
    for f in (data / "jobs").glob("*.json"):
        try:
            j = json.loads(f.read_text())
        except ValueError:
            continue
        if j.get("status") in ("running", "queued", "stopping") and j.get("output") and Path(j["output"]).name == path.name:
            raise Refused(f"{path.name} is being written by a running job ({j.get('id')})")


def check_edition(doc: dict, book, name: str = "the index") -> None:
    """The EPUB must be the edition the index was built from: anchors are found by fingerprint in it."""
    th = text.text_hash(b.words for b in book.blocks)
    if not any(ed.get("builtFrom") and ed.get("textHash") == th for ed in doc.get("editions", [])):
        raise Refused(f"this EPUB is not the edition {name} was built from (its text hash is {th[:12]}...)")



def _ords(doc: dict) -> dict[str, int]:
    return {a["id"]: i for i, a in enumerate(doc.get("anchors", []))}


def _prior_entities(prior) -> list[dict]:
    """Entities of earlier series books (finished by the caller's contract: a generator-style run names them all)."""
    return [e for d in prior or [] for e in d.get("entities", [])]


def offered(doc: dict, at_ord: int, kind: str | None, prior=None, exclude=(), other_than: bool = False) -> list[tuple[str, list[str]]]:
    """(id, names) of the entities of type `kind` visible at anchor ordinal `at_ord` of this index: the entity's own
    `from` and each name's `from` at or before it (what `gating.view` shows one index there), plus every name of an
    earlier book's entity of that type. A place revealed later is never offered. `other_than` turns `kind` round: every
    visible entity that is NOT of that type (what `match_place` takes as `others`)."""
    ords = _ords(doc)
    top = len(ords) + 1
    out, seen = [], set()
    for e in doc.get("entities", []):
        if (e["type"] == kind) == other_than or e["id"] in exclude or ords.get(e["from"], top) > at_ord:
            continue
        names = [n["value"] for n in e["names"] if ords.get(n["from"], top) <= at_ord]
        if names:
            out.append((e["id"], names))
            seen.add(e["id"])
    for e in _prior_entities(prior):
        if (e["type"] == kind) != other_than and e["id"] not in seen and e["id"] not in exclude:
            out.append((e["id"], [n["value"] for n in e["names"]]))
            seen.add(e["id"])
    return out


def not_story(book) -> set[int]:
    """The seqs of the sections the build does not read as story (`web.jobs.mark_story`: contents, cast lists such as
    Dramatis Personae, licences, back matter), by each toc section's title: the same rule that decided what was
    extracted. A prologue is story."""
    from .web import jobs
    n = len(book.blocks)
    chs = sorted(book.chapters, key=lambda c: c.start)
    ends = [c.start for c in chs[1:]] + [n]
    secs = [{"title": c.title or "", "start": c.start, "words": sum(len(b.words) for b in book.blocks[c.start:e])}
            for c, e in zip(chs, ends)]
    jobs.mark_story(secs)   # real word counts, as `jobs.describe` passes them: the latch needs them
    out = {q for sec, e in zip(secs, ends) if not sec["story"] for q in range(sec["start"], e)}
    return out | set(range(chs[0].start if chs else n))   # before the first toc entry a build extracts nothing


def _scene_start(book, seq: int, seps: set[int], starts: list[int]) -> int:
    lo = max([s for s in starts if s <= seq] or [0])
    s = seq
    while s > lo:
        if (s - 1) in seps:
            return s
        b = book.blocks[s - 1]
        if generate.is_scene_break(b.raw, len(b.words)):
            return s
        s -= 1
    return lo


def plan(doc: dict, book, prior=None) -> list[dict]:
    """The events with no setting that can be asked. Each has its window: from the scene start (at most SCENE_WORDS
    words before its cited paragraph) to its anchor block `at`, nothing after it, numbered 1..n for that event alone.
    A backfill must never move an event's reveal point, so nothing past `at` is shown to the model or to the checker."""
    pos = anchors_mod.resolve(doc.get("anchors", []), book.blocks)
    ords = _ords(doc)
    seps = carry.separators(book)
    starts = sorted(c.start for c in book.chapters)
    front = not_story(book)   # cast lists, contents, licences, back matter; a prologue is story
    out = []
    for ev in doc.get("events", []):
        if ev.get("setting"):
            continue
        at = pos.get(ev["from"])
        if at is None or at in front:
            continue
        cited = [s for a in ev.get("evidence") or [ev["from"]] if (s := pos.get(a)) is not None and s <= at] or [at]
        first = min(cited)
        lo = _scene_start(book, first, seps, starts)
        words, s = 0, first
        while s > lo and words < SCENE_WORDS:
            s -= 1
            words += len(book.blocks[s].words)
        seqs = list(range(s, at + 1))
        while len(seqs) > 1 and sum(len(book.blocks[q].words) for q in seqs) > MAX_WINDOW_WORDS and seqs[0] < first:
            seqs.pop(0)
        assert max(seqs) <= at      # the spoiler rule: nothing past the event's own anchor
        out.append({"event": ev, "at": at, "ord": ords[ev["from"]], "cited": max(cited), "seqs": seqs,
                    "places": offered(doc, ords[ev["from"]], "place", prior)})
    return out


def _window(it: dict, book) -> tuple[str, dict[int, int]]:
    """The scene up to the event, numbered from 1, the cited paragraph marked >>, and where each block sits in it."""
    local = {s: i + 1 for i, s in enumerate(it["seqs"])}
    lines = [f'{">> " if s == it["cited"] else ""}[{local[s]}] {book.blocks[s].raw}' for s in it["seqs"]]
    return generate.PASSAGE.format(passage="\n\n".join(lines)), local


def _ask(it: dict) -> str:
    pl = "\n".join(f"- {i}: {ns[0]}" + (f" (also {', '.join(ns[1:4])})" if len(ns) > 1 else "") for i, ns in it["places"]) or "(none)"
    return ASK.format(event=it["event"]["summary"], max=generate.MAX_SETTING_WORDS, places=pl)


def _tok(words: int) -> int:
    return round(words * TOK_PER_WORD)


def _cost(tin: int, tout: int, price) -> float | None:
    return (tin * price[0] + tout * price[1]) / 1e6 if price else None


def _event_tokens(it: dict, book, check: bool) -> tuple[int, int]:
    passage = len(_window(it, book)[0].split())
    tin, tout = _tok(passage + len(_ask(it).split()) + SYSTEM_WORDS), OUT_TOKENS
    if check:
        tin += _tok(passage + CHECK_WORDS + OVERHEAD_WORDS)
        tout += CHECK_OUT_TOKENS
    return tin, tout


def estimate(doc: dict, book, price: tuple | None, prior=None, check: bool = True) -> dict:
    items = plan(doc, book, prior)
    tin = tout = 0
    for it in items:
        a, b = _event_tokens(it, book, check)
        tin, tout = tin + a, tout + b
    return {"events": len(doc.get("events", [])), "asked": len(items), "calls": len(items) * (2 if check else 1),
            "tokens_in": tin, "tokens_out": tout, "cost": _cost(tin, tout, price)}


def _links(doc: dict) -> int:
    return sum(1 for e in doc.get("events", []) if (e.get("setting") or {}).get("place"))


def _generator(book) -> Generator:
    g = Generator.__new__(Generator)
    g.stats, g.book = Counter(), book
    return g


def _verdict(checker, passage: str, claim: str):
    """(verdict, later, moment) for one claim over `passage`; verdict None when the reply cannot be read; `moment` when
    the checker lists it as one action, not a lasting state."""
    v = checker.complete(generate.SYSTEM, generate.VERIFY.format(recap="(none)", claims=f"s0: {claim}", bridge_note="",
                                                                 chapters="(none)"), generate.VERIFY_SCHEMA, prefix=passage)
    vs = v.get("verdicts") if isinstance(v, dict) else None
    if not isinstance(vs, list):
        return None, False, False
    mine = [x for x in vs if isinstance(x, dict) and str(x.get("id", "")).strip() == "s0"]
    later = any(isinstance(r, dict) and str(r.get("id", "")).strip() == "s0" for r in (v.get("later") or []))
    moment = any(str(x).strip() == "s0" for x in (v.get("moments") or []))
    return (mine[0].get("verdict") if mine else ""), later, moment


def _spent(model):
    return lambda: model.usage.cost_usd if hasattr(model, "usage") else 0.0


def backfill(doc: dict, book, model, *, checker=None, price: tuple | None = None, cap: float | None = None,
             check: bool = True, prior=None, log=lambda m: None) -> dict:
    """Add settings to `doc` in place; returns counts. Raises ValueError when a cap is set and the price is unknown.
    `check=False` skips the fact-check (`--no-check`: more recall, a place now and then the text does not put there)."""
    if cap is not None and price is None:
        raise ValueError("a cap needs a known price for the model")
    checker = checker or model
    g = _generator(book)
    items = plan(doc, book, prior)
    before, snapshot = _links(doc), json.dumps(doc, sort_keys=True)
    spent0 = _spent(model)()
    out = {"events": len(doc.get("events", [])), "asked": 0, "added": 0, "stopped": False, "dropped": Counter(),
           "calls": 0, "linked_new": 0}
    check0 = _spent(checker)() if checker is not model else 0.0
    spent = lambda: _spent(model)() - spent0 + ((_spent(checker)() - check0) if checker is not model else 0.0)  # noqa: E731
    ords = _ords(doc)
    for it in items:
        ev = it["event"]
        if cap is not None:
            tin, tout = _event_tokens(it, book, check)
            if spent() + _cost(tin, tout, price) > cap:
                out["stopped"] = True
                log(f"cap ${cap:.2f} reached: stopping before the next event")
                break
        passage, local = _window(it, book)
        ids = {i for i, _ in it["places"]}
        out["asked"] += 1
        r = model.complete(generate.SYSTEM, _ask(it), ASK_SCHEMA, prefix=passage)
        out["calls"] += 1
        where = r.get("where") if isinstance(r, dict) else None
        place = r.get("place") if isinstance(r, dict) else None
        place = place.strip() if isinstance(place, str) and place.strip().casefold() != "none" else None
        if place is not None and place not in ids:
            g.stats["dropped: place id not offered"] += 1
            place = None
        words = where
        if place and (not str(words or "").strip() or str(words).strip().casefold() in generate.NO_SETTING
                      or len(str(words).split()) > generate.MAX_SETTING_WORDS):
            words = next(ns[0] for i, ns in it["places"] if i == place)   # the id was given and is offered: its own name
        c = g._setting_candidate(Candidate("event", "e0", ev["summary"], it["at"], [it["cited"]]), words, passage)
        if c is None:
            continue
        if g._invented_word(c.text, it["at"]):
            g.stats["dropped: setting names a word the book hasn't used"] += 1
            continue
        if check:
            verdict, later, _ = _verdict(checker, passage, CLAIM.format(n=local[it["cited"]], place=c.text))
            out["calls"] += 1
            if verdict is None:
                g.stats["dropped: not checked"] += 1
                continue
            if verdict not in ("supported", "unsure"):
                g.stats["dropped: setting not in the text"] += 1
                continue
            if later:       # the place is only fully shown after the paragraph it cites: the event cannot show it yet
                g.stats["dropped: setting shown only after its event"] += 1
                continue
        setting = {"text": c.text}
        if place is not None:       # an offered id stands only when the checked words name that place
            names = next(ns for i, ns in it["places"] if i == place)
            others = [n for _, ns in offered(doc, it["ord"], "place", prior, other_than=True) for n in ns]
            if generate.match_place(c.text, [(place, names)], others) != place:
                g.stats["kept: place id not named by the words"] += 1
                place = None
        if place is None:
            place = _match(doc, it, c.text, prior)
        if place:
            setting["place"] = place
            out["linked_new"] += 1
        ev["setting"] = setting
        out["added"] += 1
    out["dropped"] = {k: v for k, v in g.stats.items() if k.startswith("dropped")}
    relinked = _link_existing(doc, prior)
    out.update({"changed": json.dumps(doc, sort_keys=True) != snapshot, "linked_before": before, "linked_after": _links(doc),
                "relink": {"settings": sum(1 for e in doc["events"] if e.get("setting")), "linked": relinked}, "cost": spent()})
    out["report"] = {"events asked": out["asked"], "settings added": out["added"], "linked before": before,
                     "linked after": out["linked_after"], "cost": out["cost"]}
    return out


def _match(doc: dict, it: dict, setting: str, prior) -> str | None:
    """`match_place` of a setting's words among the places visible at the event (the fallback for free text)."""
    ords = _ords(doc)
    at = it["ord"] if "ord" in it else ords[it["event"]["from"]]
    seen = [(i, ns) for i, ns in offered(doc, at, "place", prior)]
    others = [n for _, ns in offered(doc, at, "place", prior, other_than=True) for n in ns]   # every visible non-place, as relink
    return generate.match_place(setting, seen, others)


def _link_existing(doc: dict, prior=None) -> int:
    """Link a setting that already has words but no place (the old `relink`, only adding): never removes or changes a link."""
    ords = _ords(doc)
    n = 0
    for ev in doc.get("events", []):
        st = ev.get("setting")
        if not st or st.get("place") or not st.get("text") or ev["from"] not in ords:
            continue
        place = _match(doc, {"ord": ords[ev["from"]], "event": ev}, st["text"], prior)
        if place:
            st["place"] = place
            n += 1
    return n


# ---------------------------------------------------------------- group ties

def _forms(names: list[str]) -> list[re.Pattern]:
    return [re.compile(r"(?<!\w)" + re.escape(n.strip()) + r"(?!\w)") for n in names if len(n.strip()) >= 3]


def _spread(n: int) -> list[int]:
    """0..n-1 in an order that visits evenly spread places first (van der Corput), so a budget filled in this order
    keeps the paragraphs spread over the book."""
    def rev(i: int) -> float:
        f, x, d = 0.0, i, 0.5
        while x:
            f += (x & 1) * d
            x >>= 1
            d /= 2
        return f
    return sorted(range(n), key=lambda i: (rev(i), i))


def _sample(book, hits: list[int]) -> list[int]:
    """The first and last paragraph, then paragraphs spread over the rest, until PERSON_WORDS is filled."""
    if sum(len(book.blocks[s].words) for s in hits) <= PERSON_WORDS:
        return hits
    keep = [hits[0], hits[-1]]
    budget = PERSON_WORDS - sum(len(book.blocks[s].words) for s in keep)
    mid = hits[1:-1]
    for i in _spread(len(mid)):
        w = len(book.blocks[mid[i]].words)
        if w <= budget:
            keep.append(mid[i])
            budget -= w
    return sorted(set(keep))


def _tied(doc: dict) -> set[frozenset]:
    return {frozenset((r["src"], r["dst"])) for r in doc.get("relations", [])}


def plan_groups(doc: dict, book, prior=None) -> list[dict]:
    """One item per person or creature with paragraphs that name it and at least one group it has no tie to yet."""
    groups = offered(doc, 10 ** 9, "group", prior)
    if not groups:
        return []
    tied = _tied(doc)
    owner: dict[str, set] = {}
    for e in doc.get("entities", []) + _prior_entities(prior):
        for n in e["names"]:
            for w in n["value"].split():
                owner.setdefault(w, set()).add(e["id"])
    front = not_story(book)   # a cast list is no evidence of anything
    out = []
    for e in doc.get("entities", []):
        if e["type"] not in ("person", "creature"):
            continue
        forms = [n["value"] for n in e["names"]]
        for n in list(forms):
            for w in n.split():
                if (len(w) > 2 and w[:1].isupper() and owner.get(w) == {e["id"]} and w not in forms
                        and merge._plain(w).casefold().strip(".") not in merge.HONORIFICS):   # "The", "Mr.", "Lord" name no one
                    forms.append(w)
        pats = _forms(forms)
        mine = [(i, ns) for i, ns in groups if i != e["id"] and frozenset((e["id"], i)) not in tied]
        hits = [b.seq for b in book.blocks if b.seq not in front and any(p.search(b.raw) for p in pats)] if pats and mine else []
        if hits:
            out.append({"eid": e["id"], "names": forms, "seqs": _sample(book, hits), "groups": mine})
    return out


def _gwindow(it: dict, book) -> tuple[str, dict[int, int]]:
    local = {s: i + 1 for i, s in enumerate(it["seqs"])}
    return generate.PASSAGE.format(passage="\n\n".join(f"[{local[s]}] {book.blocks[s].raw}" for s in it["seqs"])), local


def _gask(it: dict) -> str:
    gl = "\n".join(f"- {i}: {ns[0]}" + (f" (also {', '.join(ns[1:3])})" if len(ns) > 1 else "") for i, ns in it["groups"])
    return ASK_GROUPS.format(names=", ".join(it["names"][:4]), groups=gl)


def estimate_groups(doc: dict, book, price: tuple | None, prior=None) -> dict:
    items = plan_groups(doc, book, prior)
    tin = tout = 0
    for it in items:
        tin += _tok(len(_gwindow(it, book)[0].split()) + len(_gask(it).split()) + SYSTEM_WORDS)
        tout += OUT_TOKENS
    checks = round(len(items) * GROUP_CHECK_RATE)
    tin += checks * _tok(PERSON_WORDS + CHECK_WORDS + OVERHEAD_WORDS)
    tout += checks * CHECK_OUT_TOKENS
    return {"entities": sum(1 for e in doc.get("entities", []) if e["type"] in ("person", "creature")),
            "asked": len(items), "calls": len(items) + checks, "tokens_in": tin, "tokens_out": tout, "cost": _cost(tin, tout, price)}


def _rel_prefix(doc: dict) -> tuple[str, int]:
    """The generator's relation-id scheme (`<book>.rel.N`) and the highest N in use in this document."""
    prefix = next((r["id"].rsplit(".", 1)[0] for r in doc.get("relations", []) if ".rel." in r["id"]),
                  f"{doc.get('id') or 'book'}.rel")
    top = 0
    for r in doc.get("relations", []):
        m = re.fullmatch(re.escape(prefix) + r"\.(\d+)", r["id"])
        if m:
            top = max(top, int(m.group(1)))
    return prefix, top


def backfill_groups(doc: dict, book, model, *, checker=None, price: tuple | None = None, cap: float | None = None,
                    prior=None, log=lambda m: None) -> dict:
    """Add person-to-group ties to `doc` in place (plain relations: no `kind`, `from` no earlier than the stating
    paragraph, the person's and the group's own `from`). Never creates an entity."""
    if cap is not None and price is None:
        raise ValueError("a cap needs a known price for the model")
    checker = checker or model
    pos = anchors_mod.resolve(doc.get("anchors", []), book.blocks)
    by_seq = sorted((s, a) for a, s in pos.items() if s is not None)
    ords = _ords(doc)
    ents = {e["id"]: e for e in doc.get("entities", []) + _prior_entities(prior)}
    snapshot = json.dumps(doc, sort_keys=True)
    items = plan_groups(doc, book, prior)
    spent0 = _spent(model)()
    check0 = _spent(checker)() if checker is not model else 0.0
    spent = lambda: _spent(model)() - spent0 + ((_spent(checker)() - check0) if checker is not model else 0.0)  # noqa: E731
    stats: Counter = Counter()
    out = {"entities": sum(1 for e in doc.get("entities", []) if e["type"] in ("person", "creature")), "asked": 0, "added": 0,
           "stopped": False, "calls": 0}
    prefix, top = _rel_prefix(doc)
    tied = _tied(doc)
    own = {e["id"] for e in doc.get("entities", [])}
    for it in items:
        passage, local = _gwindow(it, book)
        ask = _gask(it)
        if cap is not None:
            tin = _tok(len(passage.split()) + len(ask.split()) + SYSTEM_WORDS) + _tok(PERSON_WORDS + CHECK_WORDS + OVERHEAD_WORDS)
            if spent() + _cost(tin, OUT_TOKENS + CHECK_OUT_TOKENS, price) > cap:
                out["stopped"] = True
                log(f"cap ${cap:.2f} reached: stopping before the next person")
                break
        out["asked"] += 1
        reply = model.complete(generate.SYSTEM, ask, GROUPS_SCHEMA, prefix=passage)
        out["calls"] += 1
        ids = {i for i, _ in it["groups"]}
        inv = {v: k for k, v in local.items()}
        me = ents[it["eid"]]
        for t in (reply.get("ties") if isinstance(reply, dict) else None) or []:
            if not isinstance(t, dict) or t.get("group") not in ids or not isinstance(t.get("para"), int) or t["para"] not in inv:
                stats["dropped: group not offered or paragraph invalid"] += 1
                continue
            role = t.get("role")
            if role not in CLAIM_ROLE:
                stats["dropped: not membership"] += 1      # "other", or no valid role
                continue
            label = " ".join(str(t.get("label") or "member of").split()).strip(" .,;:")
            if not label:
                label = "member of"
            if kin_label(label):
                stats["dropped: family label, not membership"] += 1
                continue
            pair = frozenset((it["eid"], t["group"]))
            if pair in tied:
                stats["dropped: tie already there"] += 1
                continue
            seq = inv[t["para"]]
            anchor = next((a for s, a in by_seq if s >= seq), None)
            if anchor is None:
                stats["dropped: no anchor"] += 1
                continue
            grp = ents[t["group"]]
            o = max(ords[anchor], ords.get(me["from"], 0), ords.get(grp["from"], 0) if grp["id"] in own else 0)
            if cap is not None and spent() + _cost(_tok(PERSON_WORDS + CHECK_WORDS + OVERHEAD_WORDS), CHECK_OUT_TOKENS, price) > cap:
                out["stopped"] = True
                log(f"cap ${cap:.2f} reached: stopping before the next check")
                break
            verdict, later, moment = _verdict(checker, passage, f'(relation, cited at paragraph {t["para"]}) '
                                      f'{me["names"][0]["value"]} {CLAIM_ROLE[role]} {grp["names"][0]["value"]} (labelled "{label}")')
            out["calls"] += 1
            if verdict is None:
                stats["dropped: not checked"] += 1
                continue
            if verdict != "supported":      # a tie is lasting and shown on a card: "unsure" is not enough here
                stats["dropped: tie not in the text"] += 1
                continue
            if later:
                stats["dropped: tie shown only after its paragraph"] += 1
                continue
            if moment:
                stats["dropped: an action, not a tie"] += 1
                continue
            top += 1
            doc.setdefault("relations", []).append({"id": f"{prefix}.{top}", "src": it["eid"], "dst": t["group"], "label": ROLE_LABEL[role],
                                                     "from": doc["anchors"][o]["id"], "basis": "stated", "evidence": [anchor]})
            tied.add(pair)
            out["added"] += 1
        if out["stopped"]:
            break
    out["dropped"] = dict(stats)
    out.update({"changed": json.dumps(doc, sort_keys=True) != snapshot, "cost": spent()})
    out["report"] = {"people asked": out["asked"], "ties added": out["added"], "cost": out["cost"]}
    return out


def write(path: Path, doc: dict, result: dict, before_errors: set[str], section: str = "backfill", prior=None) -> bool:
    """Nothing changed: nothing written, no .bak, no provenance (returns False). Otherwise validate, copy the original to `<path>.bak`, write atomically, record provenance and the report line."""
    if not result.get("changed"):
        return False
    errs = [e for e in validate.check_index(doc, prior) if e.level == "error" and str(e) not in before_errors]
    if errs:
        raise ValueError(f"{path.name} would become invalid: {errs[0]}")
    doc.setdefault("provenance", {})["updated"] = _now()
    shutil.copy2(path, path.with_name(path.name + ".bak"))
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, path)
    rp = path.with_name(path.name + ".report")
    try:
        report = json.loads(rp.read_text()) if rp.exists() else {}
    except ValueError:
        report = {}
    report.setdefault(section, []).append({"at": doc["provenance"]["updated"], **result["report"]})
    rp.write_text(json.dumps(report, indent=2) + "\n")
    return True
