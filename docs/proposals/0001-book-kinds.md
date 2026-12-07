# Proposal 0001: Book kinds for non-fiction and self-help

- Issue: #13 (ROADMAP §2)
- Status: **Accepted** (2026-12-06), with the decisions recorded in §12. Nothing here is implemented yet; implementation starts with PR 1.
- Spec target: SPEC **v0.2.0** (main is at v0.1.5). Documents that use the new members carry `"lorekeeper": "0.2"`. Every other document stays `"0.1"` and is byte-identical to today's.
- Date: 2026-12-05, decisions 2026-12-06

## 0. Summary

Phase 1 is in place. It added `bookKind` on the index, the view, the series manifest, `/v0` lookup and listings, inference from the EPUB, the build form row and `generate --kind`. Every kind still builds the fiction ("story") index. This proposal covers the rest of #13.

The design keeps today's gating machinery and changes as little as it can:

1. **Concepts, terms, works, principles, practices and frameworks are entities.** They get names, a `from`, facets and ties like any entity. A concept's **definition is its profile facet**. A profile is already a self-contained description (§4.2), and the view shows the entity's last visible one while every earlier one goes to history (§7.3 rule 4). That is exactly how a definition grows. So definitions need no new gating rule, and today's clients, the KOReader plugin included, already show a tapped term's definition, gated.
2. **Two new gated item lists** carry what an entity cannot:
   - `claims`: the argument, as steps with `supports` and `disputes` links that only point backwards.
   - `actions`: what the book has asked the reader to do.
   Each has its own current and history lists in the view, built by the same replacement rule as relations.
3. **Chapter takeaways** are an optional `points` list on a chapter recap, gated with the recap.
4. **New entity types and new tie kinds** (for the concept map) are allowed only in a `0.2` document whose `bookKind` is `non-fiction` or `self-help`. Fiction, an absent `bookKind` and unknown kinds accept exactly the documents 0.1 accepts.
5. **`bookKind` never changes what is visible.** It only chooses what a generator extracts and how a client presents it. Gating is kind-blind, so a wrong kind can cost quality but never spoil.
6. **Old clients degrade by showing less, never more.** `/v0` serves a 0.1 projection of a view unless the client asks for `format=0.2`. The projection drops whole members and never adds one. A client that gates a 0.2 document locally with today's algorithm ignores the new lists and so under-reveals. Registries mark a 0.2 listing with `format`, and today's community client already drops such a result, because its lookup schema is closed.
7. **Mixed-kind series have one rule.** An index's members depend on its own `lorekeeper` and `bookKind`. A view's members depend only on its `lorekeeper`, which comes from the indexes that contribute to it (§7.3 rule 15), never on the view's `bookKind`, which is the current book's. So a fiction book read after a finished non-fiction book gets a `"0.2"` view with `bookKind: "fiction"` that holds the earlier book's claims (§3.11).

**Review round 1 (2026-12-05).** This revision answers a REQUEST CHANGES review. It adds the registry and listing producers to PR 1 (§3.15, §4.5, §9.2, §10), adds the mixed-kind series rules and the mixed-kind conformance cases, now numbered 37 to 39 (§3.11, §3.13, §4.3, §9.1), and makes five points precise: event entity ids (§3.13), evidence in the view and entity lookup (§3.15), a formal projection property (§3.13, §9.1), the exact schema conditionals (§4.2) and checklist state across rebuilds (§8).

**Review round 2 (2026-12-06).** A visible event's `entities` are filtered to the entities in the view (§7.3 rule 10). That closed a leak main had for plain fiction series, so it shipped first on its own as SPEC 0.1.5 (#319, conformance cases 21 and 22). Case 38 asserts that no id from the unread book appears in any visible event.

**Decisions (2026-12-06).** The proposal is accepted with the decisions of §12, applied through the whole document: no `exercise` type (§3.4, §3.9), checklist state per signed-in user on the server (§8), the Gutenberg fixtures `pg1228` and `pg935` (§9.1), the lit-term rule (§8), PR 0 done as #319 and PR 7 dropped (§10), and the new conformance cases renumbered 23 to 39.

## 1. What exists today (the starting point)

| Area | State | Where |
|---|---|---|
| `bookKind` | Optional string on index, view, series manifest (when uniform), `/v0` lookup and listings. Absent or unknown means `fiction`. Not gated. | SPEC §4, §5, §7.3 rule 11, §8.2, §8.7 |
| Inference | Subjects, then chapter-title structure, then one optional model call on the TOC plus up to 1,500 words of each of the first two titled chapters, then the default `fiction`. Returns `{kind, basis, why}`; `why` is stripped from responses that are not choosing screens, because it can quote titles. | `bookkind.py`, `web/app.py kind_only` |
| Entity types | `person, creature, place, group, object, concept, term`. The extraction prompt can already emit `concept` and `term`, and coerces an unknown type to `concept`. | `index.schema.json $defs/entityType`, `generate.py TYPES` |
| Generation per kind | None. A non-fiction build logs `NON_STORY_NOTICE` and builds the story index. | `generate.py:2634` |
| UI per kind | In the Reader, one difference: family trees are hidden for `self-help`. The Library and the book page show a kind label for non-fiction and self-help. | `kinship.js:150`, `graph.js:175`, `library.js:20-23`, `bookpage.js:18` |
| Story detection | `NOT_STORY` treats "Introduction", "Preface", "Foreword", "Afterword" and "Author's note" as never story. That is right for a novel. For non-fiction it is wrong: the thesis usually lives there. | `web/jobs.py:127-146` |
| Schemas | Closed (`additionalProperties: false`), closed enums for entity types, tie kinds, event kinds and facet kinds. `lorekeeper` is `const "0.1"` everywhere. | `schema/*.json` |
| Clients | `gating.js` and `lorekeeper-client.js` validate nothing and ignore unknown members. The KOReader plugin reads only the fields it knows and labels an unknown entity type "Entry". The Reader's Cast tab groups by a fixed `TYPES` list, so an entity of an unknown type passes the filter but is **never drawn**. | `reader.js:32,1765`, `lorekeeper_format.lua:88-95` |
| Examples | Fiction only. The local, gitignored corpus has `pg1228` (*On the Origin of Species*, subjects "Evolution (Biology)", "Natural selection") and `pg935` (Smiles, *Self-Help*, subject "Conduct of life"). `bookkind.infer` settles them as `non-fiction` and `self-help` from their subjects, with no model call (checked 2026-12-06). | `examples/`, README corpus list |

Precedent on versioning: `arc` facets, event `setting`, event `kind` and `bookKind` were all added as optional members inside format `0.1`. This proposal departs from that on purpose. §3.1 explains why, and decision Q1 confirms it.

## 2. Design principles

1. **One gating algorithm for every kind.** `bookKind` is never an input to visibility. Every new item has a `from` anchor compared by ordinal (§7.2), and every link between items points backwards, as `replaces` already does.
2. **Reuse before adding.** A new concept is modelled first as an entity, a facet, a tie or a recap. A new list is added only when the item is neither a property of one entity nor a happening.
3. **The fiction format is frozen.** For `bookKind` absent, `fiction` or unknown, the 0.2 index schema accepts exactly the set of documents the 0.1 schema accepts. Every existing conformance case keeps its expected view byte for byte.
4. **Degrade by omission.** A projection to an older format only removes members. It never re-labels an item in a way that could show it earlier.
5. **Counts and shapes come from visible items only.** That includes tab presence, "N of M", empty slots in a framework, and checklist progress (§6).

## 3. SPEC deltas (section by section, normative text drafted)

New or changed normative text is quoted. Text not quoted here is unchanged.

### 3.0 Header

> # Lorekeeper Specification — v0.2.0 (draft)
>
> … The format version that documents carry changes only when a valid document changes shape. Version 0.2.0 adds the members of §4.9 to §4.11 for books of the kinds `non-fiction` and `self-help`. An index or view that uses none of them is still written as `"lorekeeper": "0.1"` and is unchanged; one that uses any of them carries `"0.2"`. Series manifests, listings, share bundles and discovery documents stay `"0.1"`.

### 3.1 Why bump the document version (rationale, informative)

Arcs and settings were added inside `0.1` because an old client that ignored them lost decoration, not meaning. A non-fiction companion is different: an old client that ignores `claims` and `actions` shows a book whose main content is missing, with no hint why. A distinct format value helps three parties:

- A client can say "this companion needs a newer app" instead of rendering a misleading empty page.
- A registry can see a version mismatch rather than a silent schema failure.
- The schema can forbid the new members in a `0.1` document, which keeps the fiction set fixed.

The cost: a strict 0.1 validator rejects a 0.2 document outright. That is safe, since it shows nothing. Decided in Q1.

### 3.2 §2 Concepts

Add:

> - **Book kind**: what sort of book a work is (`fiction`, `non-fiction`, `self-help`, …). It decides which members an index may carry (§4.9) and how a client presents it. It never decides what is visible (§7).

### 3.3 §4 Index document: `bookKind` paragraph

Replace the paragraph with:

> `bookKind` (optional) says what kind of book the index describes. The known values are `fiction`, `non-fiction` and `self-help`; any other non-empty string is valid, so later kinds need no schema change. Absent means `fiction`. It is not `kind`, which is the document kind (`index`, `series`, `view`). A client that does not know a value treats it as `fiction`.
>
> The members of §4.9 to §4.11 (the entity types `work`, `principle`, `practice` and `framework`; the tie kinds `structure`, `cause`, `contrast`, `application` and `attribution`; `claims`; `actions`; and the `points` of a chapter recap) MAY appear only in an index with `"lorekeeper": "0.2"`. An index with `"lorekeeper": "0.2"` MUST have `bookKind` `non-fiction` or `self-help`. Both kinds may use every one of these members; the kind says which a producer is expected to fill (§4.9) and how a client presents the book. A `0.2` index that uses none of them SHOULD be written as `0.1`. These rules are about index documents. A view follows §7.3 rule 15 instead, because its `bookKind` is the current book's while its items can come from earlier books.

### 3.4 §4.2 Entities: `type`

> - `type`: `person`, `creature`, `place`, `group`, `object`, `concept` or `term`, and in a non-fiction or self-help index (§4) also `work`, `principle`, `practice` or `framework`.
>   - A `concept` is an idea the book discusses (a theory, a mechanism, a phenomenon).
>   - A `term` is a word or phrase the book gives a special meaning (jargon, a coined name).
>   - A `work` is a text or other work the book cites: a book, article, study, speech or law.
>   - A `principle` is a rule or belief the author holds the reader should live or work by.
>   - A `practice` is something the reader can do repeatedly (a habit, a technique, a routine).
>   - A `framework` is a named structure the author builds from parts (the "four laws", the "seven habits").
>
>   Clients map these to their own labels. There is no `exercise` type: a bounded activity the book sets the reader (a worksheet, a quiz, a week-long experiment) is an action (§4.11), and one the reader is meant to keep doing is a `practice`.

Add after the `facets[].kind` bullet:

> For a `concept`, `term`, `principle`, `practice` or `framework`, the **profile is its definition**: what the book has said the thing is (and, for a practice, how it is done) as of `from`, written to be read on its own. When the book refines or revises a definition, a new profile replaces the old one, which becomes history (§4.6), exactly as a character description grows. A definition MUST NOT include any part the book gives only later. Before the book defines a thing it has named, the entity has no profile. A `work`'s profile says what the work is and what the book uses it for. It gives only the bibliographic details the book has given by `from`.

### 3.5 §4.3 Relations: tie kinds

Add:

> In a non-fiction or self-help index, `kind` may also be:
>
> - `structure`: one is a part, kind or example of the other ("part of", "a kind of", "an example of");
> - `cause`: one leads to, causes or prevents the other;
> - `contrast`: the book sets one against the other ("opposed to", "unlike");
> - `application`: one puts the other into practice ("applies", "a way to practise");
> - `attribution`: one made, wrote, coined or proposed the other ("wrote", "coined", "first described").
>
> These ties connect ideas as the book connects them: each MUST be stated or clearly implied by its evidence, and is a lasting link, never one step of the argument (that is a claim, §4.10). The people of a non-fiction book use the kinds above them as in any index.

Informative: a framework's parts are `structure` ties from each part to the framework. A client draws only the visible ones. See §6.4.

### 3.6 §4.5 Recaps: takeaways

Add after the `"chapter"` bullet:

> In a non-fiction or self-help index a chapter recap MAY carry `points`: one to seven short takeaways of that part of the chapter, each at most 200 characters, in the order the book makes them. Points are part of the recap: gated by its `from`, written as the reader understands things there, held to §6. A client that joins a chapter's parts (above) joins their points in order. The story recap (`scope: "story"`) of a non-fiction index is **the argument so far**; of a self-help index, **the book so far**. The shape is the same; a client SHOULD label it by kind.

### 3.7 New §4.9 Book kinds and their members (overview)

> | Member | non-fiction | self-help | Section |
> |---|---|---|---|
> | Entity types `concept`, `term` (definitions as profiles) | expected | expected | §4.2 |
> | `work`, cited `person` and `group` | expected | as found | §4.2 |
> | `principle`, `practice`, `framework` | as found | expected | §4.2 |
> | Tie kinds `structure`, `cause`, `contrast`, `application`, `attribution` | expected | expected | §4.3 |
> | `claims` | expected | as found | §4.10 |
> | `actions` | rare | expected | §4.11 |
> | `events`, people's ties and settings | when the book narrates (history, biography, memoir) | as found | §4.3, §4.4 |
> | Chapter `points` | expected | expected | §4.5 |
>
> "Expected" tells a producer what to look for; no member is required, and an index with none of them is valid.

### 3.8 New §4.10 Claims

> `claims` (optional) is the argument as the book makes it: `{ id, from, text, evidence, basis, stance?, kind?, entities?, supports?, disputes?, replaces? }`, in reading order.
>
> - `text`: one claim in the index's own words, at most 280 characters, written as the reader understands it at `from` (§6.2). A claim the author makes is stated plainly ("Small habits compound over years"). A claim the author reports names whose it is ("Some economists hold that …").
> - `stance`: `author` (the default) when the author asserts it; `reported` when the author presents someone else's view, whether or not they go on to answer it. A claim is written with the stance it has **at its `from`**. If the author later rejects a view they presented neutrally, that is a later claim that `disputes` it, never a change to the earlier one.
> - `kind`: `thesis` for a main claim of the book or of a chapter, `minor` for a small supporting point; absent for an ordinary step. Clients SHOULD make theses stand out and MAY hide minor claims.
> - `entities`: the entities the claim is about or attributed to (the person or work whose view a reported claim is). Each MUST be visible at the claim's `from`.
> - `supports` and `disputes`: ids of earlier claims this one argues for or against. Each target MUST be revealed at or before this claim's `from`, in the same book or an earlier series book (§5.3). A link always lives on the later claim, so a link is never visible before both ends are.
> - `replaces`: earlier claims of the same stance this one refines or the author revises (§4.6).
>
> ```json
> { "id": "cs.c4", "from": "ch3.para12", "basis": "stated", "evidence": ["ch3.para10", "ch3.para12"],
>   "kind": "thesis", "text": "Reconciliation with Britain can no longer secure the colonies' safety or trade.",
>   "supports": ["cs.c1"], "entities": ["great-britain"] }
> ```

### 3.9 New §4.11 Actions

> `actions` (optional) is what the book has asked the reader to do: `{ id, from, text, evidence, kind?, entities?, replaces? }`, in reading order.
>
> - `text`: the request in the index's own words, in the second person and the imperative ("Keep a list of every task you put off this week"), at most 280 characters. It MUST be something the book asks of the reader, not something it reports others doing.
> - `kind`: `once` (do it one time), `ongoing` (keep doing it) or `reflect` (think or write about it); absent when the book does not say. An exercise the book sets (a worksheet, a quiz, a week-long experiment) is an action, usually `once`.
> - `entities`: the practice, principle or framework the action belongs to, each visible at `from`. A recurring exercise is a `practice` entity, and the actions that ask the reader to do it name that practice.
> - `replaces`: earlier actions this one supersedes ("start with five minutes" → "extend it to twenty").
>
> Clients list current actions in reading order as "What you've been asked to do so far".

### 3.10 §4.6 Replacement

Replace the first sentence of the second paragraph:

> An item MUST only replace items of the same kind (facet ↔ facet, relation ↔ relation, claim ↔ claim, action ↔ action) that are revealed earlier, either in the same book or in an earlier series book. A claim replaces only claims of the same `stance`.

### 3.11 §5 Series

Add to §5:

> Books of one series may have different kinds and formats. Each index is held to §4 by its own `lorekeeper` and `bookKind`: a `"0.1"` index uses none of the members of §4.9 to §4.11, even when an earlier book of the series uses them. Entities, claims and actions merge across books by the rules of §7.3 whatever their kinds. A view's `bookKind` is the current book's (§7.3 rule 11), and its format comes from the indexes that contribute to it (§7.3 rule 15).
>
> In a `"0.1"` index of such a series:
>
> - `carried` MUST NOT hold an entity of a 0.2 type (§4.2). Such an entity is left out of `carried`. A reader without the earlier book's index then sees less, which is safe.
> - A relation endpoint or an event's `entities` MAY name an entity that an earlier `"0.2"` book typed `work`, `principle` and so on (§5.3 allows the reference). The relation's own `kind` stays a 0.1 kind.
> - `replaces` never targets a claim or an action, because the index has none to replace them with.

Informative: what a reader sees in the two directions.

- **Non-fiction book 1, fiction book 2.** At a position in book 2 with book 1 finished, the view is `"0.2"` with `bookKind: "fiction"`. It holds book 1's claims and actions with `book` set to book 1, and its concepts and works. With book 1 not finished, the view is `"0.1"`, unless book 2's own index is `"0.2"`, which a fiction index cannot be.
- **Fiction book 1, non-fiction book 2.** At book 2 the view is `"0.2"` with `bookKind: "non-fiction"`, and it holds book 1's people and events when book 1 is finished.

### 3.12 §6 Content rules

§6.1, add:

> In a non-fiction or self-help index, "the book's own text" is the only source of a definition, a claim or a citation. A definition is the book's, not the field's: a model's or editor's knowledge of what a term usually means MUST NOT fill a gap the book leaves. A cited work carries only the details the book gives by the item's `from`.

§6.2, add:

> A claim, action or definition says what the book has said by its `from`. It MUST NOT anticipate a later chapter ("as the author will show"), and a view presented in order to be refuted later is written with the stance it has at `from` (§4.10). A book that previews its own argument (an introduction that lists what later chapters show) is the book's text, and items MAY rest on the preview, at the preview's anchor.

§6.3, change the two bullets to:

> - Facets, events, recaps, chapter points, claims, actions and relation labels MUST NOT contain more than **8 consecutive words** from the book (after normalization, §3.2). Names, including a work's title, are exempt.
> - Length limits: facet and event 280 characters (a profile facet 800, an arc 400), claim and action 280, chapter point 200, name 120, relation label 80, story recap 1200, chapter recap 2000.

§6.4, add these rows to the table:

> | A 0.2-only member appears only in a `"0.2"` document of kind `non-fiction` or `self-help` | no |
> | Claim and action entities visible at the item's `from` | no |
> | `supports`/`disputes` targets exist, are claims, and are revealed at or before the claim's `from` (series: in the same or an earlier book) | no (series: needs earlier books) |
> | A claim replaces only claims of the same stance; an action only actions | no |
> | `points` only on chapter recaps, 1 to 7, each ≤ 200 characters | no |

### 3.13 §7 Gating algorithm

§7.3 rule 10 is unchanged. Since SPEC 0.1.5 (#319) it already reads:

> 10. **Event entities and settings**: a visible event carries in `entities` only the ids that are in the view's `entities`, in their order. Ids of entities that are not visible are dropped, so a view never names an entity it does not show. A visible event carries its `setting.text` unchanged. It carries `setting.place` only when that entity is in the view's `entities`; otherwise the view keeps the text and drops the link. An event that is not visible contributes nothing, neither its setting nor a place link.

Before 0.1.5, with an earlier book unfinished, a visible event could name the id of an entity only that book introduced. Ids are often name slugs, so that was a spoiler. #319 fixed it for every format, with conformance cases 21 and 22 and a closed-references test over every case; this proposal inherits it unchanged, and case 38 tests it in a mixed-kind series.

§7.3, add rules 12 to 15 after rule 11:

> 12. **Claims**: `R` (rule 3) also takes the `replaces` of visible claims. Visible claims, in the visible-item order, go to `claimHistory` when in `R` and to `claims` otherwise. Each is rendered as `{ id, text, basis, book, stance?, kind?, entities, supports, disputes }`, where:
>     - `entities` keeps only ids in the view's `entities`;
>     - `supports` and `disputes` keep only ids of visible claims (current or history);
>     - `stance` and `kind` are copied when present.
> 13. **Actions**: the same with `actions` and `actionHistory`, each `{ id, text, book, kind?, entities }`.
> 14. **Takeaways**: a chapter in `chapters` carries the recap's `points` unchanged when the recap has them.
> 15. **Format**: the *contributing indexes* are the supplied index of the current book `B` and the supplied indexes of finished books. (Carried entries are not an index, and a supplied index of a book that is neither current nor finished contributes nothing, by §7.2.) The view is `"0.2"` when any contributing index is `"0.2"`, and `"0.1"` otherwise. A `"0.2"` view always has `claims`, `claimHistory`, `actions` and `actionHistory` (possibly empty), and MAY hold 0.2 entity types, 0.2 tie kinds and chapter `points`. A `"0.1"` view has none of them. Which members a view may hold depends on its `lorekeeper` alone, **never on its `bookKind`**: a `"0.2"` view of a fiction book is valid and holds what finished non-fiction books contributed (§5). The format is a property of the documents, never of what is visible.

Rule 15 is what keeps every existing conformance case byte-identical: no existing case has a `"0.2"` index.

Informative, on entity ids in a view. After rules 6, 10 and 12, every entity id a view references is in its `entities`: relation endpoints (rule 6), event entities and setting places (rule 10), and claim and action entities (rule 12). `supports` and `disputes` reference claims, filtered by rule 12 to visible claims. So a view names nothing it does not show, in a mixed-kind series (§3.11) as in any other.

Add §7.3.1:

> **7.3.1 Projection to an older format.** `project(view, "0.1")` turns a `"0.2"` view into one a 0.1 client can read. It:
>
> - removes `claims`, `claimHistory`, `actions`, `actionHistory` and every chapter's `points`;
> - removes each entity whose `type` is not a 0.1 type (with its facets, history, profile and arcs), every relation in `relations` or `relationHistory` with such an entity at either end, and the entity's id from every `events[].entities`. It also removes such an id from `events[].setting.place`, although §6.4 already requires that to be a `place`, which is a 0.1 type;
> - removes the `kind` of a relation (current or history) whose kind is not a 0.1 kind, and keeps the relation;
> - sets `"lorekeeper": "0.1"`.
>
> Let `V` be a `"0.2"` view and `P = project(V, "0.1")`. Then:
>
> - (a) **Deletions only.** `P` can be made from `V` by deleting object members and array elements and by setting `lorekeeper`, with no other change. Every value left in `P` equals the value at the same place in `V`, and arrays keep their order.
> - (b) **No dangling ids.** Every entity id that `P` references (a relation's `src` or `dst`, in `relations` or `relationHistory`, `events[].entities`, `events[].setting.place`) is in `P.entities`. With rule 10 (since 0.1.5), the same holds for `V`, so there is no exception.
> - (c) **Valid.** `P` validates against the view schema as a `"0.1"` view.
> - (d) **Idempotent.** `project(P, "0.1")` equals `P`, and the projection of a `"0.1"` view is that view.
>
> It only removes, so it can only under-reveal. A server MUST produce exactly this projection when asked for a 0.1 view (§8.4).

§7.4, add two bullets:

> - derive anything it shows from invisible items: whether a tab, section or map exists, the number of parts a framework is drawn with, "N of M" counters, or a placeholder such as "not defined yet" MUST be computed from the visible view alone (or from `bookKind`, which is not gated);
> - show reader-kept state (a checked action, a note) for an item that is not visible, or count it.

### 3.14 §7.6 Presentation guidance (informative)

Add:

> - Label tabs and recaps by `bookKind`: the argument so far, key concepts, people and works, what you've been asked to do. A client that does not know the kind presents the book as fiction.
> - A concept map MAY be drawn from the visible ties among concepts, terms, principles, practices and frameworks, as the cast map is drawn from people's ties; it must place nothing from items past the position.
> - Draw a framework only with its visible parts. Do not draw empty slots or "part 3 of 4" unless the book has stated the number by the position (then the number is a visible fact of the profile).

### 3.15 §8 Protocol

§8.1 Discovery, add:

> A server MAY list the index formats it serves as `formats` (for example `["0.1", "0.2"]`); absent means `["0.1"]`.

§8.2 Lookup, add:

> A result carries `format`, the `lorekeeper` value of the index, when it is not `"0.1"`.

§8.4 View, add to "Other parameters":

> `format`: the view format the client reads, `0.1` (the default) or `0.2`. For a `"0.2"` index the server sends the view of §7.3 when `format=0.2`, and its projection (§7.3.1) otherwise. A `format` the server does not serve is `400`.

§8.6 Entity lookup, add:

> `format` (as in §8.4). With `format=0.2`, the response carries `"format": "0.2"`, and each entity also carries `claims` and `actions`: the elements of the view's `claims` and `actions` (current only, not history) whose `entities` include it, unchanged. Without it, the response has no `format` member, is built from the projection (§7.3.1) and has exactly today's shape. Either way the result MUST equal filtering the view (or its projection) for the same position and format.

Informative, on evidence. In the index a claim or action has `evidence`, like a facet, event or relation. The view drops it, as it drops evidence from every item today: a view item is `{ id, text, basis?, book, … }` and never anchors. So the entity lookup is checked against the view as rendered, without evidence or anchors. The test filters `view.claims` by entity id and compares the result with the lookup's `claims`, and does the same for actions.

§8.7 Registries, add:

> A listing carries `format`, the `lorekeeper` of its latest version's index, when that is not `"0.1"`, copied like `bookKind`. Each element of `versions` carries `format` on the same terms for its own index. A lookup result (§8.2), on a server or in a static registry, carries the listing's `format`. A static registry's discovery document carries `formats` (§8.1) when any listing's `format` is not `"0.1"`: `"0.1"` and every format its listings carry, sorted. A registry that does not accept a format refuses the bundle with a finding. A share bundle stays `"lorekeeper": "0.1"` whatever the format of the index inside it.
>
> A static registry cannot project, because a client gates the index itself (§8.7). A client MUST NOT gate an index whose `lorekeeper` it does not read. It SHOULD skip a lookup result or listing whose `format` it does not read, and say that a newer app is needed. An older client that does not know `format` either rejects the result (Lorekeeper's own community client checks results against a closed schema, so it drops one with `format`) or, if it fetches the index, finds a `lorekeeper` value it does not accept (the community client checks the index against the index schema before anything else). Either way it shows nothing. A client that validates nothing and gates the index anyway reads only the 0.1 members, so it under-reveals (§6).

### 3.16 §10 Conformance

Add:

> - **Book kinds.** Cases whose indexes are `"0.2"` expect a `"0.2"` view. A case MAY set `"format": "0.1"`, and then expects the projection (§7.3.1). A client that reads 0.2 views MUST pass every case; a 0.1 client MUST pass every case with `format` `0.1` or with only `0.1` indexes.

### 3.17 §11 Open questions

Add one:

> 9. **Endnotes.** Notes printed at the back of a book are blocks there (§3.1), so what they add is revealed only when the reader reaches them, which is safe but late. Attaching a note's text to the block that calls it is future work, for a proposal of its own.

### 3.18 §12 Changes

> - **0.2.0** (date). Book kinds. Non-fiction and self-help indexes MAY carry:
>   - the entity types `work`, `principle`, `practice` and `framework`, with a profile read as a definition;
>   - the tie kinds `structure`, `cause`, `contrast`, `application` and `attribution`;
>   - `claims` with backward `supports` and `disputes` links, and `actions`;
>   - takeaways (`points`) on chapter recaps.
>
>   Documents using them carry `"lorekeeper": "0.2"`. Fiction documents, and any document that uses none of them, are unchanged and stay `0.1`. Views gain `claims`, `claimHistory`, `actions` and `actionHistory` only when built from a 0.2 index, whatever the current book's kind, and a projection to 0.1 is defined. Listings and lookup results carry `format`. `/v0` view and entity lookup take `format`, defaulting to `0.1`, so existing clients keep getting the views they read. Conformance: new cases 23 to 39; every earlier case is unchanged.

## 4. Schema design

### 4.1 How the kind is expressed

`bookKind` stays where phase 1 put it: a top-level string on index, view and series manifest. The issue's word "kind" collides with the existing document `kind`, so it is not renamed.

### 4.2 One schema file per document type, with a profile per book kind

The issue asks for "one schema per kind". That is met by a profile per kind inside one schema file, and the format docs say so (Q2). Two shapes were considered:

- **(A, decided)** Keep one `index.schema.json`. The schemas are JSON Schema 2020-12 with `additionalProperties: false` on every object, so the frozen 0.1 shape is written as base declarations plus one conditional:
  - **Base declarations** (allowed by `additionalProperties`, seen by the stable-ids walker):
    - `lorekeeper`: `enum ["0.1", "0.2"]`;
    - top-level `properties.claims` (array of `$defs/claim`) and `properties.actions` (array of `$defs/action`);
    - `$defs/recap` gains `properties.points` (1 to 7 strings, each at most 200 characters);
    - `$defs/entityType` becomes `$defs/entityType01` (today's seven values) and `$defs/entityType02` (those plus `work`, `principle`, `practice`, `framework`). `$defs/entity` and `$defs/carriedEntity` take `type: {"$ref": "#/$defs/entityType02"}`;
    - the relation `kind` enum splits the same way into `$defs/relationKind01` and `$defs/relationKind02`, and `$defs/relation` takes `relationKind02`.
  - **The 0.1 profile.** One top-level conditional:
    ```jsonc
    "allOf": [
      { "if":   { "properties": { "lorekeeper": { "const": "0.2" } }, "required": ["lorekeeper"] },
        "then": { "required": ["bookKind"],
                  "properties": { "bookKind": { "enum": ["non-fiction", "self-help"] } } },
        "else": { "properties": {
                    "claims":   false,
                    "actions":  false,
                    "entities": { "items": { "properties": { "type": { "$ref": "#/$defs/entityType01" } } } },
                    "carried":  { "items": { "properties": { "type": { "$ref": "#/$defs/entityType01" } } } },
                    "relations":{ "items": { "properties": { "kind": { "$ref": "#/$defs/relationKind01" } } } },
                    "recaps":   { "items": { "properties": { "points": false } } } } } }
    ]
    ```
  - **The points rule.** `$defs/recap` already has a top-level `if` (scope and text length), so its new rule goes under `allOf` there: `points` is allowed only when `scope` is `"chapter"`.
  - **Completeness.** These six places are every place a 0.2 member can appear in an index: `claims`, `actions`, `entities[].type`, `carried[].type`, `relations[].kind` and `recaps[].points`. Facet kinds, name kinds, event kinds and every other enum are unchanged, so they need no conditional. A test walks both schema versions and fails when an enum or member differs from the 0.1 schema anywhere except these six places (§9.2).
  - **0.1 set unchanged.** A `"0.1"` document meets the `else` branch, which allows exactly today's values in the six places. So the 0.1 set is unchanged by construction, and properties 1 and 2 of §4.4 test it.
  - **Prerequisite.** The spec-keeper writes this conditional and its tests first, before any other part of PR 1 depends on it.
- **(B, not chosen)** Overlay files, `schema/kinds/non-fiction.schema.json` and `schema/kinds/self-help.schema.json`, each `$ref`'d from the main file under its `if`. This reads more literally as "one schema per kind", but it costs a second file per kind to keep in step, and tools that resolve `$ref` by `$id` (the KOReader tests, the docs export) must ship them.

(A) was chosen, because both kinds share every new member and differ only in what a producer is *expected* to fill (§3.7). That is generator policy, not schema, and one file is one source of truth (Q2).

### 4.3 View schema

- `lorekeeper`: `enum ["0.1", "0.2"]`.
- Base declarations as in §4.2: `entityType02`, `relationKind02`, `claims`, `claimHistory`, `actions`, `actionHistory`, and `points` on chapter items.
- One conditional on `lorekeeper` alone, **not on `bookKind`** (rule 15). For `"0.2"`, the four lists are required. Otherwise (`else`) the four lists and `chapters[].points` are `false`, and `entities[].type`, `relations[].kind` and `relationHistory[].kind` take the 0.1 enums.
- So a `"0.2"` view with `bookKind: "fiction"` (a mixed series, §3.11) is valid, and a `"0.1"` view is exactly today's.
- A view facet still carries no `kind`. Definitions arrive as `profile`, as today.

### 4.4 Backward compatibility, stated as testable properties

1. Every document valid under the 0.1 index schema is valid under the 0.2 schema. This is checked on the examples, the conformance fixtures, and a property-based generator over the 0.1 schema if one is cheap.
2. A `"0.1"` index that uses a 0.2 member is invalid, and so is a `"0.2"` index without `bookKind ∈ {non-fiction, self-help}`. A `"0.1"` view with a 0.2 member is invalid; a `"0.2"` view is valid whatever its `bookKind`.
3. For every existing conformance case, `gating.view` output is byte-identical. The existing `conformance --update` must produce an empty diff.
4. `project(view(0.2 index), "0.1")` validates against the 0.1 view schema.
5. An absent `bookKind` means fiction. That is phase 1's rule, unchanged.

### 4.5 Other schemas

- `api.schema.json`:
  - optional `formats` on discovery;
  - optional `format` on lookup results;
  - optional `format` (`const "0.2"`) on the entity-lookup response, and the entities' `claims` and `actions`, required when `format` is present and forbidden when it is absent. The entities' `type` is a free string there today, so it needs no change.
- `listing.schema.json`: optional `format` (`enum ["0.2"]`; absent means `"0.1"`), at the top and on each `versions[]` element. `lorekeeper` stays `const "0.1"`.
- `share.schema.json`: stays `"0.1"`; the embedded index is validated by the 0.2 index schema.
- `series.schema.json`: unchanged.
- `stableids.ID_FIELDS` must list `claims[].id`, `claims[].entities[]`, `claims[].supports[]`, `claims[].disputes[]`, `claims[].replaces[]`, `actions[].id`, `actions[].entities[]` and `actions[].replaces[]`. The schema-walking test in `tests/test_stable_ids.py` fails until it does, but only for fields declared under `properties`, `items` and `$defs` refs: it does not look inside `allOf`/`if`/`then`. So `claims` and `actions` must be declared as top-level `properties` (the conditionals only forbid them), or the walker must learn the conditionals.

## 5. Gating semantics per new item

All new items reuse §7.2 unchanged: visible iff the book is finished, or it is the current book and ordinal(`from`) ≤ ordinal(position). Anchor resolution (§3.6) and locators (§3.8) are untouched, so an unresolved anchor still only delays.

| Item | Becomes visible | Current vs history | Links | What could leak, and the rule that stops it |
|---|---|---|---|---|
| Concept, term, work, principle, practice or framework (entity) | Its earliest name's `from` (first naming, not first definition) | — | Ties need both ends visible (rule 6) | A name in a contents page, cast list or back-of-book index would anchor it too early. `validate.counts_as_use` already refuses contents pages and cast lists as first use. A back-of-book index needs the same rule added (PR 1, validate; PR 3, generator). |
| Definition (profile) | Its `from` | Last visible profile is current; earlier ones are history (rule 4) | — | "Not defined yet" must depend only on the absence of a *visible* profile, never on a hidden one (§7.4 addition). A definition must not include parts given later (§6.2). |
| Conceptual tie | Its `from`, both ends visible | `replaces` as relations | — | A framework drawn with fixed slots discloses its size. Only visible parts are drawn (§7.6). |
| Claim | Its `from` | `replaces` among the same stance → `claimHistory` | `supports`/`disputes` point backwards only, and are filtered to visible claims in the view | "Disputed later in the book" is impossible by construction: the link lives on the later claim. A claim that cites an unfinished earlier book's claim keeps the claim and drops the link (rule 12). |
| Action | Its `from` | `replaces` → `actionHistory` | `entities` filtered to visible | A checklist with "3 of 12 done" must count visible actions only, and a checked state stored for an action id past the position is neither shown nor counted (§7.4 addition). |
| Chapter points | With the chapter recap | Parts joined in order | — | None beyond the recap's. The recap's own end-of-chapter anchoring (`recap_ends`) applies. |
| View `format` | Property of the current and finished books' documents | — | — | Computed from documents, never from visibility. Otherwise a flip from 0.1 to 0.2 mid-book would announce that claims are coming. An unfinished later book's format never counts. |

**Counts, maps and recaps.** The rules for non-fiction are the same as for fiction, with three cases specific to it:

1. **Tabs.** A Reader tab (Argument, To do, Map) is offered by `bookKind`, or by the presence of *visible* items. It is never offered because the index has items further on. An empty tab says "Nothing yet" whether or not hidden items exist.
2. **Concept map.** Built only from visible entities and ties, using the Connections layout rule (seeded from the previous frame, nothing placed from text past the position).
3. **Argument recap.** The story recap must not summarise chapters the reader has not reached. That is the existing §6.2 rule. Today's `HINDSIGHT` does not catch non-fiction forward references, so §7.3 adds general wording for them ("later chapters", "as we will see", "the author goes on to").

**Chapter titles.** Non-fiction chapter titles often *state* the argument ("Why Willpower Fails"). The 0.1.2 masking rule (§7.4 and §7.5: an unread chapter is "Chapter N") already covers them. No change is needed, but it should be called out in the docs.

**The book's own back matter.** Glossaries, indexes, bibliographies and endnotes sit at the end of the spine. Anything resting on them is revealed late, which is safe. The generator must not use them as evidence for an earlier `from`; §6.4's "evidence ordinal ≤ from" already makes that invalid.

## 6. Protocol and client degradation

| Client | Gets | Shows | Spoiler-safe because |
|---|---|---|---|
| Today's KOReader plugin (thin, `/v0`, sends no `format`) | The 0.1 projection | Concepts and terms with their definitions as profile ("Who is this?" on a term works today), the argument recap as "Story so far" (the chapter summaries only when no story recap is visible). No claims, actions or takeaways. Works and practices are dropped. Cosmetic: the "Characters known so far" line counts only cited people. | The projection only removes members (§7.3.1). |
| Today's `lorekeeper-client.js` or `gating.js` gating a fetched 0.2 index locally | The full document | Entities of new types (all gated), ties, recaps. It ignores `claims`, `actions` and `points`. | Its algorithm never emits members it does not know; every entity is still gated by `from`. |
| A strict 0.1 validator | A 0.2 document or view | Nothing (validation fails) | Shows less. |
| Today's community client (Lorekeeper's app, reading a registry) | A lookup result or listing with `format: "0.2"` | Nothing: its lookup and listing schemas are closed, so the result is dropped. If it reached the index anyway, the index schema (`lorekeeper` `const "0.1"`) refuses it before install. | Shows less. |
| A third-party client reading a static registry | A listing with `format`, and the 0.2 index itself (a static host cannot project) | One that knows `format` skips the result and says a newer app is needed (§8.7). One that does not and gates the index anyway shows only 0.1 members. | Under-reveals, as the local-gating row above. |
| Today's web Reader (before PR 5) | A 0.2 view from the updated `gating.js` | Cast groups by a fixed `TYPES` list, so new types would be **silently invisible**, not leaked. PR 1 adds the new types to `TYPE_LABEL`/`TYPE_PLURAL`/`TYPES` so they at least list under Cast and World. | — |
| Updated clients | `format=0.2` | Everything | §7 |

Why `format` defaults to `0.1`: the only way to protect clients that cannot be updated in lockstep (KOReader installs, third-party readers) is for the server to send them what they were written for. A client that wants 0.2 says so once per request. Q3 confirmed this default; defaulting to 0.2 was rejected.

## 7. Generation and checking

Owners: pipeline-engineer, with the prompt-engineer consulted on prompt wording.

### 7.1 Kind settling and story detection

- `bookkind.py` is unchanged. Today the model step runs only when subjects and chapter titles both say nothing (`bookkind.py:184-193`). Before adjusting any threshold, measure the three steps separately on the local corpus (run the model step even where an earlier step answered, in a bench script only).
- **`is_story` becomes kind-aware** (`web/jobs.py`). For `non-fiction` and `self-help`, an author's "Introduction", "Preface" or "Author's note" **is** content. Editor's introductions, publisher's prefaces, "Notes", "Bibliography", "References", "Index", "Glossary" and "Further reading" are back matter. A glossary is never read as evidence for an earlier anchor. Bump `STORY_RULES` so cached metadata is recomputed. This is a real bug-in-waiting today: a non-fiction build drops the thesis chapter.

### 7.2 Extraction per kind

- New prompt sets, `extract-nf-v1` and `extract-sh-v1`, recorded in `provenance.generator.promptSet`, beside `extract-v12` for fiction. Every kind uses the same chunking, bridge and anchor assignment. The model still only proposes content; Python assigns anchors, ids and `from`.
- **Non-fiction reply schema**:
  - entities (all types) with a `definition` for concept and term, committed as a profile, the same way `desc` is committed today;
  - ties, including the conceptual kinds;
  - `claims` (text, stance, kind, supports and disputes by number among claims already in the context block or this reply, entities);
  - `events` only when the passage narrates;
  - chapter summary plus 1 to 7 `points`;
  - the argument-so-far recap.
- **Self-help reply schema**: principles, practices and frameworks with their definition or how-to; `actions` (an exercise the book sets is an action, and a recurring one also a practice); claims (fewer); points; the book-so-far recap.
- **Context block**: the current claims, theses first, and the current actions, under a character budget like `_ties`, so `supports`, `disputes` and `replaces` can point at them. This mirrors how known entities and ties are offered today.

### 7.3 Checks

These run in Python and in the fact-check call.

- **Outside knowledge is the main risk.** A model defines "entropy" from physics, not from the book, or completes a citation from memory. The `VERIFY` prompt for these kinds asks, per definition: does the passage itself define or plainly imply this? Per work: does the passage give this title and every detail stated? The existing unknown-name check (`_checked`: words the book has not used by the anchor) applies to definitions, claims and actions.
- **Stance.** The check asks whether the passage shows the author asserting the claim or reporting another's view. A wrong stance is `unsupported`.
- **Actions** must be addressed to the reader (imperative or "you should"). A description of what someone else did is dropped ("dropped: not asked of the reader").
- **Hindsight** (`HINDSIGHT`) gains general wording such as "as the author will show", "later chapters", "goes on to argue" and "the rest of the book". `ABOUT_THE_TEXT` still refuses "this passage". "The author argues" stays allowed.
- **Links point back.** `supports`, `disputes` and `replaces` numbers that resolve to a later claim, or to nothing, are dropped by code ("dropped: link to a later claim").
- The 8-word copy rule covers claims, actions and points. Titles of works are names and are exempt.

### 7.4 The portrait analogue: definitions that grow

A new `definitions.py` reuses `portraits.py`'s schedule and gates:

- At chapter ends, for concepts, terms, principles and practices mentioned at least twice, it sends the paragraphs that use the name (up to 40, sampled) plus the entity's checked facts.
- It asks for **a definition as the book has given it so far, not a summary of the discussion**.
- The reveal point is the first anchor after the last paragraph used.
- The "lost looks" gate has an analogue: a rewrite must keep every component of the previous definition unless the passages revise it, and the reply names what was revised.
- Death and standing logic does not apply.
- Cost: the portraits stage is the closest analogue. CLAUDE.md records about $0.89 for the descriptions stage on a long novel on Haiku; `portraits.py`'s docstring says about 20 cents a novel. Definitions must be measured, not assumed.

### 7.5 Identity

`merge.py` gains rules for non-person types:

- an acronym matches its expansion when the book links them ("cognitive behavioural therapy (CBT)");
- singular and plural forms match;
- a work's title matches with and without its leading article and subtitle.

The rules for people are unchanged. Hidden-identity handling is unchanged (rarely relevant here).

### 7.6 Downstream modules

| Module | Change |
|---|---|
| `stableids.py` | Claims and actions match like events (chapter window, word overlap, shared entities, one-to-one, `MARGIN`); `points` follow their recap. |
| `audit.py` | Samples claims, actions and definitions as well. |
| `ask.py` | Kind-aware system wording ("the argument", "what the book asks"). `select` adds visible claims and actions to the notes. |
| `arcs.py` | Not run for the new types (Q8). |
| `art.py` | Off for these kinds by default. No concept illustrations; portraits of cited people are deferred until there is demand (Q9). |
| `validate.py` | The §6.4 rows above. `check_names` treats work titles as names. |
| `repair-*` | No change. |

### 7.7 Real-book verification (AGENTS.md)

Measure on at least one non-fiction and one self-help Gutenberg book from the local corpus:

- `pg1228` (Darwin, *On the Origin of Species*): its introduction previews the argument, which makes it a good stress test.
- `pg935` (Smiles, *Self-Help*): anecdote-heavy, few direct asks, so it is a good precision test for actions. Recall is measured on the asks it does make; no other book is downloaded (Q7).
- For Q10, one narrative stretch (history or biography told as a story) from these books or the corpus, to see whether people, events and settings survive the non-fiction prompt.

For each, report:

- the share of definitions the checker and a hand spot-check find supported by the passage;
- the rate of outside-knowledge definitions;
- stance accuracy on 30 sampled claims;
- action precision and recall on two chapters marked by hand;
- the cost per book;
- whether every `supports` link points backwards (it must, by code).

## 8. Reader UI per kind

Owners: frontend-engineer for the UI, web-engineer for any routes. Nothing here changes gating.

| | Fiction (today) | Non-fiction | Self-help |
|---|---|---|---|
| Tabs | Overview, Read, Chapters, Cast, Timeline, Connections, Ask | Overview, Read, Chapters, **Concepts**, **People & works**, **Argument**, **Map**, Timeline (only when visible events exist), Ask | Overview, Read, Chapters, **Practices**, **Framework**, **To do**, Ask |
| Overview | Who's who so far, Chapters so far | **Key ideas so far** (concepts by visible ties and mentions), the argument so far, Chapters so far with takeaways | **What you've been asked to do** (the latest 5), principles so far, Chapters so far with takeaways |
| Recap label | Story so far | The argument so far | The book so far |
| Entry for a concept or term | — | **Definition** (profile), **Earlier definitions** (history), details, connections, claims that involve it, "Where it comes up" | **How to do it** (profile) for a practice, the actions that belong to it |
| Map | People and creatures by ties | **Concept map**: concepts, terms, principles, practices and frameworks by conceptual ties, legend by tie kind | Framework diagram from visible `structure` ties (no empty slots) |
| Read tab | Lit names: people and creatures; places, groups and objects optional; terms never | Option "Light key terms", by the lit-term rule below (Q12) | Same |

Rules to carry over:

- Counts are visible-only.
- Tabs follow §5.
- Content goes through `h()`/`textContent` only.
- Unread chapter titles stay masked.
- The **To do** checklist state is the reader's own, kept per signed-in user on the server, stored the way bookmarks are (Q13), so it follows the reader across devices. It is never in an index, a `/v0` response, a share bundle or a registry, and never shown or counted for an invisible action.
  - **Store.** `web/checklist.py`, `lorekeeper-data/checklist.json` (0600, atomic writes, locked, like `bookmarks.json`). Entries are per user and per edition (the index's `builtFrom` text hash), not per index key: a rebuild is a new version with a new key, and a tick should outlive it, which is what the id and text hash rule below is for. An entry is `{action, textHash, checked}`: the action id, the hash of its normalized text, the time. The text itself is never sent or stored; the Reader hashes the visible text it already has.
  - **Routes** (sketch, settled in PR 5): `GET /api/library/{key}/checklist`, `PUT` and `DELETE .../checklist/{action}` (body `{textHash}` on `PUT`), and `DELETE .../checklist` to clear. Size limits like the bookmarks' (per edition and per user), 422 for a bad entry. With sign-in off the single local user owns them, as with bookmarks.
  - **Keyed by id and text.** Each entry records the action id and a hash of the action's normalized text at the moment it was checked, never the text itself. A checked state applies to a visible action only when both its id and its text hash match.
  - **Why the id alone is not enough.** `stableids` never gives a previous id to a different thing when a rebuild runs with `--previous`, which the web build does. But a build without it numbers ids afresh, and a hand edit can reword an action under the same id. So an id alone could put a tick on a different request.
  - **Rebuilds.** When a visible action has an entry with its id but another text hash, the Reader deletes the entry and the row shows unchecked. An entry whose id matches no action stays, but is never shown or counted. It is pruned when the index's last action is visible (the book is finished) or when the person clears the list. The cost is accepted: a reworded action loses its tick.
  - **Tests** (`run_*.mjs`): same id and text keeps the tick; same id with new text (a different action, or a rewording) shows unchecked and drops the entry; an id that is not visible is neither shown nor counted; an id absent from the rebuilt index is never counted.
- **Lit terms in Read** (Q12). With "Light key terms" on, a term (a `concept`, `term`, `principle`, `practice` or `framework`) lights only on an exact-case match of one of its visible names, and only from the position where the book first defines it: the view must hold its definition (a visible profile). Gating keeps the name itself dark before its own `from`; the definition condition is read from the visible view, so it reveals nothing (§7.4). A name written all in lowercase ("flow") never lights, since it collides with the ordinary word; the term lights only where the book writes it in its own capitalised form ("Flow"), matched exactly. The rule lives beside `readnames.js`'s, with node tests.
- The Argument tab lists current claims in reading order: theses marked, minor claims behind a chip (as small moments are), `reported` claims labelled with whose view they are, and a claim's `supports`/`disputes` shown as "argues for: …" / "answers: …" links to earlier claims only.
- The edit mode treats claims, actions and points as read-only until PR 6 adds the editor ops.

## 9. Conformance and test plan

### 9.1 Conformance (spec-keeper, core-engineer)

**Fixtures.** Two hand-written partial indexes. Partial coverage is valid (§4.7). They are anchored by `seq` and `fill-anchors`, and must pass `validate --epub`:

- **Non-fiction:** *On the Origin of Species* (`pg1228`), the introduction and chapter 1.
- **Self-help:** Smiles, *Self-Help* (`pg935`), chapter 1.

Both books are already in the local corpus (Q7). They are added to the README corpus list with their download commands, and CI pins them by `textHash`, as it already does for the fiction examples.

**Mixed-kind fixture.** Cases 37 to 39 need a two-book series whose books have different kinds. Gating needs no book text, so this is a small synthetic pair (`conformance/fixtures/mixed-kind-1.json`, `-2.json` and a series manifest), as `standalone-arcs.json` already is. Book 2 is a `"0.1"` fiction index with an event naming book 1's `work` entity, which §3.11 allows, and a relation to it; it carries no entity of a 0.2 type. That reference is the point of case 38: with book 1 unread, it must not reach the view.

**New cases**, numbered after the existing 22 (main has cases 1 to 22 since #319):

| # | Checks |
|---|---|
| 23 | A term named before it is defined: entity visible, `profile` null |
| 24 | Definition given: `profile` set |
| 25 | Definition refined: new profile, old one in `history` |
| 26 | Reported claim, then a later author claim that `disputes` it: at the earlier position only the reported claim, no link |
| 27 | Claim `supports` a thesis; the thesis replaced by a refinement: both links kept, thesis in `claimHistory` |
| 28 | Series: a claim in book 2 supports one in book 1, book 1 unfinished: the claim is kept, the link dropped |
| 29 | Same, book 1 finished: the link is kept |
| 30 | Actions accumulate; a superseded action goes to `actionHistory` |
| 31 | An action whose practice entity is visible: `entities` kept |
| 32 | Chapter `points` revealed with their recap, not before |
| 33 | Framework parts: only visible `structure` ties |
| 34 | A `work` entity and an `attribution` tie |
| 35 | Case 27 with `"format": "0.1"`: the projection |
| 36 | Case 33 with `"format": "0.1"`: new types and their ties dropped, `events[].entities` cleaned |
| 37 | Mixed series, non-fiction book 1 (`"0.2"`) then fiction book 2 (`"0.1"`), position in book 2, book 1 finished: the view is `"0.2"` with `bookKind: "fiction"`, holds book 1's claims, actions and `work` entity with `book` set to book 1, and validates against the view schema |
| 38 | Same, book 1 not finished: the view is `"0.1"` and holds nothing of book 1 (rule 15: a book that is not current or finished does not set the format). The event that names book 1's `work` is visible, and its `entities` do not hold that id (rule 10). Negative assertion: no id of an entity that only book 1 introduces appears anywhere in the view: not in `entities`, `events[].entities`, `events[].setting.place`, `relations` or `relationHistory`. |
| 39 | Case 37 with `"format": "0.1"`: the projection, with `bookKind: "fiction"` kept |

**Invariance tests** in `tests/test_gating.py`:

- every pre-existing case's expect is unchanged and still `"0.1"`;
- spoiler properties for claims, actions and points are asserted independently of the fixtures (the existing convention);
- the projection properties (a) to (d) of §7.3.1, checked on every `"0.2"` case. Property (a) is a recursive walk that allows only deleted members, deleted array elements (order kept) and the `lorekeeper` value. Property (b) collects every referenced entity id in `P` and checks each against `P.entities`. The cases hold, between them, a relation and a `relationHistory` entry touching a removed entity, an event naming one, a relation of a 0.2 kind between 0.1 entities, a claim and an action linked to entities, and a profile in `history`;
- a hand-built negative fixture for each property: a projection that leaves one dangling id, or changes one value, must fail the check;
- **closed references**, on every case, old and new: every entity id the view references is in its `entities`. #319 added this test over every conformance case (`test_every_conformance_view_names_only_entities_it_shows`); PR 1 extends it to claims, actions and `supports`/`disputes`, and the JS port is held to the same expected views. On a series case with an unfinished book, no id that only that book introduces appears anywhere in the view.

**Server cases.** Optional `mentions-05-term`: a concept's mentions count only its visible names.

### 9.2 Tests per module

| Area | Tests |
|---|---|
| Schema | Properties 1 to 5 of §4.4. The 0.1-only rule (a fiction document with `claims` is invalid; a `"0.2"` index without a non-fiction or self-help kind is invalid; a `"0.2"` view of kind fiction is valid). Every example validates. The completeness walk of §4.2: the 0.2 schemas differ from the 0.1 ones only in the six places listed. |
| `gating.py` / `gating.js` | Conformance in both languages. `project` in both. `tests/test_js_gating.py` runs the new cases. |
| `validate.py` | Each new §6.4 row, positive and negative. Back-matter evidence after `from` is refused. |
| `stableids.py` | The schema-walking test. Claims and actions keep ids across two rebuild fixtures. No id is reused for another item. |
| Protocol | `format` default and explicit values; `400` for an unknown format; a 0.1 projection served to a request with no `format`; lookup `format` present only for 0.2; the entity lookup's `format`, `claims` and `actions` equal the filtered view, and with no `format` the response is byte-identical to today's. `tests/test_koreader_plugin.py` stays pinned to the routes. |
| Registry (`tests/test_registry.py`, `test_registry_schema.py`) | `make_listing` writes `format` (and on `versions[]`) for a 0.2 bundle and nothing new for a 0.1 one; `check`/`add` accept a 0.2 bundle and the stored listing validates; `build` writes `format` on lookup results and `formats` on the static discovery only when a listing has a 0.2 format; **`build` on a registry of 0.1 listings is byte-identical to today's output**; a listing with `format` on a 0.1 index is refused. |
| Community (`tests/test_community.py`) | A lookup result with `format` it does not read is dropped, not shown; after PR 1, a 0.2 result is shown with its format and a 0.2 index passes `_check_fetched`; a 0.2 index whose listing says `"0.1"` (or the reverse) is refused as a mismatch, like a digest mismatch. |
| Generator | The scripted fake model: kind-specific reply schemas, dropped links to later claims, stance check outcomes, actions not addressed to the reader dropped, kind-aware `is_story`, `definitions.py` gates. No model calls in tests (the existing rule). |
| Reader (node) | `run_*.mjs` for tab presence from visible data only, counts, checklist state for invisible ids hidden, framework drawn without slots, the 0.1 view fallback, and the lit-term rule (exact case, a lowercase-only name never lit, nothing lit before a visible definition). |
| Checklist store (`tests/test_checklist.py`) | Per user and edition; 0600 and atomic; size limits; the id plus text hash rule; never present in an index, a `/v0` response, a share bundle or a registry (tested on the real routes, as bookmarks are). |
| KOReader | `lorekeeper_format.lua` renders definitions, claims and actions with `format=0.2`, and an unknown type as "Entry" (existing). A device check on a real KOReader is owed. |

## 10. Phased PR plan

Each PR keeps SPEC, schemas and code in agreement (AGENTS.md). Roles follow `.claude/agents/`.

0. **PR 0, done as #319 (`fix: hide unread entities named by visible events`, SPEC 0.1.5).** Independent of #13 (Q17).
   - Rule 10 filters `events[].entities` to the view's entities, in `gating.py` and `gating.js`.
   - Conformance cases 21 (book 1 unread: the id is dropped) and 22 (book 1 finished: it is kept), so this proposal's cases start at 23.
   - The closed-references test over every conformance case, and the property over every position of the Sherlock series.
   - The optional `validate` warning was left out: once views filter the id nothing leaks, and generated series name earlier books' entities legitimately, so it would mostly be noise.
1. **PR 1, `feat(spec): book kinds format 0.2, gating and conformance`.** Owners: spec-keeper, core-engineer, client-engineer (`gating.js`), web-engineer (`/v0` `format`, registry and community), and frontend-engineer for the type labels only.
   - SPEC v0.2.0 text (§3 above);
   - the index, view, api, listing and share schemas, with the schema conditional of §4.2 written and tested first;
   - `gating.py` rules 12 to 15 plus `project`, and the same in `gating.js`;
   - `validate.py`;
   - `stableids.ID_FIELDS` with minimal matching;
   - `protocol.py`: `format`, the projection, discovery `formats`, lookup `format`, the entity lookup's `format`, `claims` and `actions`;
   - `registry.py`, every producer of the §8.7 surface: `make_listing` (`format` at the top and on `versions[]`), `check`/`add` (a 0.2 bundle accepted, the stored listing checked by `listing_problems`), and `build` (`format` on each lookup result, `formats` on the static discovery only when needed, so a 0.1 registry builds byte-identically);
   - `web/community.py`: read `format` on lookup results and listings, refuse a listing whose `format` does not match the fetched index's `lorekeeper`, and accept 0.2 indexes in `_check_fetched`;
   - the two hand-written fixtures (`pg1228`, `pg935`), the synthetic mixed-kind pair, and cases 23 to 39;
   - `docs/format.html` and `protocol.html`;
   - the new types in `dom.js` and `reader.js` `TYPES`, so a 0.2 index never hides entries in today's Reader.

   No generator change, so no 0.2 index can be built yet; only the fixtures are 0.2. A hand-written 0.2 index can still be shared, which is why the registry and community surface lands here rather than later: SPEC, schemas and every producer stay in agreement from the first PR.
2. **PR 2, `feat(clients): read 0.2 views`.** Owners: client-engineer, docs-writer.
   - The KOReader plugin sends `format=0.2`. By kind, it shows "What is this?", "The argument so far", "What I've been asked to do" and the takeaways.
   - Docs for `lorekeeper-client.js` (`project` exported).
3. **PR 3, `feat(generate): non-fiction indexes`.** Owner: pipeline-engineer.
   - Kind-aware `is_story`, `extract-nf-v1`, the checks of §7.3, `definitions.py`, the identity rules, stableids matching for claims, `audit` and `ask`.
   - `NON_STORY_NOTICE` is removed for non-fiction.
   - Benched on `pg1228` and one narrative stretch (§7.7), with the numbers in the PR. The PR records whether memoir and history quality suffers under the non-fiction prompt; only if it does is a `narrative-non-fiction` kind reconsidered (Q10).
4. **PR 4, `feat(generate): self-help indexes`.** Owner: pipeline-engineer. `extract-sh-v1`, actions, practices, frameworks; benched on `pg935`.
5. **PR 5, `feat(reader): non-fiction and self-help companions`.** Owners: frontend-engineer, web-engineer.
   - §8: tabs, Overview cards, the concept map (reusing `islands.js` with a type and tie-kind filter), the framework view, the lit-term rule, the To do checklist and its per-user store and routes (web-engineer, modelled on bookmarks);
   - phone layout;
   - edit mode read-only for the new items.
6. **PR 6, `feat(editor): claims, actions and takeaways`.** Owners: web-engineer, frontend-engineer. `add/edit/delete-claim`, `-action` and `-points` ops, the same wording checks, reapplied after a rebuild.

A pictures PR for these kinds is dropped from the plan until there is demand (Q9): pictures stay off by default, with no concept illustrations, and portraits of cited people are deferred.

PRs 3 and 4 can run in parallel after PR 1. PR 5 needs PR 1 for data shapes and can start on the fixtures before PRs 3 and 4 land.

## 11. Failure modes of kind inference, and their cost

Misclassification never spoils, because gating is kind-blind (principle 1). It costs quality:

| Book | Likely inference | Effect | Mitigation |
|---|---|---|---|
| Memoir, biography, narrative history | non-fiction (subjects) | Needs people and events as much as concepts | The non-fiction prompt keeps events and people when the passage narrates (§3.7 "when the book narrates"); Q10 |
| Self-help fable (*Who Moved My Cheese*), philosophical novel | fiction or self-help | Story extraction misses the asks, or self-help extraction misses the plot | User override in the build form (exists); Q11 |
| Essay collections, textbooks, reference works | non-fiction | Claims across unrelated essays read as one argument | Chapter-scoped theses; the "argument so far" recap resets its framing per part; a future `reference` kind |
| Poetry, plays | fiction (structure rule) | Fine as today | — |
| No subjects, unnumbered titles, no model | default `fiction` | A non-fiction book gets a story index | The build form shows "Detected: Fiction" with "The usual guess: fiction.", and the person corrects it |
| The model call | Reads up to 60 TOC titles and about 1,500 words of each of the first two titled chapters that are not front matter | Reads only the opening; `why` is stripped outside choosing screens (exists) | — |
| A rebuild changes the kind | — | Ids of the old shape do not match the new | `stableids` keeps an entity's id when id and names agree even if its type changed, and matches by name evidence only between compatible types. Claims and actions need their own matching (§7.6). Picture sets and edits keep working where ids survive. |

## 12. Decisions

The maintainer delegated these calls to the chief of staff, who decided them on 2026-12-06. The principles used: keep the spoiler guarantee and the fiction format untouched, choose the smallest surface that can grow additively later, reuse existing mechanisms, and stay consistent with how the app already behaves. Each decision is applied in the sections named.

1. **Q1, version bump: yes.** Documents that use the new members carry `"lorekeeper": "0.2"`; fiction stays frozen at the 0.1 shapes. Reason: an old client that ignored claims and actions would show a non-fiction companion with its main content missing and no hint why. A distinct format lets clients say a newer app is needed, lets registries see the mismatch, and lets the schema forbid the new members in a 0.1 document (§3.0, §3.1).
2. **Q2, schema layout: one `index.schema.json` with `if`/`then` profiles.** Reason: one source of truth. Both kinds share every new member and differ only in what a producer is expected to fill, which is generator policy. The "one schema per kind" wording of #13 is met by a profile per kind, and the docs say so (§4.2).
3. **Q3, `/v0` default format: `0.1`, with the projection; clients opt in with `format=0.2`.** Reason: protecting deployed clients that cannot be updated in lockstep (KOReader installs, third-party readers) wins over relying on them to ignore unknown members (§3.15, §6).
4. **Q4, definitions: reuse `profile`, no new facet kind.** Reason: no gating change, and today's clients, the KOReader plugin included, already show a definition gated (§3.4).
5. **Q5, entity types: add `work`, `principle`, `practice` and `framework`; no `exercise`.** Reason: an exercise the book asks the reader to do is an action, and a recurring one is a practice; two homes for one thing invite inconsistent extraction. `framework` is an entity type, not a `group`, because it has parts and its own view. More types can come later as an additive 0.2.x change (§3.4, §3.7, §3.9, §4.2).
6. **Q6, names: `claims`, `actions` and `points`, as drafted.** Reason: plain words that do not collide with existing members (§3.6, §3.8, §3.9).
7. **Q7, example books: `pg1228` (Darwin, *On the Origin of Species*) for non-fiction and `pg935` (Smiles, *Self-Help*) for self-help, from the local corpus.** Reason: both are already there and settle to the right kind from their subjects; no new downloads (§1, §7.7, §9.1).
8. **Q8, arcs: none for the new types for now.** Reason: arcs summarise a character's book; nothing shows the new types need one, and they can be added later (§7.6).
9. **Q9, pictures: off by default for non-fiction and self-help, no concept illustrations, portraits of cited people deferred.** The pictures PR (old PR 7) is dropped from the plan until there is demand. Reason: no measured need, and a concept has no look to draw (§7.6, §10).
10. **Q10, narrative non-fiction: no new kind.** The non-fiction prompt keeps people, events and settings when the passage narrates (§3.7). Reason: the smallest surface first. PR 3's bench records memoir and history quality, and a `narrative-non-fiction` kind is revisited only if it suffers (§7.7, §10).
11. **Q11, fiction using 0.2 members: no, not in 0.2.** Reason: the fiction format stays frozen; this can be revisited later as an additive change (§3.3).
12. **Q12, lit terms in Read: exact case only, and only from the first definition on.** A term lights only on an exact-case match of one of its names, and only from the position where the book first defines it. A lowercase common-word term ("flow") does not light unless written in the book's own capitalised form. Reason: lowercase terms collide with ordinary words, and lighting a word before the book has said what it means helps nobody. Note on the mechanism: gating holds a term's name back only until the name's own `from` (its first naming), so "from the first definition" is a check the Reader makes on the visible view (the term has a visible profile), which is safe by §7.4 (§8).
13. **Q13, checklist state: per signed-in user on the server, stored like bookmarks.** Reason: the app already keeps reader-owned state that way, and a checklist should follow the reader across devices. It is never in an index, `/v0`, a share bundle or a registry, never shown or counted for an invisible action, and keyed by action id plus text hash as drafted (§8, §9.2, §10).
14. **Q14, quoting: the 8-word rule stays absolute,** definitions included. Reason: copyright, and one rule for every kind (§3.12).
15. **Q15, endnotes: notes stay revealed where they sit in the spine.** Reason: safe, if late. Attaching a note to its call site would be a text-model change and its own proposal (§3.17).
16. **Q16, mixed-kind series: allowed as drafted.** A view's kind is the current book's and its format comes from the contributing indexes, so a `"0.2"` view of a fiction book holds a finished non-fiction book's claims. Reason: the alternative would make rule 15 depend on `bookKind` and hide content the reader has read (§3.11, §3.13, cases 37 to 39).
17. **Q17, event entity ids: resolved and shipped as #319 (SPEC 0.1.5).** Rule 10 filters `events[].entities` to the view's entities. Reason: the leak existed on main for plain fiction series, so it was fixed on its own first. PR 0 of the plan is done, and this proposal's conformance cases start at 23 (§3.13, §10).

Status: accepted with the decisions above. Implementation starts with PR 1.
