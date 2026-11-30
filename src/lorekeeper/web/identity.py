"""Duplicate entities in generated indexes: find them, merge them, undo a merge, remember "not the same".

Entity ids are series-scoped, so a merge rewrites every generated index of the series (all versions
of all books), and a pair is looked for across all of them. Only generated indexes (our own files)
are ever changed. Before a merge the affected files are copied to `merges/<id>/`, which is what undo
restores. Hand edits (`editor.py`) go through the same `_commit` and journal, so one "Undo" covers both.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import threading
import time
import uuid
from pathlib import Path

from .. import epub, joins, merge, validate

# Pairs merged without asking: the names alone tell a reader they are one (the same name, or a
# fuller form of it), and a model reading both entries and the book's text agrees. A looser link is
# merged only when it runs through a proper name (`auto_ok`): "Aaron" or "Van Helsing" is someone,
# while a shared descriptor such as "the stranger" is how a hidden identity looks, so that stays
# for review.
AUTO_REASONS = ("same name", "fuller name")


def auto_ok(reason: str, names_a: list[str], names_b: list[str]) -> bool:
    """May a pair judged "same" be merged without asking, given why it was suggested?"""
    if reason in AUTO_REASONS:
        return True
    if reason == "shared alias":
        shared = {merge.core(n) for n in names_a} & {merge.core(n) for n in names_b}
        return any(merge.proper_name(n) for n in [*names_a, *names_b] if merge.core(n) in shared)
    if reason == "described alike":   # proposed from descriptions: only if nothing about either is a descriptor
        return all(merge.proper_name(n) for n in [*names_a, *names_b])
    return False


class BadMerge(ValueError):
    """A hand merge that asks for something impossible (a name neither entry has)."""


HIDDEN = "The book keeps it hidden that these are one until later. Give the paragraph where it is revealed."


class HiddenIdentity(RuntimeError):
    """A merge that would join a hidden identity before the book reveals it (HTTP 409): the judge marked the pair
    hidden, or the merge would make an entry show two names before the text links them (`joins`)."""

    def __init__(self, message: str = HIDDEN, code: str = "hidden-identity") -> None:
        super().__init__(message)
        self.code = code


class Identity:
    def __init__(self, data_dir: Path, library, catalog, jobs, checker=lambda: None, judge_checker=None) -> None:
        self.dir = data_dir / "merges"
        self.library, self.catalog, self.jobs = library, catalog, jobs
        self.checker = checker            # () → a model for proposing pairs (reads the whole cast), or None
        self.judge_checker = judge_checker or checker   # () → the model that judges pairs (few, short, so a strong one)
        self.recorder = None              # the editor's: called with every merge so a rebuild can redo it
        self.reader = epub.read           # path → epub.Book (the editor hands over the app's cache)
        self._texts: dict[tuple, joins.Text] = {}   # a few books' word indexes, for the join check
        self._lock = threading.Lock()
        self._checking: dict[str, str] = {}   # group id → model name while a check runs
        self._check_error: dict[str, str] = {}
        self._tried: set[str] = set()          # groups checked automatically this session
        self._cands: dict[str, tuple[tuple, list[dict]]] = {}   # group id → (key, merge.candidates result)

    # ---- which files ---------------------------------------------------------------------------

    def group(self, key: str) -> tuple[str, list[dict]]:
        """(group id, items) for an index key: every index of its series, or just itself.
        Items are in series reading order so the earliest introduction wins."""
        found = self.library.scan()
        item = found.get(key)
        if item is None:
            raise KeyError(key)
        sid = (item["doc"].get("series") or {}).get("id")
        if not sid:
            return key, [item]
        order = []
        for it in found.values():
            if it["doc"].get("kind") == "series" and it["doc"].get("id") == sid:
                order = [b["key"] for b in it["doc"].get("books", [])]
                break
        members = [it for it in found.values() if it["doc"].get("kind") == "index"
                   and (it["doc"].get("series") or {}).get("id") == sid]
        rank = lambda it: order.index(it["doc"]["series"]["book"]) if it["doc"]["series"]["book"] in order else len(order)  # noqa: E731
        return f"series:{sid}", sorted(members, key=lambda it: (rank(it), it["key"]))

    def _candidates(self, gid: str, items: list[dict]) -> list[dict]:
        """`merge.candidates` for a group, remembered while the bytes of its index files (the digest
        `Library.scan` took of what it parsed) and its "not the same" pairs are unchanged. Every write
        (merge, edit, undo, a build) changes the bytes, so the next call recomputes. Callers get a
        copy: they add verdicts to the pairs."""
        distinct = self.distinct(gid)
        # The stamp is a digest `Library.scan` took of the very bytes it parsed, so the key always
        # describes what the candidates were computed from, whatever happens to the file meanwhile.
        stamp = tuple((str(it["path"]), it["stamp"]) for it in items)   # KeyError if an item has none: fail loudly
        key = (stamp, frozenset(distinct))
        hit = self._cands.get(gid)
        if hit is None or hit[0] != key:
            hit = self._cands[gid] = (key, merge.candidates([it["doc"] for it in items], distinct))
        return copy.deepcopy(hit[1])

    def _busy(self, items: list[dict]) -> bool:
        paths = {str(it["path"]) for it in items}
        return any(j.status in ("queued", "running", "stopping") and j.output in paths and getattr(j, "kind", "index") != "art"
                   for j in self.jobs.jobs.values())   # a pictures run never writes the index

    # ---- queries -------------------------------------------------------------------------------

    def distinct(self, gid: str) -> set[frozenset]:
        return {frozenset(p) for p in self.catalog.state().get("distinct", {}).get(gid, [])}

    def verdicts(self, gid: str) -> dict[str, str]:
        st = self.catalog.state()
        if st.get("judgeVersion") != merge.JUDGE_VERSION:   # judged with an older prompt: check again
            return {}
        return st.get("verdicts", {}).get(gid, {})

    def hidden(self, gid: str) -> dict[str, bool]:
        """Pairs ("keep|drop") the judge found the book keeps hidden at first (a disguise, a later reveal)."""
        st = self.catalog.state()
        return st.get("hidden", {}).get(gid, {}) if st.get("judgeVersion") == merge.JUDGE_VERSION else {}

    def _is_hidden(self, gid: str, a: str, b: str) -> bool:
        h = self.hidden(gid)
        return bool(h.get(f"{a}|{b}") or h.get(f"{b}|{a}"))

    def revealed(self, gid: str) -> set[frozenset]:
        """Pairs merged from a reveal (`merge` with `place`): kept apart before it, so never suggested again."""
        return {frozenset(p[:2]) for p in self.catalog.state().get("revealed", {}).get(gid, [])}

    def _book_loader(self):
        """A function from an index document to its parsed EPUB (None when it isn't on disk), caching
        each book for the lifetime of the function."""
        cache: dict[str, object] = {}

        def load(doc: dict):
            for ed in doc.get("editions", []):
                th = ed.get("textHash")
                if not th or not ed.get("builtFrom", True):
                    continue
                if th not in cache:
                    path = self.library.edition_path(th)
                    try:
                        cache[th] = self.reader(path) if path else None
                    except Exception:   # noqa: BLE001 - judge without the text rather than not at all
                        cache[th] = None
                if cache[th] is not None:
                    return cache[th]
            return None
        return load

    def _has_book(self, docs: list[dict]) -> bool:
        """Is the EPUB of any of these indexes on disk? (A cheap lookup: nothing is parsed.)"""
        return any(self.library.edition_path(ed.get("textHash", "")) for d in docs for ed in d.get("editions", [])
                   if ed.get("builtFrom", True))

    def _texted(self, gid: str) -> dict[str, bool]:
        """Pairs whose verdict was reached with the book's own text in front of the model."""
        return self.catalog.state().get("texted", {}).get(gid, {}) if self.catalog.state().get("judgeVersion") == merge.JUDGE_VERSION else {}

    @staticmethod
    def _cast_sig(docs: list[dict]) -> str:
        """Which people and creatures exist: proposals are redone when this changes."""
        ids = sorted({e["id"] for d in docs for e in d.get("entities", []) if e["type"] in ("person", "creature")})
        return hashlib.sha256("|".join(ids).encode()).hexdigest()[:16]

    def _proposals(self, gid: str, docs: list[dict]) -> list[dict] | None:
        """Model-proposed pairs (merge.propose) for this cast, or None when they need redoing."""
        p = self.catalog.state().get("proposals", {}).get(gid)
        return p["pairs"] if p and p.get("sig") == self._cast_sig(docs) else None

    def duplicates(self, key: str) -> dict:
        gid, items = self.group(key)
        writable = all(it["source"] == "generated" for it in items)
        docs = [it["doc"] for it in items]
        pairs = self._candidates(gid, items)
        # Pairs a model found from descriptions ("Mr. Dursley" / "Uncle Vernon"): judged like the rest,
        # and merged automatically only when every name involved is a proper name (see `auto_ok`).
        have = {frozenset((p["keep"], p["drop"])) for p in pairs} | self.distinct(gid)
        alive = {e["id"]: e for d in docs for e in d.get("entities", [])}
        proposed = self._proposals(gid, docs)
        all_names = merge._entities(docs)   # every name an entry has in any book of the series
        for q in proposed or []:
            if frozenset((q["keep"], q["drop"])) not in have and q["keep"] in alive and q["drop"] in alive:
                kind = merge.caution_kind(all_names[q["keep"]]["names"], all_names[q["drop"]]["names"])
                pairs.append({**q, "sure": False, "reason": "described alike",
                              **({"caution": merge.CAUTIONS[kind], "cautionKind": kind} if kind else {}),
                              "keepNames": [n["value"] for n in alive[q["keep"]]["names"]],
                              "dropNames": [n["value"] for n in alive[q["drop"]]["names"]], "ranked": []})
        verdicts = self.verdicts(gid)
        revealed = self.revealed(gid)
        # A pair merged from a reveal is done; a pair the book keeps hidden at first (a disguise, a later reveal) never
        # reaches the reading view at all: listing it, or the judge's reason, would tell a reader the secret. People
        # still see such pairs through `lorekeeper audit-joins` and the 409 a merge of one answers.
        pairs = [p for p in pairs if frozenset((p["keep"], p["drop"])) not in revealed
                 and not self._is_hidden(gid, p["keep"], p["drop"])]
        for p in pairs:
            v = verdicts.get(f"{p['keep']}|{p['drop']}")
            p["verdict"] = v
            if v:   # a model's reading of both entries beats name rules alone
                p["sure"] = v == "same" and p.get("cautionKind") not in ("two-people", "part")
        pairs = [p for p in pairs if p["verdict"] != "different"]   # judged two things: nothing to ask
        model = self.checker()
        unjudged = sum(p["verdict"] is None for p in pairs)
        texted = self._texted(gid)
        retry = any(p["verdict"] == "unsure" and not texted.get(f"{p['keep']}|{p['drop']}") for p in pairs) \
            and model is not None and self._has_book(docs)   # first pass ran without the text
        if (unjudged or retry or proposed is None) and model is not None and gid not in self._checking and gid not in self._tried and writable:
            # Check new pairs in the background (once per session), then merge the obvious ones.
            self._tried.add(gid)
            self.check(key)
        elif writable and gid not in self._checking and gid not in self._tried:
            # Nothing to judge, but earlier verdicts may now qualify (the policy changed): merge those once.
            self._tried.add(gid)
            try:
                if self.auto_merge(key).get("merged"):
                    return self.duplicates(key)
            except (ValueError, RuntimeError) as e:   # a merge that would break a file is simply not done
                self._check_error[gid] = str(e)
        last = self._journal(gid)[-1:] if self._journal(gid) else []
        return {"pairs": pairs, "writable": writable, "busy": self._busy(items),
                "distinct": sorted(sorted(p) for p in self.distinct(gid)),
                "checking": self._checking.get(gid), "checkError": self._check_error.get(gid),
                "checker": getattr(model, "name", None), "unjudged": unjudged,
                "undo": ({"id": last[0]["id"], "keepNames": last[0]["keepNames"], "dropNames": last[0]["dropNames"],
                          "auto": bool(last[0].get("auto")), "at": last[0]["at"],
                          "kind": last[0].get("kind", "merge"), "what": last[0].get("what")} if last else None)}

    def check(self, key: str) -> dict:
        """Judge every unjudged pair with a model, in the background. Verdicts are cached per group.
        Pairs proposed from descriptions are judged like the rest, and a pair left "unsure" without the
        book's text is judged once more when the EPUB is on disk."""
        gid, items = self.group(key)
        if gid in self._checking:
            return {"checking": self._checking[gid]}
        model = self.checker()
        if model is None:
            raise LookupError("no model available: add a Claude key in Settings or start Ollama")
        judge_model = self.judge_checker() or model
        docs = [it["doc"] for it in items]
        books = self._book_loader()
        have_books = self._has_book(docs)
        done, texted = self.verdicts(gid), self._texted(gid)
        alive = {e["id"] for d in docs for e in d.get("entities", [])}

        def due(k: str) -> bool:
            return k not in done or (done[k] == "unsure" and not texted.get(k) and have_books)
        candidates = self._candidates(gid, items)
        stored = [q for q in self._proposals(gid, docs) or [] if q["keep"] in alive and q["drop"] in alive]
        stale = self._proposals(gid, docs) is None
        if not stale and not any(due(f"{p['keep']}|{p['drop']}") for p in [*candidates, *stored]):
            try:
                self.auto_merge(key)
            except (ValueError, RuntimeError) as e:
                self._check_error[gid] = str(e)
            return {"checking": None}
        self._checking[gid] = judge_model.name
        self._check_error.pop(gid, None)

        def work():
            try:
                known = {frozenset((p["keep"], p["drop"])) for p in candidates} | self.distinct(gid)
                proposed = [{"keep": p["keep"], "drop": p["drop"]} for p in merge.propose(docs, model, known)] if stale else None
                todo = [p for p in [*candidates, *(proposed if proposed is not None else stored)]
                        if due(f"{p['keep']}|{p['drop']}")]
                meta: dict = {}
                found = merge.judge(docs, todo, judge_model, books=books, meta=meta) if todo else {}

                def save(s):
                    if s.get("judgeVersion") != merge.JUDGE_VERSION:
                        s["verdicts"], s["because"], s["texted"], s["hidden"], s["judgeVersion"] = {}, {}, {}, {}, merge.JUDGE_VERSION
                    s.setdefault("verdicts", {}).setdefault(gid, {}).update(found)
                    s.setdefault("because", {}).setdefault(gid, {}).update({k: m["because"] for k, m in meta.items()})
                    s.setdefault("texted", {}).setdefault(gid, {}).update({k: True for k, m in meta.items() if m["text"]})
                    s.setdefault("hidden", {}).setdefault(gid, {}).update({k: m["hidden"] for k, m in meta.items()})
                    if proposed is not None:
                        s.setdefault("proposals", {})[gid] = {"sig": self._cast_sig(docs), "pairs": proposed}
                self.catalog.update_state(save)
                self.auto_merge(key)
            except Exception as e:   # surfaced to the UI; pairs stay as name rules left them
                self._check_error[gid] = str(e)
            finally:
                self._checking.pop(gid, None)
        threading.Thread(target=work, daemon=True).start()
        return {"checking": judge_model.name}

    # ---- changes -------------------------------------------------------------------------------

    def mark_distinct(self, key: str, a: str, b: str) -> None:
        gid, _ = self.group(key)

        def add(s):
            lst = s.setdefault("distinct", {}).setdefault(gid, [])
            if sorted((a, b)) not in lst:
                lst.append(sorted((a, b)))
        self.catalog.update_state(add)

    def auto_merge(self, key: str) -> dict:
        """Merge every pair that is certain: judged "same" and linked by names a reader would take for
        one person (`auto_ok`). Each merge records the model's one-line reason in the journal."""
        gid, items = self.group(key)
        if not all(it["source"] == "generated" for it in items) or self._busy(items):
            return {"merged": 0}
        docs = [it["doc"] for it in items]
        verdicts = self.verdicts(gid)
        because = self.catalog.state().get("because", {}).get(gid, {})
        hidden = self.hidden(gid)   # the book conceals the link at first
        revealed = self.revealed(gid)
        cands = self._candidates(gid, items)
        ents = merge._entities(docs)
        alive = set(ents)
        seen = {frozenset((p["keep"], p["drop"])) for p in cands}
        pool = [(p, p["reason"]) for p in cands if frozenset((p["keep"], p["drop"])) not in revealed]
        for q in self._proposals(gid, docs) or []:
            if frozenset((q["keep"], q["drop"])) not in seen and q["keep"] in alive and q["drop"] in alive \
                    and frozenset((q["keep"], q["drop"])) not in self.distinct(gid) | revealed:
                pool.append(({"keep": q["keep"], "drop": q["drop"], "sure": False}, "described alike"))
        # Entries linked by pairs judged the same form a cluster. A cluster is merged only if no pair
        # among its members was judged otherwise, and any two members that no suggestion links don't
        # carry different full names ("Chloe" fits Chloe Sauvage and Chloe Brun: those stay for a person).
        good: dict[tuple[str, str], str] = {}
        edges: set[frozenset] = set()
        stars: dict[str, list[str]] = {}
        for p, rsn in pool:
            k = f"{p['keep']}|{p['drop']}"
            edges.add(frozenset((p["keep"], p["drop"])))
            if p["sure"] and rsn != "described alike":   # a group that all match one another is folded into one entry
                stars.setdefault(p["keep"], []).append(p["drop"])
            if verdicts.get(k) == "same" and not hidden.get(k) and not hidden.get(f"{p['drop']}|{p['keep']}") \
                    and auto_ok(rsn, ents[p["keep"]]["names"], ents[p["drop"]]["names"]) \
                    and not (ents[p["keep"]]["type"] == "person"
                         and merge.caution_kind(ents[p["keep"]]["names"], ents[p["drop"]]["names"]) == "two-people"):
                good[(p["keep"], p["drop"])] = k
        for keep, drops in stars.items():
            edges |= {frozenset((x, y)) for x in drops for y in drops if x != y}

        def conflict(x: str, y: str) -> bool:
            """Both have a full (multi-word) name and no two of those names are forms of one another."""
            nx = [n for n in ents[x]["names"] if len(merge.core(n)) > 1]
            ny = [n for n in ents[y]["names"] if len(merge.core(n)) > 1]
            return bool(nx and ny) and not any(merge.extends(a, b, loose=True) for a in nx for b in ny)
        parent: dict[str, str] = {}

        def find(x: str) -> str:
            while parent.setdefault(x, x) != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for keep, drop in good:
            parent[find(keep)] = find(drop)
        members: dict[str, set[str]] = {}
        for keep, drop in good:
            members.setdefault(find(keep), set()).update((keep, drop))
        pairs, why = [], {}
        for root, group in members.items():
            names = sorted(group)
            clique = all(frozenset((x, y)) in edges or not conflict(x, y) for i, x in enumerate(names) for y in names[i + 1:])
            clean = all(verdicts.get(f"{k}|{d}") == "same" and not hidden.get(f"{k}|{d}")
                        for k, d in ((p["keep"], p["drop"]) for p, _ in pool) if k in group and d in group)
            if not (clique and clean):
                continue
            for (keep, drop), k in good.items():
                if keep in group:
                    pairs.append((keep, drop, None))
                    if because.get(k):
                        why[k] = because[k]
        return self.merge(key, pairs, auto=True, because=why) if pairs else {"merged": 0}

    def merge(self, key: str, pairs: list[tuple[str, str, str | None]], auto: bool = False,
              because: dict[str, str] | None = None, manual: bool = False, record=None, place=None) -> dict:
        """Apply merges (keep, drop, display name or None) in order to every generated index of the
        group, as one undoable step. A `manual` merge (the person picked the pair) takes the pair out of
        "not the same" in the same step (undo puts it back), must name one of the two entries' names, and
        and every merge (manual or not) is handed to `record(docs, changed, entry, done, names, chosen)`, by
        default the editor's `recorder`, so it can outlive a rebuild.

        A hidden identity is never joined early. A pair the judge marked hidden is refused (`HiddenIdentity`), and so
        is a pair whose fold would make an entry show two names before the book's text links them (`joins`, checked
        in each changed index whose book is on disk, for the merged entry only; an automatic merge skips such pairs
        instead). Both give way to a reveal: `place(items, docs)` (the editor's, for one pair) returns
        `({doc position: None or anchor id}, changed positions, record)`, where None leaves a book before the reveal
        untouched and an anchor links the two entries in the reveal book from there (`merge.link`); later books are
        folded. The pair is then remembered in `revealed` so it is not suggested again (undo forgets it)."""
        with self._lock:
            gid, items, docs = self._writable(key)
            ents: dict[str, list[str]] = {}   # every name an entry has in any book of the group
            for d in docs:
                for e in d.get("entities", []):
                    have = ents.setdefault(e["id"], [])
                    have.extend(n["value"] for n in e.get("names", []) if n["value"].casefold() not in {h.casefold() for h in have})
            counts = merge.word_counts(docs)
            proposals = self._proposals(gid, docs)   # still valid for this cast: carried over to the merged one
            changed: set[int] = set()
            done = []
            into: dict[str, str] = {}   # merged-away id → where it went, so later pairs follow the chain

            def live(i: str) -> str:
                while i in into:
                    i = into[i]
                return i
            names = {k: list(v) for k, v in ents.items()}   # names before the merge, for a manual one's record
            chosen: dict[str, str] = {}
            gone: list[list[str]] = []                      # "not the same" pairs this merge removes
            dist = {frozenset(p) for p in self.catalog.state().get("distinct", {}).get(gid, [])} if manual else set()
            reveal, reveal_rec, skipped = None, None, []
            if place is not None:
                if len(pairs) != 1:
                    raise BadMerge("a merge with a reveal takes one pair")
                reveal, placed, reveal_rec = place(items, docs)
                changed |= set(placed)
            checker = None if place is not None else self._join_checker(items, docs, hand=not auto)
            for keep, drop, name in pairs:
                if manual and name and keep in ents and drop in ents and \
                        name.casefold() not in {n.casefold() for n in ents[keep] + ents[drop]}:
                    raise BadMerge("the name has to be one of the two entries' names")
                was = frozenset((keep, drop))
                keep, drop = live(keep), live(drop)
                if keep == drop or keep not in ents or drop not in ents:
                    continue
                if place is None and (self._is_hidden(gid, keep, drop) or (len(was) == 2 and self._is_hidden(gid, *was))):
                    if auto:
                        skipped.append((keep, drop))
                        continue
                    raise HiddenIdentity()
                if checker is not None:
                    trial = copy.deepcopy(docs)
                    hit = checker(trial, keep, drop, sorted(merge.merge(trial, keep, drop, name, counts)))
                    if hit:
                        if auto:
                            skipped.append((keep, drop))
                            continue
                        raise HiddenIdentity(f"{HIDDEN} ({hit.line()})", code="early-join")
                changed |= set(merge.merge(docs, keep, drop, name, counts, reveal,
                                           shown=reveal_rec["shown"] if reveal_rec is not None else None))
                if reveal is None:      # after a reveal both ids live on (the earlier books keep the dropped one)
                    into[drop] = keep
                done.append((keep, drop))
                if was in dist:      # only a pair that really merged leaves "not the same"
                    gone.append(sorted(was))
                if name:
                    chosen[keep] = name
            if not changed or not done:
                return {"merged": 0, "files": 0, **({"skipped": len(skipped)} if skipped else {})}
            entry = self._commit(gid, items, docs, changed, {
                "keepNames": [ents[k][0] if ents[k] else k for k, _ in done],
                "dropNames": [ents[d][0] if ents[d] else d for _, d in done], "auto": auto,
                "pairs": [[k, d] for k, d in done],     # ids, so pictures drawn for a dropped id find the kept one
                **({"manual": True} if manual else {}), **({"undistinct": gone} if gone else {}),
                **({"reveal": reveal_rec} if reveal_rec is not None else {}),
                **({"because": {k: v for k, v in because.items() if tuple(k.split("|")) in set(done)}} if because else {})})
            if gone:
                def drop_pairs(st):
                    lst = st.setdefault("distinct", {}).setdefault(gid, [])
                    st["distinct"][gid] = [p for p in lst if sorted(p) not in gone]
                self.catalog.update_state(drop_pairs)
            if reveal_rec is not None:
                pair = [*done[0], reveal_rec.get("book")]
                self.catalog.update_state(lambda st: st.setdefault("revealed", {}).setdefault(gid, []).append(pair))
            record = record or self.recorder      # every merge outlives a rebuild, not just a hand one
            if record is not None:
                if reveal_rec is not None:
                    record(docs, changed, entry, done, names, chosen, reveal={**reveal_rec, "linked": sorted(
                        i for i, a in (reveal or {}).items() if a is not None)})
                else:
                    record(docs, changed, entry, done, names, chosen)
            for i in sorted(changed):
                if i not in (reveal or {}):     # a book before or at the reveal keeps the dropped id
                    self._fix_state(items[i]["path"], done)
            if proposals is not None:
                moved, seen = [], set()
                for q in proposals:
                    k, d = live(q["keep"]), live(q["drop"])
                    if k != d and frozenset((k, d)) not in seen:
                        seen.add(frozenset((k, d)))
                        moved.append({"keep": k, "drop": d})
                sig = self._cast_sig(docs)
                self.catalog.update_state(lambda st: st.setdefault("proposals", {}).__setitem__(gid, {"sig": sig, "pairs": moved}))
            return {"merged": len(done), "files": len(changed), "undo": entry["id"], **({"undistinct": True} if gone else {}),
                    **({"skipped": len(skipped)} if skipped else {}), **({"revealed": True} if reveal_rec is not None else {})}

    def _text(self, book) -> joins.Text:
        k = (str(getattr(book, "path", id(book))), len(book.blocks))
        if k not in self._texts:
            if len(self._texts) >= 6:
                self._texts.pop(next(iter(self._texts)))
            self._texts[k] = joins.Text(book.blocks)
        return self._texts[k]

    @staticmethod
    def _names_of(doc: dict, eid: str) -> set[str]:
        return {n["value"].casefold() for e in doc.get("entities", []) if e["id"] == eid for n in e.get("names", [])}

    def _spanning_join(self, trial: dict, old: dict, keep: str, drop: str, book, before: list, hand: bool):
        """The first early join of the merged entry in `trial` (the index after folding `drop` into `keep`) that spans
        the two entries as `old` held them. A name group the text never uses (even with its words in any order) is
        judged unknown: it blocks an automatic merge and is let through for a hand merge (the person decided)."""
        kn, dn = self._names_of(old, keep), self._names_of(old, drop)
        if not kn and not dn:
            return None
        for jn in joins.early_joins(trial, book.blocks, entities={keep}, book=self._text(book), before=before):
            both = {n.casefold() for n in [*jn.names_a, *jn.names_b]}
            if not both <= kn and not both <= dn and not (jn.unused and hand):
                return jn
        return None

    def _join_checker(self, items: list[dict], docs: list[dict], hand: bool = True):
        """A function `(trial docs, keep, drop, changed positions) → joins.Join | None`: the first early join the
        fold of `drop` into `keep` made in an index whose book is on disk (`joins.early_joins` for the merged entry,
        earlier series books' text counting as read), that neither entry showed alone before it. None when no
        index of the group has its book here (nothing can be checked)."""
        load = self._book_loader()
        books = [load(d) for d in docs]
        if not any(b is not None for b in books):
            return None

        def check(trial: list[dict], keep: str, drop: str, changed: list[int]):
            for j in changed:
                if books[j] is None:
                    continue
                jn = self._spanning_join(trial[j], docs[j], keep, drop, books[j], self._before(docs, books, j), hand)
                if jn:
                    return jn
            return None
        return check

    def _before(self, docs: list[dict], books: list, j: int) -> list:
        """Word indexes of the books before `docs[j]`'s book in the group (read before this one begins)."""
        bk = [(d.get("series") or {}).get("book") for d in docs]
        first: dict = {}
        for i, b in enumerate(bk):
            first.setdefault(b, i)
        seen, out = set(), []
        for i, b in enumerate(books):
            if b is not None and bk[j] is not None and first[bk[i]] < first[bk[j]] and id(b) not in seen:
                seen.add(id(b))
                out.append(self._text(b))
        return out

    def replay_held(self, path: Path, doc: dict, keep: str, drop: str, name: str | None, ids=()) -> bool:
        """Should a rebuild NOT redo a recorded merge (no reveal) of `drop` into `keep` in `doc` (the fresh index at
        `path`)? Yes when the judge marked the pair hidden (`ids`: the recorded ids, checked too), or when the fold
        would make an early join (as a hand merge: a name the text never uses is let through). The record stays, so
        a person can redo it with a reveal."""
        key = next((k for k, it in self.library.scan().items() if Path(it["path"]) == Path(path)), None)
        docs, gid = [doc], None
        if key is not None:
            gid, items = self.group(key)
            docs = [doc if Path(it["path"]) == Path(path) else it["doc"] for it in items]
        elif (doc.get("series") or {}).get("id"):
            gid = f"series:{doc['series']['id']}"
        if gid and (self._is_hidden(gid, keep, drop) or (len(ids) == 2 and self._is_hidden(gid, *ids))):
            return True
        load = self._book_loader()
        books = [load(d) for d in docs]
        j = next(i for i, d in enumerate(docs) if d is doc)
        if books[j] is None:
            return False
        trial = copy.deepcopy(doc)
        merge.merge([trial], keep, drop, name)
        return self._spanning_join(trial, doc, keep, drop, books[j], self._before(docs, books, j), hand=True) is not None

    def tidy_names(self, key: str) -> dict:
        """Give every entity with more than one name its best display name (merge.rank_names): the
        obvious name a reader knows them by, not whichever was marked primary last."""
        with self._lock:
            gid, items, docs = self._writable(key)
            counts, surnames = merge.word_counts(docs), merge.family_names(docs)
            names: dict[str, list[tuple[str, str]]] = {}
            for d in docs:
                for e in d.get("entities", []):
                    names.setdefault(e["id"], []).extend((n["value"], n.get("kind", "alias")) for n in e.get("names", []))
            fixed = []
            for eid, ns in names.items():
                if len({v.casefold() for v, _ in ns}) < 2:
                    continue
                best = merge.rank_names([v for v, _ in ns], counts, surnames)[0]
                if {v.casefold() for v, k in ns if k == "primary"} != {best.casefold()}:
                    merge.canonicalize(docs, eid, best, counts, surnames)
                    fixed.append(best)
            if not fixed:
                return {"fixed": 0}
            entry = self._commit(gid, items, docs, set(range(len(items))), {"keepNames": fixed, "dropNames": []})
            return {"fixed": len(fixed), "names": fixed, "undo": entry["id"]}

    def _writable(self, key: str) -> tuple[str, list[dict], list[dict]]:
        gid, items = self.group(key)
        if not all(it["source"] == "generated" for it in items):
            raise PermissionError("only indexes built here can be changed")
        if self._busy(items):
            raise RuntimeError("a build is writing one of these indexes; try again once it has finished")
        return gid, items, [it["doc"] for it in items]

    def _commit(self, gid: str, items: list[dict], docs: list[dict], changed: set[int], meta: dict) -> dict:
        """Validate, snapshot the files for undo, then write. Nothing is written if a file would break."""
        bk = [(d.get("series") or {}).get("book") for d in docs]
        first: dict = {}
        for j, b in enumerate(bk):
            first.setdefault(b, j)
        for i in changed:
            # A series book is checked against one index of each earlier book (the group's first of it), so a
            # reference to an entity of this book before it is revealed stays an error rather than a warning.
            prior = [docs[first[b]] for b in dict.fromkeys(bk) if bk[i] is not None and b is not None
                     and first[b] < first[bk[i]]] if bk[i] is not None else None
            before = {str(e) for e in validate.check_index(json.loads(items[i]["path"].read_text()), prior) if e.level == "error"}
            errs = [e for e in validate.check_index(docs[i], prior) if e.level == "error" and str(e) not in before]
            if errs:   # only what this change itself would break
                raise ValueError(f"this would make {items[i]['path'].name} invalid: {errs[0]}")
        entry = {"id": uuid.uuid4().hex[:12], "group": gid, "at": time.time(), **meta,
                 "files": [str(items[i]["path"]) for i in sorted(changed)]}
        snap = self.dir / entry["id"]
        snap.mkdir(parents=True, exist_ok=True)
        for i in sorted(changed):
            p = items[i]["path"]
            shutil.copy2(p, snap / p.name)
            state = p.with_name(p.name + ".state")
            if state.exists():
                shutil.copy2(state, snap / state.name)
        (snap / "entry.json").write_text(json.dumps(entry, indent=2))
        for i in sorted(changed):
            p = items[i]["path"]
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(docs[i], indent=2, ensure_ascii=False) + "\n")
            tmp.replace(p)
        return entry

    def snapshot(self, key: str, keep: list[Path], meta: dict) -> dict:
        """Journal a change to the pictures (not an index document): copy the files in `keep` into the entry for its undo
        and return the entry. Nothing is copied back by `undo` itself: the caller's `revert` puts back or takes out exactly
        what the entry touched, so pictures share the one undo history of the book's group and an undo never touches
        anything drawn since."""
        gid, _ = self.group(key)
        if len({p.name for p in keep}) != len(keep):
            raise ValueError("two files with one name")
        entry = {"id": uuid.uuid4().hex[:12], "group": gid, "at": time.time(), "keepNames": [], "dropNames": [],
                 **meta, "files": []}
        snap = self.dir / entry["id"]
        snap.mkdir(parents=True, exist_ok=True)
        for p in keep:
            shutil.copy2(p, snap / p.name)
        (snap / "entry.json").write_text(json.dumps(entry, indent=2))
        return entry

    def discard(self, entry_id: str) -> None:
        shutil.rmtree(self.dir / entry_id, ignore_errors=True)

    def latest(self, key: str) -> dict | None:
        """The journal entry `undo` would revert for this key's group."""
        gid, _ = self.group(key)
        journal = self._journal(gid)
        return journal[-1] if journal else None

    def art_entry_filing(self, key: str, text_hash: str, style: str, pid: str) -> tuple[dict, Path] | None:
        """(entry, snapshot folder) of the live pictures entry that filed `pid` in the place of another picture (a fix or a
        redraw, op `redraw`) in this key's group and set, newest first; None when there is none or it was undone (an undo
        removes the snapshot)."""
        gid, _ = self.group(key)
        for e in reversed(self._journal(gid)):
            a = e.get("art") if e.get("kind") == "art" else None
            if (isinstance(a, dict) and a.get("op") == "redraw" and a.get("textHash") == text_hash
                    and a.get("style") == style and pid in (a.get("added") or [])):
                snap = self.dir / e["id"]
                return (e, snap) if snap.is_dir() else None
        return None

    OLDER_UNDOABLE = ("add", "delete", "redraw", "refs")     # pictures ops that may be undone while newer entries exist
    TOUCHED = "A later change touches this picture; undo that first."

    @staticmethod
    def _art_ids(a: dict) -> set[str]:
        """Every picture id a pictures entry names: added, removed, `id` (refs) and a run's `also`."""
        ids: set[str] = set()
        for k in ("added",):
            ids.update(x for x in a.get(k) or [] if isinstance(x, str))
        ids.update(r["id"] for r in a.get("removed") or [] if isinstance(r, dict) and isinstance(r.get("id"), str))
        if isinstance(a.get("id"), str):
            ids.add(a["id"])
        for m in a.get("also") or []:
            if isinstance(m, dict):
                ids.update(x for x in m.get("added") or [] if isinstance(x, str))
        return ids

    @classmethod
    def art_older_conflict(cls, entry: dict, later: list[dict]) -> str | None:
        """Why a pictures entry that is not the latest may not be undone (None: it may). Conservative: anything that is not
        plainly an unrelated change to other pictures counts as touching."""
        a = entry.get("art")
        if entry.get("kind") != "art" or not isinstance(a, dict) or a.get("op") not in cls.OLDER_UNDOABLE:
            return "only the latest change can be undone"
        mine, h, style = cls._art_ids(a), a.get("textHash"), a.get("style")
        for e in later:
            if e.get("kind") != "art":
                continue
            b = e.get("art")
            if not isinstance(b, dict):
                return cls.TOUCHED
            if b.get("op") == "world" and b.get("textHash") == h:
                return cls.TOUCHED
            if b.get("op") == "remove-sets" and b.get("textHash") == h:
                sets = b.get("sets")
                if not isinstance(sets, list) or style in sets:
                    return cls.TOUCHED
            if mine & cls._art_ids(b):
                return cls.TOUCHED
        return None

    def entry(self, key: str, entry_id: str) -> dict | None:
        gid, _ = self.group(key)
        return next((e for e in self._journal(gid) if e["id"] == entry_id), None)

    def removed_pictures(self, key: str, text_hash: str, limit: int | None = 20) -> list[tuple[dict, Path]]:
        """(entry, snapshot folder) of live `delete` entries of this edition that may still be undone, newest first."""
        gid, _ = self.group(key)
        journal = self._journal(gid)
        out = []
        for i in range(len(journal) - 1, -1, -1):
            e = journal[i]
            a = e.get("art") if e.get("kind") == "art" else None
            if not (isinstance(a, dict) and a.get("op") == "delete" and a.get("textHash") == text_hash):
                continue
            snap = self.dir / e["id"]
            if not snap.is_dir():
                continue
            if i != len(journal) - 1 and self.art_older_conflict(e, journal[i + 1:]):
                continue
            out.append((e, snap))
            if limit is not None and len(out) >= limit:
                break
        return out

    def undo(self, key: str, merge_id: str, revert=None) -> dict:
        """Undo the latest entry of the group, or an older pictures entry (add, delete, redraw, refs) that no later entry
        touches. `revert(entry, snapshot folder)` is called for a pictures entry before its snapshot goes, and does the whole
        of its undo; an older entry leaves the journal in place and the later ones stay."""
        with self._lock:
            gid, items = self.group(key)
            journal = self._journal(gid)
            idx = next((i for i, e in enumerate(journal) if e["id"] == merge_id), None)
            if idx is None:
                raise LookupError("only the latest change can be undone")
            entry = journal[idx]
            if idx != len(journal) - 1:
                why = self.art_older_conflict(entry, journal[idx + 1:])
                if why:
                    raise LookupError(why)
            if self._busy(items):
                raise RuntimeError("a build is writing one of these indexes; undo once it has finished")
            snap = self.dir / merge_id
            if entry.get("kind") == "art":
                if revert is None:
                    raise LookupError("this change to the pictures is undone from the pictures")
                revert(entry, snap)
            for f in entry["files"]:
                p = Path(f)
                shutil.copy2(snap / p.name, p)
                state = snap / (p.name + ".state")
                if state.exists():
                    shutil.copy2(state, p.with_name(p.name + ".state"))
            shutil.rmtree(snap)
            if entry.get("reveal") and entry.get("pairs"):
                k_, d_ = entry["pairs"][0]

                def unreveal(st):
                    lst = st.setdefault("revealed", {}).setdefault(gid, [])
                    st["revealed"][gid] = [p for p in lst if frozenset(p[:2]) != frozenset((k_, d_))]
                self.catalog.update_state(unreveal)
            back = entry.get("undistinct")
            if back:    # a hand merge had taken these pairs out of "not the same"
                def put_back(st):
                    lst = st.setdefault("distinct", {}).setdefault(gid, [])
                    lst.extend(p for p in back if p not in lst)
                self.catalog.update_state(put_back)
            return {"undone": merge_id, "kind": entry.get("kind", "merge"), "what": entry.get("what"),
                    **({"art": entry["art"]} if entry.get("art") else {})}

    def _journal(self, gid: str) -> list[dict]:
        if not self.dir.is_dir():
            return []
        out = []
        for d in self.dir.iterdir():
            try:
                e = json.loads((d / "entry.json").read_text())
            except (OSError, json.JSONDecodeError):
                continue
            if e.get("group") == gid:
                out.append(e)
        return sorted(out, key=lambda e: e["at"])

    @staticmethod
    def _fix_state(path: Path, done: list[tuple[str, str]]) -> None:
        """Keep a stopped run's resume state consistent with the merged ids."""
        sp = path.with_name(path.name + ".state")
        if not sp.exists():
            return
        try:
            st = json.loads(sp.read_text())
        except (OSError, json.JSONDecodeError):
            return
        ef = st.get("entity_from", {})
        for keep, drop in done:
            if drop in ef:
                ef[keep] = min(ef.get(keep, ef[drop]), ef.pop(drop))
        sp.write_text(json.dumps(st, indent=2))
