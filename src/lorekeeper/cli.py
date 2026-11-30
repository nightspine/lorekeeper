"""`lorekeeper` command line: authoring and validation tools for index files."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from . import conformance, epub, gating, locators, text, validate


def _provider_choices() -> list[str]:
    from . import llm
    return ["ollama", *llm.PROVIDERS]


def _add_provider_args(s, default: str) -> None:
    """--provider (every registry id), --model, --api-key-file and --base-url, shared by the model-using commands."""
    from . import llm
    envs = ", ".join(f"{llm.PROVIDERS[p]['key_env']}" for p in llm.PROVIDERS if p != "custom")
    s.add_argument("--provider", choices=_provider_choices(), default=default,
                   help="ollama (local), claude (needs `uv sync --extra claude`), openai, gemini, openrouter, mistral, "
                        "groq, xai, deepseek, or custom (any OpenAI-compatible server, with --base-url). "
                        f"Keys come from --api-key-file or the environment ({envs}).")
    s.add_argument("--api-key-file", metavar="PATH", help="file holding the provider's API key (default: its environment variable)")
    s.add_argument("--base-url", help="the server's base URL (the custom provider, or to point a provider at a proxy)")


def _make_model(args, model: str | None = None, provider: str | None = None):
    """The backend for --provider: a key from --api-key-file or the provider's environment variable."""
    from . import llm
    provider = provider or args.provider
    if provider == "ollama":
        return llm.make("ollama", model, url=getattr(args, "ollama_url", "http://localhost:11434"),
                        num_ctx=getattr(args, "num_ctx", 16384))
    key = None
    if getattr(args, "api_key_file", None):
        key = Path(args.api_key_file).read_text().strip() or None
    key = key or llm.env_key(provider)
    if key is None and provider not in ("custom", "claude"):
        var = llm.PROVIDERS[provider]["key_env"]
        raise SystemExit(f"error: no API key for {llm.PROVIDERS[provider]['label']}: set {var} or pass --api-key-file")
    try:
        return llm.make(provider, model, api_key=key, base_url=getattr(args, "base_url", None))
    except ValueError as e:
        raise SystemExit(f"error: {e}") from e


def _load(path: str) -> dict:
    return json.loads(Path(path).read_text())


def _dump(doc: dict) -> str:
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def cmd_blocks(args) -> int:
    for b in epub.blocks(args.epub)[args.start : args.end]:
        print(f"{b.seq}\t{b.spine}\t{len(b.words)}\t{b.fingerprint}\t{b.raw[: args.width]}")
    return 0


def cmd_fill_anchors(args) -> int:
    """Fill fingerprints from seq hints and record the edition the index was built from."""
    index = _load(args.index)
    blocks = epub.blocks(args.epub)
    for a in index["anchors"]:
        if "seq" not in a:
            continue
        fp = blocks[a["seq"]].fingerprint
        if a.get("fp") and a["fp"] != fp:
            print(f"warning: {a['id']}: fingerprint changed", file=sys.stderr)
        a["fp"] = fp
    th = text.text_hash(b.words for b in blocks)
    fh = hashlib.sha256(Path(args.epub).read_bytes()).hexdigest()
    editions = [e for e in index.get("editions", []) if e.get("textHash") not in ("", th)]
    built = next((e for e in index.get("editions", []) if e.get("textHash") in ("", th)), {})
    built.update({"textHash": th, "fileHash": fh, "builtFrom": True})
    index["editions"] = [built, *editions]
    out = _dump(index)
    if args.write:
        Path(args.index).write_text(out)
    else:
        sys.stdout.write(out)
    return 0


def cmd_validate(args) -> int:
    issues: list[validate.Issue] = []
    indexes = [_load(p) for p in args.index]
    if args.series:
        issues += validate.check_series(_load(args.series), indexes)
    else:
        for p, ix in zip(args.index, indexes):
            issues += [validate.Issue(i.level, f"{p}: {i.where}", i.message)
                       for i in validate.check_index(ix)]
    if args.epub:
        series = _load(args.series) if args.series else None
        if len(args.epub) == 1:
            # One book: the only index's, or with --series the last index's (the book being read).
            if len(indexes) != 1 and not series:
                print("--epub needs one book per index, or one book for the only index (or, with --series, "
                      "for the last index)", file=sys.stderr)
                return 2
            books = {len(indexes) - 1: epub.read(args.epub[0])}
        else:
            # One book per index, given in any order: each is matched to its index by the edition the index was
            # built from (`builtFrom` textHash), so the order of the flags never decides what is "earlier".
            books = {}
            for path in args.epub:
                book = epub.read(path)
                th = text.text_hash(b.words for b in book.blocks)
                k = next((n for n, ix in enumerate(indexes) if n not in books and any(
                    e.get("builtFrom") and e.get("textHash") == th for e in ix.get("editions", []))), None)
                if k is None:
                    print(f"{path}: this book is not the edition any of the given indexes was built from "
                          f"(or two --epub files are the same book)", file=sys.stderr)
                    return 2
                books[k] = book
        for k, book in sorted(books.items()):
            # The books before this one in the series' own order, those given: read before this one begins.
            prior = validate.series_prior(series, indexes, k) if series else None
            before = [books[n].blocks for n in range(len(indexes))
                      if n in books and n != k and prior and any(indexes[n] is q for q in prior)]
            where = f"{args.index[k]}: " if len(indexes) > 1 else ""
            issues += [validate.Issue(i.level, f"{where}{i.where}", i.message)
                       for i in validate.check_against_book(indexes[k], book.blocks, book.chapters, prior, before)]
            from . import joins
            pos = {e["id"]: n for n, e in enumerate(indexes[k].get("entities", []))}
            issues += [validate.Issue("warning", f"{where}entities[{pos.get(j.entity, '?')}]",
                                      f"joins {' / '.join(j.names_a)} and {' / '.join(j.names_b)} at {j.shown_pct:.1f}% "
                                      f"before the text links them" + (f" (at {j.linked_pct:.1f}%)" if j.linked_pct is not None else ""))
                       for j in joins.early_joins(indexes[k], book.blocks, before)]
    for i in issues:
        print(i)
    errors = sum(1 for i in issues if i.level == "error")
    print(f"{errors} error(s), {len(issues) - errors} warning(s)", file=sys.stderr)
    return 1 if errors else 0


def _report(args, ok: bool, issues=(), **extra) -> int:
    """Print a registry command's findings: a JSON report with --json, a sentence each otherwise."""
    issues = list(issues)
    if args.json:
        body = {"ok": ok, "errors": [{"where": i.where, "message": i.message} for i in issues if i.level == "error"],
                "warnings": [{"where": i.where, "message": i.message} for i in issues if i.level != "error"], **extra}
        print(json.dumps(body, indent=1, ensure_ascii=False))
    else:
        for i in issues:
            print(i, file=sys.stderr)
        for k, v in extra.items():
            print(f"{k}: {v}")
    return 0 if ok else 1


def cmd_share(args) -> int:
    from . import registry
    try:
        index = _load(args.index)
        series = _load(args.series) if args.series else None
        book = epub.read(args.epub) if args.epub else None
    except (OSError, ValueError) as e:
        return _report(args, False, [validate.Issue("error", "input", str(e))])
    blocks = book.blocks if book else None
    if args.now is not None and not registry.valid_timestamp(args.now):
        return _report(args, False, [validate.Issue("error", "now", f"{args.now!r} is not a UTC timestamp like 2026-11-13T20:00:00Z")])
    bundle, rep = registry.make_bundle(index, series=series, derived_from=args.derived_from, blocks=blocks, now=args.now,
                                       chapters=book.chapters if book else None)
    issues = rep["issues"]
    extra: dict = {}
    gate = rep.get("spoilerGate")
    if gate:
        extra["spoilerGate"] = gate
    if bundle is None:
        return _report(args, False, issues, **extra)
    Path(args.output).write_text(registry.dumps(bundle), encoding="utf-8")
    extra["bundle"] = args.output
    extra["attestations"] = [a["kind"] for a in bundle.get("attestations", [])]
    return _report(args, True, issues, **extra)


def cmd_registry(args) -> int:
    from . import registry
    try:
        if args.registry_cmd == "check":
            ctx, issues = registry.check(args.bundle, args.publisher, args.source)
            return _report(args, ctx is not None, issues, **({"id": ctx["id"], "digest": ctx["digest"]} if ctx else {}))
        if args.registry_cmd == "add":
            listing, issues = registry.add(args.bundle, args.publisher, args.source, args.now)
            return _report(args, listing is not None, issues,
                           **({"id": listing["id"], "version": listing["version"], "digest": listing["digest"]} if listing else {}))
        if args.registry_cmd == "remove":
            notes: list[str] = []
            gone = registry.remove(args.id, args.source, args.reason, args.now, args.with_dependents, notes)
            return _report(args, True, [validate.Issue("warning", "remove", m) for m in notes], id=args.id, removed=gone)
        stats = registry.build(args.src, args.output, args.base_path, args.name)
        return _report(args, True, **stats)
    except registry.RegistryError as e:
        return _report(args, False, [validate.Issue("error", args.registry_cmd, m) for m in str(e).splitlines()])


def cmd_view(args) -> int:
    indexes = [_load(p) for p in args.index]
    series = _load(args.series) if args.series else None
    finished = set(args.finished.split(",")) if args.finished is not None else None
    v = gating.view(indexes, gating.Position(args.book, args.anchor), series, args.order, finished)
    sys.stdout.write(_dump(v))
    return 0


def _locator_from_args(args) -> dict:
    forms = {"block": args.seq, "cfi": args.cfi, "xpointer": args.xpointer}
    given = {k: v for k, v in forms.items() if v is not None}
    if args.spine is not None:
        if (args.word is None) == (args.progress is None):
            raise locators.LocatorError("--spine needs exactly one of --word and --progress")
        given["spine"] = args.spine
        given.update({"word": args.word} if args.word is not None else {"progress": args.progress})
    elif args.word is not None or args.progress is not None:
        raise locators.LocatorError("--word and --progress need --spine")
    if len([k for k in given if k not in ("word", "progress")]) != 1:
        raise locators.LocatorError("give exactly one of --seq, --cfi, --xpointer, --spine")
    return given


def cmd_locate(args) -> int:
    """Simulate a reader: where is a reader (given as a locator), and which anchor have they reached?"""
    index = _load(args.index)
    book = epub.read(args.epub)
    try:
        found = locators.locate(book, _locator_from_args(args))
    except locators.LocatorError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    resolved = locators.resolve_edition(index, book)
    by_id = {a["id"]: a for a in index["anchors"]}
    cur = locators.position(index["anchors"], resolved, found.seq, inclusive=args.inclusive)
    print(f"block    {found.seq}" + ("  (before the first block)" if found.seq < 0 else ""))
    print(f"basis    {found.basis} ({'exact' if found.exact else 'approximate: a fallback decided the block'})")
    if 0 <= found.seq < len(book.blocks):
        print(f"text     {book.blocks[found.seq].raw[:90]}")
    hint = by_id[cur].get("seq") if cur else None
    print(f"anchor   {cur}" + (f"  (seq hint {hint})" if hint is not None else "")
          + f"  [{'inclusive' if args.inclusive else 'finished'}]")
    return 0


def cmd_toc(args) -> int:
    book = epub.read(args.epub)
    print(f"{book.title} — {', '.join(book.authors)} ({book.language}), {len(book.blocks)} blocks")
    from .chapters import label, numbering
    from .web.jobs import mark_story     # the build form's front and back matter rule (stdlib only, like this)
    ends = [c.start for c in book.chapters[1:]] + [len(book.blocks)]
    secs = [{"title": c.title or f"Section {i}", "words": sum(len(b.words) for b in book.blocks[c.start:end])}
            for i, (c, end) in enumerate(zip(book.chapters, ends), 1)]
    mark_story(secs)
    # the first column is the TOC position (what --chapters takes); the label is the chapter number the book states
    for i, (c, s, num) in enumerate(zip(book.chapters, secs, numbering(secs)), 1):
        print(f"{i:3}  {label(num['number']):11}  seq {c.start:5}  {s['words']:6} words  {c.title}")
    return 0


def _parse_ranges(spec: str) -> list[int]:
    out: list[int] = []
    for part in spec.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


def _chunk_mode(args) -> str:
    """--parts, or its alias --whole-chapters; a --chunk-words alone means sized parts; a resumed run keeps the
    mode it was started with; else the provider's default (chapter for a cloud model)."""
    from . import generate
    if args.whole_chapters:
        return "chapter"
    if args.parts:
        return args.parts
    if args.chunk_words:
        return "words"
    if args.resume:
        state = Path(str(args.output) + ".state")
        try:
            recorded = json.loads(state.read_text()).get("chunk_mode") if state.exists() else None
        except (OSError, ValueError):
            recorded = None
        # A state from before the mode was recorded was a words run.
        if state.exists():
            return recorded if recorded in ("words", "chapter") else "words"
    return generate.default_chunk_mode(args.provider)


def cmd_generate(args) -> int:
    from . import generate, llm

    book = epub.read(args.epub)
    opts = generate.Options(
        chapters=_parse_ranges(args.chapters) if args.chapters else None,
        chunk_words=args.chunk_words or generate.default_chunk_words(args.provider),
        chunk_mode=_chunk_mode(args),
        max_part_words=generate.max_part_words(args.provider, args.num_ctx), depth=args.depth, events=not args.no_events,
        verify=not args.no_verify, index_id=args.id, book_kind=None if args.kind == "auto" else args.kind,
        series_id=args.series_id, book_key=args.book_key, license=args.license)
    if args.previous:
        opts.previous = json.loads(Path(args.previous).read_text())
    if args.provider != "ollama":
        # --model keeps its Ollama default; a cloud provider then uses its own default model.
        model = _make_model(args, args.model if args.model != "gemma4:12b-it-qat" else None)
        if args.check_model:
            opts.check_llm = _make_model(args, args.check_model)
    else:
        model = _make_model(args, args.model)
    report = generate.run(book, model, opts, args.epub, args.output, resume=args.resume,
                          log=lambda m: print(m, flush=True))
    print(json.dumps(report, indent=2))
    return 1 if report["validation_errors"] else 0


def cmd_kind(args) -> int:
    from . import bookkind

    book = epub.read(args.epub)
    model = None
    if args.model or args.provider != "ollama":
        model = _make_model(args, args.model)
    print(json.dumps(bookkind.infer(book, model).as_dict(), indent=2, ensure_ascii=False))
    return 0


def cmd_web(args) -> int:
    try:
        import uvicorn

        from .web.app import create_app
    except ImportError:
        print("the web UI needs its extra: uv sync --extra web", file=sys.stderr)
        return 2
    libs = [(Path(d).name or "library", Path(d)) for d in args.library if Path(d).is_dir()]
    epubs = [Path(d) for d in args.corpus if Path(d).is_dir()]
    from .web.app import LOCAL_HOSTS
    allowed = LOCAL_HOSTS if args.host in LOCAL_HOSTS else None
    if allowed is None:
        print("warning: listening beyond localhost; anyone who can reach this port can use it", file=sys.stderr)
    token = args.api_token
    if args.api_token_file:
        try:
            lines = Path(args.api_token_file).read_text().splitlines()
        except OSError as e:
            print(f"cannot read --api-token-file: {e}", file=sys.stderr)
            return 2
        token = lines[0].strip() if lines else ""
        if not token:
            print("--api-token-file is empty", file=sys.stderr)
            return 2
    auth_on = not (args.no_auth or os.environ.get("LOREKEEPER_AUTH", "").strip().lower() in ("off", "0", "false", "no"))
    if not auth_on:
        print("warning: sign-in is off; anyone who can reach this port can use the app", file=sys.stderr)
    app = create_app(Path(args.data), libs, epubs, args.ollama_url, allowed_hosts=allowed, api_token=token,
                     auth=auth_on, initial_password=os.environ.get("LOREKEEPER_ADMIN_PASSWORD") or None)
    from .web import resize
    if resize.problem() is not None:
        print(f"warning: {resize.WARNING}", file=sys.stderr)
    from .web.protocol import api_token as active_token
    if active_token(token):
        print("API token required for /v0")
    print(f"Lorekeeper on http://{args.host}:{args.port}  (data: {Path(args.data).resolve()})")
    # Open progress streams would otherwise hold a shutdown open indefinitely.
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", timeout_graceful_shutdown=3)
    return 0


def cmd_reset_password(args) -> int:
    from .web.auth import Auth
    if not Auth(Path(args.data) / "auth.json").reset_password():
        print("no admin yet: start `lorekeeper web` once", file=sys.stderr)
        return 2
    return 0


def _static_root() -> Path:
    return Path(__file__).resolve().parent / "web" / "static"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def cmd_docs_export(args) -> int:
    """Lay out the docs site as DIR/docs, DIR/css, DIR/fonts, DIR/vendor, DIR/spec.md, DIR/readme.md,
    plus the landing page (the repo's site/ folder: index.html, site.css, site.js, assets) at DIR/ when it exists."""
    import shutil
    static, repo, out = _static_root(), _repo_root(), Path(args.dir)
    docs = static / "docs"
    if not docs.is_dir():
        print(f"no docs site at {docs}", file=sys.stderr)
        return 1
    if out.exists() and not out.is_dir():
        print(f"{out} is not a directory", file=sys.stderr)
        return 2
    if out.is_dir() and any(out.iterdir()) and not args.force:
        print(f"{out} is not empty (use --force to export into it)", file=sys.stderr)
        return 2
    pairs: list[tuple[Path, Path]] = []

    def add_tree(src: Path, dst: Path) -> None:
        for f in sorted(src.rglob("*")):
            if f.is_file() and not f.name.startswith("."):
                pairs.append((f, dst / f.relative_to(src)))

    add_tree(docs, out / "docs")
    add_tree(static / "fonts", out / "fonts")
    if (repo / "site").is_dir():
        add_tree(repo / "site", out)
    for src, dst in [(static / "css" / "base.css", out / "css" / "base.css"),
                     (static / "vendor" / "marked.min.js", out / "vendor" / "marked.min.js"),
                     (repo / "SPEC.md", out / "spec.md"), (repo / "README.md", out / "readme.md")]:
        if src.is_file():
            pairs.append((src, dst))
    for src, dst in pairs:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    print(f"exported {len(pairs)} files to {out}")
    return 0


def cmd_profiles(args) -> int:
    """Tidy entities and backfill profiles in existing indexes (series reading order), in place."""
    import shutil
    import time

    from . import llm, profiles
    paths = [Path(x) for x in args.index]
    docs = [json.loads(p.read_text()) for p in paths]
    before = {i: {str(e) for e in validate.check_index(d) if e.level == "error"} for i, d in enumerate(docs)}
    changed: set[int] = set()
    if args.tidy:
        t = profiles.tidy(docs)
        changed |= t["changed"]
        print(f"tidy: removed {len(t['removed'])} description and kin-word entries, folded {len(t['merged'])} into their entity"
              f" and {len(t['kin_folded'])} kin descriptions into the named relative")
        for name in t["removed"]:
            print(f"  - {name}")
        for drop, keep in t["merged"]:
            print(f"  {drop} → {keep}")
        for drop, keep in t["kin_folded"]:
            print(f"  {drop} → {keep} (kin description)")
    if args.redo:
        print(f"redo: removed {profiles.clear(docs)} existing profiles")
        changed |= set(range(len(docs)))
    if not args.no_profiles:
        model = _make_model(args, args.model)
        stats = profiles.backfill(docs, model, log=lambda m: print(m, file=sys.stderr))
        print(f"profiles: {stats.get('profiles', 0)} written, {stats.get('dropped', 0)} dropped")
        changed |= set(range(len(docs)))
    for i in sorted(changed):
        errs = [e for e in validate.check_index(docs[i]) if e.level == "error" and str(e) not in before[i]]
        if errs:
            print(f"error: {paths[i].name} would become invalid: {errs[0]}", file=sys.stderr)
            return 1
    if args.dry_run:
        print("dry run: nothing written")
        return 0
    backup = Path(args.backup) / time.strftime("%Y%m%d-%H%M%S")
    backup.mkdir(parents=True, exist_ok=True)
    for i in sorted(changed):
        shutil.copy2(paths[i], backup / paths[i].name)
        tmp = paths[i].with_suffix(".tmp")
        tmp.write_text(json.dumps(docs[i], indent=2, ensure_ascii=False) + "\n")
        tmp.replace(paths[i])
    print(f"wrote {len(changed)} file(s); originals in {backup}")
    return 0


def cmd_repair_names(args) -> int:
    """Move names revealed before the book first uses them to their first use (no model). Dry run unless --write."""
    import shutil
    import time

    from . import repair
    paths = [Path(x) for x in args.index]
    if len(args.epub) != len(paths):
        print("give one --epub per index, in the same order", file=sys.stderr)
        return 2
    docs = [_load(str(p)) for p in paths]
    priors = [_load(x) for x in args.prior or []]
    series = _load(args.series) if args.series else None
    results: list[tuple[Path, repair.Result]] = []
    failed = False
    for i, (path, doc) in enumerate(zip(paths, docs)):
        earlier = [*priors, *docs[:i]]
        if series is not None:
            prior = validate.series_prior(series, [*earlier, doc], len(earlier))
        elif "series" in doc:
            prior = earlier if earlier else None
        else:
            prior = []
        book = epub.read(args.epub[i])
        res = repair.repair(doc, book, prior)
        print(f"{path}:")
        for c in res.changes:
            print(f"  {c.line()}")
        for eid, name in res.unused:
            print(f"  left: {eid} {name!r} is never used in the story text")
        for eid, name, seq in res.relative_only:
            print(f"  left: {eid} {name!r} is used only for a relative (first at seq {seq})")
        if res.coverage:
            print(f"  coverage.through -> {res.coverage}")
        if not res.ok:
            failed = True
            for p in res.problems:
                print(f"  not repaired: {p}")
        print(f"{path}: {res.summary()}{'' if res.ok else ' (not kept)'}")
        if res.ok and res.changed:
            results.append((path, res))
    if not args.write:
        print("dry run: nothing written")
        return 1 if failed else 0
    if results:
        backup = Path(args.backup) / time.strftime("%Y%m%d-%H%M%S")
        backup.mkdir(parents=True, exist_ok=True)
        for path, res in results:
            shutil.copy2(path, backup / path.name)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(_dump(res.doc))
            tmp.replace(path)
        print(f"wrote {len(results)} file(s); originals in {backup}")
    else:
        print("nothing to write")
    return 1 if failed else 0


def cmd_audit_joins(args) -> int:
    """List entries that show two names as one before the book links them (`joins`; no model, writes nothing)."""
    from . import joins
    docs = [_load(p) for p in args.index]
    manifests = {m.get("id"): m for m in (_load(x) for x in args.series or [])}
    books: dict[str, epub.Book] = {}           # textHash → book
    for path in args.epub:
        book = epub.read(path)
        books[text.text_hash(b.words for b in book.blocks)] = book

    def book_of(doc: dict):
        return next((books[e["textHash"]] for e in doc.get("editions", [])
                     if e.get("builtFrom") and e.get("textHash") in books), None)
    texts: dict[int, joins.Text] = {}

    def text_of(book) -> joins.Text:
        if id(book) not in texts:
            texts[id(book)] = joins.Text(book.blocks)
        return texts[id(book)]
    # Reading order per series: the manifest's first order, else the order the books were given in.
    order: dict[str, list[str]] = {}
    for d in docs:
        sid, bk = (d.get("series") or {}).get("id"), (d.get("series") or {}).get("book")
        if sid and bk and bk not in order.setdefault(sid, []):
            order[sid].append(bk)
    for sid, m in manifests.items():
        orders = list((m.get("orders") or {}).values())
        order[sid] = orders[0] if orders else [b["key"] for b in m.get("books", [])]
    found = 0
    for path, doc in zip(args.index, docs):
        book = book_of(doc)
        if book is None:
            print(f"{path}: skipped, its book was not given")
            continue
        sid, bk = (doc.get("series") or {}).get("id"), (doc.get("series") or {}).get("book")
        earlier = order.get(sid, [])[:order.get(sid, []).index(bk)] if sid and bk in order.get(sid, []) else []
        before = []
        for key in earlier:
            b = next((x for d in docs if (d.get("series") or {}) == {"id": sid, "book": key} for x in [book_of(d)] if x), None)
            if b is None:
                print(f"{path}: the book {key!r} comes earlier but was not given; links made there are not seen")
            else:
                before.append(text_of(b))
        got = joins.early_joins(doc, book.blocks, book=text_of(book), before=before)
        found += len(got)
        title = (doc.get("work") or {}).get("title", "")
        for j in got:
            c = f"{j.linked_pct:.1f}%" if j.linked_pct is not None else "never"
            print(f"{path}\t{title}\t{j.shown_as} ({j.entity})\t{' / '.join(j.names_a)} + {' / '.join(j.names_b)}"
                  f"\tP {j.shown_pct:.1f}%\tC {c}" + (f"\tunused: {', '.join(j.unused)}" if j.unused else ""))
    print(f"{found} early join(s)", file=sys.stderr)
    return 0


def cmd_repair_identity(args) -> int:
    """Split another person's names off an entry, move a relative's titled name out, remove the book's credits from
    the cast (no model). Dry run unless --write."""
    import shutil
    import time

    from . import identity_repair
    paths = [Path(x) for x in args.index]
    if len(args.epub) != len(paths):
        print("give one --epub per index, in the same order", file=sys.stderr)
        return 2
    docs = [_load(str(p)) for p in paths]
    priors = [_load(x) for x in args.prior or []]
    series = _load(args.series) if args.series else None
    results: list[tuple[Path, identity_repair.Result]] = []
    failed = False
    for i, (path, doc) in enumerate(zip(paths, docs)):
        earlier = [*priors, *docs[:i]]
        if series is not None:
            prior = validate.series_prior(series, [*earlier, doc], len(earlier))
        elif "series" in doc:
            prior = earlier if earlier else None
        else:
            prior = []
        book = epub.read(args.epub[i])
        res = identity_repair.repair_identity(doc, book, prior)
        print(f"{path}:")
        for step in res.steps:
            print(step.text())
        if not res.ok:
            failed = True
            for p in res.problems:
                print(f"  not repaired: {p}")
        print(f"{path}: {res.summary()}{'' if res.ok else ' (not kept)'}")
        if res.ok and res.changed:
            results.append((path, res))
    if not args.write:
        print("dry run: nothing written")
        return 1 if failed else 0
    if results:
        import hashlib
        backup = Path(args.backup) / time.strftime("%Y%m%d-%H%M%S")
        # one backup per file, named after its full path, so two indexes with one file name never share a slot
        slots = {path: backup / f"{hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:8]}-{path.name}"
                 for path, _ in results}
        taken = [str(x) for x in slots.values() if x.exists()]
        if taken:
            print(f"refusing to overwrite a backup: {', '.join(taken)}", file=sys.stderr)
            return 2
        backup.mkdir(parents=True, exist_ok=True)
        for path, res in results:
            shutil.copy2(path, slots[path])
            tmp = path.with_suffix(".tmp")
            tmp.write_text(_dump(res.doc))
            tmp.replace(path)
        print(f"wrote {len(results)} file(s); originals in {backup} (named <hash of the path>-<file>)")
    else:
        print("nothing to write")
    return 1 if failed else 0


def cmd_ties(args) -> int:
    """Tag the kinship ties of existing indexes `family` and write their labels in the canonical form."""
    import shutil
    from datetime import datetime, timezone

    from . import kinship
    changed = 0
    for name in args.index:
        path = Path(name)
        doc = json.loads(path.read_text())
        before = {str(e) for e in validate.check_index(doc) if e.level == "error"}
        n = kinship.tag(doc)
        print(f"{path.name}: {n['tagged']} kinship ties tagged, {n['normalised']} labels normalised, "
              f"{n['left']} not kinship, left alone")
        if not (n["tagged"] or n["normalised"]):
            continue
        doc.setdefault("provenance", {})["updated"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        errs = [e for e in validate.check_index(doc) if e.level == "error" and str(e) not in before]
        if errs:
            print(f"error: {path.name} would become invalid: {errs[0]}", file=sys.stderr)
            return 1
        if args.write:
            shutil.copy2(path, path.with_name(path.name + ".bak"))
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
            tmp.replace(path)
            changed += 1
    print(f"wrote {changed} file(s); originals beside them as .bak" if args.write else "dry run: nothing written (use --write)")
    return 0


def cmd_portraits(args) -> int:
    """Rewrite profiles from every passage that mentions each entity (series reading order), in place."""
    import shutil
    import time

    from . import epub, llm, portraits
    paths = [Path(x) for x in args.index]
    docs = [json.loads(p.read_text()) for p in paths]
    books = []
    for i, d in enumerate(docs):
        if args.epub and i < len(args.epub):
            src = Path(args.epub[i])
        else:
            built = next((e for e in d.get("editions", []) if e.get("builtFrom")), {})
            src = Path(args.data) / "books" / f"{built.get('fileHash', '')[:16]}.epub"
        if not src.exists():
            print(f"error: no EPUB for {paths[i].name} (pass --epub)", file=sys.stderr)
            return 1
        books.append(epub.read(src))
    before = {i: {str(e) for e in validate.check_index(d) if e.level == "error"} for i, d in enumerate(docs)}
    if args.redo:
        print(f"redo: removed {sum(portraits.clear(d) for d in docs)} existing portraits")
    model = _make_model(args, args.model or (llm.PROVIDERS[args.provider]["cheap"] if args.provider in llm.PROVIDERS else None))
    prior = [json.loads(Path(x).read_text()) for x in args.prior or []]
    stats = portraits.portraits(list(zip(docs, books)), model, log=lambda m: print(m, file=sys.stderr), prior=prior)
    print(f"portraits: {stats.get('portraits', 0)} written, {stats.get('dropped', 0)} dropped, "
          f"{stats.get('superseded', 0)} extraction profiles superseded; cost ${model.usage.cost_usd:.2f}")
    for i, d in enumerate(docs):
        errs = [e for e in validate.check_index(d) if e.level == "error" and str(e) not in before[i]]
        if errs:
            print(f"error: {paths[i].name} would become invalid: {errs[0]}", file=sys.stderr)
            return 1
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        for p, d in zip(paths, docs):
            (out / p.name).write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n")
        print(f"wrote {len(docs)} file(s) to {out}")
        return 0
    backup = Path(args.backup) / time.strftime("%Y%m%d-%H%M%S")
    backup.mkdir(parents=True, exist_ok=True)
    for p, d in zip(paths, docs):
        shutil.copy2(p, backup / p.name)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n")
        tmp.replace(p)
    print(f"wrote {len(docs)} file(s); originals in {backup}")
    return 0


def _backfill_command(args, groups: bool) -> int:
    """Shared by `backfill-settings` and `backfill-groups`: check, price (--dry-run) or run, write with a .bak."""
    from . import backfill, epub, llm
    paths = [Path(x) for x in args.index]
    epubs = [Path(x) for x in args.epub or []]
    if len(epubs) != len(paths):
        print("error: pass one --epub per index, in the same order", file=sys.stderr)
        return 2
    model_id = args.model or (llm.PROVIDERS[args.provider]["cheap"] if args.provider in llm.PROVIDERS else None)
    price = llm.model_price(args.provider, model_id) if model_id else None
    data = Path(args.data)
    prior = [json.loads(Path(x).read_text()) for x in args.prior or []]
    model = None
    for p, e in zip(paths, epubs):
        try:
            backfill.check_writable(p, data)
            backfill.check_edition(json.loads(p.read_text()), epub.read(e), p.name)
        except backfill.Refused as ex:
            print(f"error: {ex}", file=sys.stderr)
            return 1
    if not args.dry_run:
        if args.cap is not None and price is None:
            print(f"error: no known price for {model_id}, so --cap cannot be kept", file=sys.stderr)
            return 2
        model = _make_model(args, model_id)
    total = 0.0
    for p, e in zip(paths, epubs):
        doc = json.loads(p.read_text())
        book = epub.read(e)
        if args.dry_run:
            est = (backfill.estimate_groups(doc, book, price, prior) if groups
                   else backfill.estimate(doc, book, price, prior, check=not args.no_check))
            cost = f"about ${est['cost']:.3f}" if est["cost"] is not None else "price unknown"
            what = f"{est['entities']} people, {est['asked']} to ask" if groups else f"{est['events']} events, {est['asked']} to ask"
            print(f"{p.name}: {what}, about {est['calls']} calls and {est['tokens_in']:,} tokens in, {cost}. Nothing was called or written.")
            continue
        before = {str(x) for x in validate.check_index(doc, prior or None) if x.level == "error"}
        left = None if args.cap is None else args.cap - total
        try:
            log = lambda m: print(m, file=sys.stderr)  # noqa: E731
            res = (backfill.backfill_groups(doc, book, model, price=price, cap=left, prior=prior, log=log) if groups
                   else backfill.backfill(doc, book, model, price=price, cap=left, check=not args.no_check, prior=prior, log=log))
            wrote = backfill.write(p, doc, res, before, "backfill-groups" if groups else "backfill", prior or None)
        except ValueError as ex:
            print(f"error: {ex}", file=sys.stderr)
            return 1
        total += res["cost"]
        cost = f"${res['cost']:.4f}" if price else "price unknown"
        drops = "".join(f"; {v} {k}" for k, v in sorted(res["dropped"].items()))
        if groups:
            line = f"{p.name}: {res['entities']} people, {res['asked']} asked, {res['added']} ties added, cost {cost}"
        else:
            line = (f"{p.name}: {res['events']} events, {res['asked']} asked, {res['added']} settings added, places linked "
                    f"{res['linked_before']} -> {res['linked_after']}, cost {cost}")
        print(line + drops + (" (stopped at the cap)" if res["stopped"] else "")
              + (f"; original in {p.name}.bak" if wrote else "; nothing changed, so the file was not written"))
    return 0


def cmd_backfill_settings(args) -> int:
    """Give old indexes' events a setting (where they happen) with a cheap model, then link them to places."""
    return _backfill_command(args, groups=False)


def cmd_backfill_groups(args) -> int:
    """Tie each person and creature of old indexes to the group entities the text says they belong to."""
    return _backfill_command(args, groups=True)


def cmd_arcs(args) -> int:
    """Write a short arc per entity per book from the index's own events (series reading order), in place."""
    import shutil
    import time

    from . import arcs, epub, llm
    paths = [Path(x) for x in args.index]
    docs = [json.loads(p.read_text()) for p in paths]
    books = [epub.read(Path(args.epub[i])) if args.epub and i < len(args.epub) else None for i in range(len(docs))]
    before = {i: {str(e) for e in validate.check_index(d) if e.level == "error"} for i, d in enumerate(docs)}
    if args.redo:
        print(f"redo: removed {sum(arcs.clear(d) for d in docs)} existing arcs")
    model = _make_model(args, args.model or (llm.PROVIDERS[args.provider]["cheap"] if args.provider in llm.PROVIDERS else None))
    prior = [json.loads(Path(x).read_text()) for x in args.prior or []]
    stats = arcs.arcs(list(zip(docs, books)), model, log=lambda m: print(m, file=sys.stderr), prior=prior)
    if any(b is None for b in books):
        print("note: no EPUB given for every book, so the 8-word copy check was skipped (pass --epub)", file=sys.stderr)
    drops = ", ".join(f"{v} {k}" for k, v in sorted(stats.items()) if k.startswith(("dropped:", "rewritten:")))
    cost = f"${model.usage.cost_usd:.2f}" if model.usage.cost_usd else "price unknown"
    print(f"arcs: {stats.get('arcs', 0)} written ({stats.get('superseded', 0)} superseded by a later one at the same point), "
          f"{stats.get('dropped', 0)} dropped"
          + (f" ({drops})" if drops else "") + f"; {model.usage.calls} calls, cost {cost}")
    for i, d in enumerate(docs):
        # One bad arc must not sink the book: drop the arcs the new errors name, and keep the rest.
        for _ in range(5):
            errs = [e for e in validate.check_index(d) if e.level == "error" and str(e) not in before[i]]
            if not errs:
                break
            gone = arcs.drop_named(d, [str(e) for e in errs])
            if not gone:
                print(f"error: {paths[i].name} would become invalid: {errs[0]}", file=sys.stderr)
                return 1
            print(f"note: {paths[i].name}: dropped {gone} arc(s) the validator refused", file=sys.stderr)
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        for p, d in zip(paths, docs):
            (out / p.name).write_text(_dump(d))
        print(f"wrote {len(docs)} file(s) to {out}")
        return 0
    backup = Path(args.backup) / time.strftime("%Y%m%d-%H%M%S")
    backup.mkdir(parents=True, exist_ok=True)
    for p, d in zip(paths, docs):
        shutil.copy2(p, backup / p.name)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(_dump(d))
        tmp.replace(p)
    print(f"wrote {len(docs)} file(s); originals in {backup}")
    return 0


def cmd_conformance(args) -> int:
    failed = 0
    for path in conformance.cases(args.dir):
        if args.update:
            conformance.regenerate(path)
            print(f"updated {path.name}")
            continue
        ok, _, _ = conformance.check(path)
        print(f"{'ok  ' if ok else 'FAIL'} {path.name}")
        failed += not ok
    for path in conformance.locator_cases(args.dir):
        name = f"locators/{path.name}"
        if args.update:
            print(f"{'updated' if conformance.regenerate_locator(path) else 'skipped (edition missing)'} {name}")
            continue
        ok, _, _ = conformance.check_locator(path)
        print(f"{'skip' if ok is None else 'ok  ' if ok else 'FAIL'} {name}")
        failed += ok is False
    for path in conformance.server_cases(args.dir):
        name = f"server/{path.name}"
        if args.update:
            print(f"{'updated' if conformance.regenerate_server(path) else 'skipped (no lorekeeper.shown)'} {name}")
            continue
        ok, _, _ = conformance.check_server(path)
        print(f"{'skip' if ok is None else 'ok  ' if ok else 'FAIL'} {name}")
        failed += ok is False
    return 1 if failed else 0


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


_IMAGE_SUFFIX = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}


def _picture_path(out: Path, mime: str) -> Path:
    """The path to write: a wrong image suffix is replaced by the one for the bytes, another suffix gets it appended."""
    want = _IMAGE_SUFFIX.get(mime)
    if want is None:
        import mimetypes
        want = mimetypes.guess_extension(mime) or ".img"
    have = out.suffix.lower()
    if have == want or (have == ".jpeg" and want == ".jpg"):
        return out
    if have in (".png", ".jpg", ".jpeg", ".webp", ""):
        return out.with_suffix(want)
    return out.with_name(out.name + want)


def _llm_images():
    from . import llm
    return llm.IMAGE_PROVIDERS


def _text_choice(value: str | None, flag: str) -> tuple[str, str | None] | None:
    """A text model given as PROVIDER:MODEL (or PROVIDER alone, for its default tier), checked against the registry."""
    from . import llm
    if not value:
        return None
    provider, _, model = value.partition(":")
    if provider not in llm.PROVIDERS:
        raise SystemExit(f"error: {flag}: no provider {provider!r} (one of: {', '.join(llm.PROVIDERS)}); write PROVIDER:MODEL")
    return provider, model.strip() or None


def _portrait_image_choice(args) -> tuple[str | None, str | None]:
    """--portrait-model as (provider, model): PROVIDER:MODEL, or a model of --provider; (None, None) when not given."""
    v = getattr(args, "portrait_model", None)
    if not v:
        return None, None
    provider, sep, model = v.partition(":")
    if sep:
        return provider, model.strip() or None
    return args.provider, v


def cmd_illustrate(args) -> int:
    """Draw an art set for one or more indexes (series reading order): chapter pictures and portraits, resumable. The index is never written."""
    import copy

    from . import art, epub, images, llm
    paths = [Path(x) for x in args.index]
    if len(args.epub or []) != len(paths):
        raise SystemExit("error: pass one --epub per INDEX, in the same order")
    docs = [json.loads(p.read_text()) for p in paths]
    prior = [(Path(x), json.loads(Path(x).read_text())) for x in args.prior or []]
    series = json.loads(Path(args.series).read_text()) if args.series else None
    spec = llm.image_spec(args.provider)
    row = llm.image_model(args.provider, args.model or spec["default"])
    levels = (row or {}).get("levels", images.QUALITIES)
    if args.quality not in levels:
        raise SystemExit(f"error: {args.model or spec['default']} offers only these quality levels: {', '.join(levels)}")
    pp, pm = _portrait_image_choice(args)
    if pp is not None:
        if pp == "claude":
            raise SystemExit("error: --portrait-model: Claude cannot draw")
        if pp not in llm.IMAGE_PROVIDERS:
            raise SystemExit(f"error: --portrait-model: no image provider {pp} (one of: {', '.join(llm.IMAGE_PROVIDERS)})")
        pm = pm or llm.image_spec(pp)["default"]
        plevels = (llm.image_model(pp, pm) or {}).get("levels", images.QUALITIES)
        if args.quality not in plevels:
            raise SystemExit(f"error: {pm} offers only these quality levels: {', '.join(plevels)}")
    writers = {flag: _text_choice(getattr(args, dest), flag) for flag, dest in
               (("--writer", "writer"), ("--portrait-writer", "portrait_writer"), ("--picker", "picker"))}
    epubs = []
    for p, d, e in zip(paths, docs, args.epub):
        bk = epub.read(e)
        th = text.text_hash(b.words for b in bk.blocks)
        if not any(ed.get("builtFrom") and ed.get("textHash") == th for ed in d.get("editions", [])):
            raise SystemExit(f"error: {e} is not the edition {p.name} was built from (its text hash is {th[:12]}...): "
                             "pictures would be written from another text")
        epubs.append(bk)
    key = Path(args.api_key_file).read_text().strip() if args.api_key_file else llm.env_key(args.provider)
    if not key:
        raise SystemExit(f"error: no API key for {spec['label']}: set {spec['key_env']} or pass --api-key-file")
    try:
        image = llm.make_image(args.provider, args.model, api_key=key)
    except ValueError as e:
        raise SystemExit(f"error: {e}") from e
    portrait_image = None
    if pp is not None and (pp, pm) != (args.provider, getattr(image, "name", None)):
        pkey = key if pp == args.provider else llm.env_key(pp)
        if not pkey:
            pspec = llm.image_spec(pp)
            raise SystemExit(f"error: no API key for {pspec['label']}: set {pspec['key_env']}")
        try:
            portrait_image = llm.make_image(pp, pm, api_key=pkey)
        except ValueError as e:
            raise SystemExit(f"error: {e}") from e
    tp = args.text_provider or ("claude" if llm.env_key("claude") else args.provider)
    made: dict[tuple, object] = {}

    def text_model(provider: str, name: str | None):
        """One backend per (provider, model), so a model chosen for two responsibilities is one model (and one cost)."""
        if (provider, name) not in made:
            targs = copy.copy(args)
            if provider != args.provider:
                targs.api_key_file = None
            made[(provider, name)] = _make_model(targs, name, provider)
        return made[(provider, name)]

    def tier(provider: str, which: str) -> str | None:
        return llm.PROVIDERS[provider].get(which) if provider in llm.PROVIDERS else None
    sp, sm = writers["--writer"] or (tp, args.text_model or tier(tp, "cheap"))
    model = text_model(sp, sm or tier(sp, "cheap"))
    # portraits are few and every scene takes them as references: by default the strong tier of the text provider writes them
    wp, wm = writers["--portrait-writer"] or (tp, tier(tp, "strong") or args.text_model or tier(tp, "cheap"))
    portrait_text = text_model(wp, wm or tier(wp, "strong") or tier(wp, "cheap"))
    kp, km = writers["--picker"] or (tp, args.text_model or tier(tp, "cheap"))
    picker = text_model(kp, km or tier(kp, "cheap"))
    def likeness(folder: Path) -> dict:
        """The other style folders beside a set (same edition): a figure with no picture in this style takes its likeness
        from one of them."""
        parent = folder.parent
        return {x.name: art.FileSink(x) for x in sorted(parent.iterdir()) if x.is_dir() and x != folder
                and (x / "art.json").is_file()} if parent.is_dir() else {}

    books = []
    for p, d in prior:
        f = art.default_dir(p, d, args.style)
        books.append(art.Book(d, None, art.FileSink(f), None, draw=False, likeness=likeness(f)))
    for i, (p, d) in enumerate(zip(paths, docs)):
        last = i == len(paths) - 1
        out = Path(args.out) if args.out and last else art.default_dir(p, d, args.style)
        # an earlier book of the run gets its portraits (so later books inherit them) and chapter pictures only when asked
        books.append(art.Book(d, epubs[i], art.FileSink(out), (args.level or "main") if last else args.level,
                              likeness=likeness(art.default_dir(p, d, args.style))))
    chapters = set(_parse_ranges(args.chapters)) if args.chapters else None
    try:
        il = art.Illustrator(books, model, image, args.style, portraits=None if args.portraits == "none" else args.portraits, quality=args.quality, cap=args.cap,
                             max_pictures=args.limit, chapters=chapters, series=series, log=lambda m: print(m, file=sys.stderr),
                             cheap_text=picker, portrait_text=portrait_text, portrait_image=portrait_image,
                             faces=None if args.faces == "none" else args.faces)
    except ValueError as e:
        raise SystemExit(f"error: {e}") from e
    rep = il.run()
    for line in rep.lines():
        print(line)
    print(f"art set: {books[-1].sink.dir}")
    return 0


def cmd_faces(args) -> int:
    """A dry run of the series faces, with no model call and no EPUB: for the indexes of one series (reading order), how many
    characters are in the cast, how many already have a face, and how many existing portraits could stand as the face as they
    are (drawn in the character's first book, from and every source at or before its first appearance, not partial).
    Nothing is written, converted or changed."""
    from . import art

    class Dry:       # a sink that holds nothing: the run's own sets are read below, never written
        def manifest(self): return None
        def save(self, manifest): pass
        def put(self, file, data): pass
        def read(self, file): return None
    paths = [Path(x) for x in args.index]
    docs = [json.loads(p.read_text()) for p in paths]
    try:
        il = art.Illustrator([art.Book(d, None, Dry(), None) for d in docs], None, None, args.style, faces="cast", portraits=None,
                             log=lambda m: None)
    except ValueError as e:
        raise SystemExit(f"error: {e}") from e

    def sets(p: Path, d: dict) -> list[dict]:
        """Every art set of the book's edition (any style), as manifests."""
        ed = next((e for e in d.get("editions", []) if e.get("builtFrom")), (d.get("editions") or [{}])[0])
        folder = (Path(args.art) / str(ed.get("textHash", "unknown")).replace(":", "-")) if args.art else art.default_dir(p, d, args.style).parent
        out = []
        for m in sorted(folder.glob("*/art.json")) if folder.is_dir() else []:
            try:
                out.append(json.loads(m.read_text()))
            except (OSError, ValueError):
                continue
        return out
    held_sets = [sets(p, d) for p, d in zip(paths, docs)]
    cast = il._face_cast()
    held, usable = set(), set()
    for eid in cast:
        f = il._first_book(eid)
        at = il.books[f].ord_of[il._appears(f, eid)]
        for j, ms in enumerate(held_sets):
            for m in ms:
                for r in m.get("pictures", []):
                    if r.get("target") != eid:
                        continue
                    if r.get("kind") == "face":
                        held.add(eid)
                    elif r.get("kind") == "portrait" and j == f and not r.get("partial"):
                        o = il.books[f].ord_of
                        if r.get("from") in o and o[r["from"]] <= at and all(a in o and o[a] <= at for a in r.get("sources", [])):
                            usable.add(eid)
    series = (docs[0].get("series") or {}).get("id") or docs[0].get("work", {}).get("title", "")
    print(f"series: {series}, {len(docs)} book{'s' if len(docs) != 1 else ''}")
    print(f"cast: {len(cast)} (people and creatures named by at least {art.MAIN_CAST_MIN} non-minor events of a book)")
    print(f"faces held: {len(held)}; faces to draw: {len(set(cast) - held)} (a second face needs the face-facts call and is not counted here)")
    print(f"existing portraits usable as the face as they are: {len(usable)} characters (reported only; never converted)")
    return 0


def cmd_draw(args) -> int:
    """Draw one picture from a prompt (and optional reference pictures) and write it to a file."""
    import mimetypes
    import time
    from . import images, llm
    spec = llm.image_spec(args.provider)
    try:
        key = Path(args.api_key_file).read_text().strip() if args.api_key_file else None
        refs = [(Path(f).read_bytes(), mimetypes.guess_type(f)[0] or "image/png") for f in args.ref or []]
    except OSError as e:
        raise SystemExit(f"error: {e}") from e
    key = key or llm.env_key(args.provider)
    if key is None:
        raise SystemExit(f"error: no API key for {spec['label']}: set {spec['key_env']} or pass --api-key-file")
    try:
        model = llm.make_image(args.provider, args.model, api_key=key)
        t = time.time()
        pic = model.draw(args.prompt, shape=args.shape, quality=args.quality, references=refs)
    except images.ImageRefused as e:
        print(f"refused: {e.reason}", file=sys.stderr)
        return 2
    except (ValueError, llm.ProviderError) as e:
        raise SystemExit(f"error: {e}") from e
    out = _picture_path(Path(args.output), pic.mime)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(pic.data)
    except OSError as e:
        raise SystemExit(f"error: {e}") from e
    size = f"{pic.width}x{pic.height}" if pic.width else "size not reported"
    price = llm.image_price(args.provider, pic.model, args.quality, args.shape)
    cost = f"${pic.cost:.4f}" if pic.cost else "price unknown"
    print(f"{out}: {pic.model}, {size}, {pic.mime}, {len(pic.data):,} bytes, {cost}"
          + ("" if price is not None or not pic.cost else " (from the response's token usage)")
          + f", {time.time() - t:.1f}s")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="lorekeeper")
    sub = p.add_subparsers(required=True)

    s = sub.add_parser("blocks", help="list an EPUB's text blocks (seq, spine, words, fp, text)")
    s.add_argument("epub")
    s.add_argument("--start", type=int, default=0)
    s.add_argument("--end", type=int, default=None)
    s.add_argument("--width", type=int, default=100)
    s.set_defaults(fn=cmd_blocks)

    s = sub.add_parser("fill-anchors", help="compute anchor fingerprints from seq hints")
    s.add_argument("index")
    s.add_argument("--epub", required=True)
    s.add_argument("--write", action="store_true", help="rewrite the index file in place")
    s.set_defaults(fn=cmd_fill_anchors)

    s = sub.add_parser("validate", help="validate index files")
    s.add_argument("index", nargs="+")
    s.add_argument("--series")
    s.add_argument("--epub", action="append",
                   help="also check anchors, quotes, names and early text against this book (with --series: the last "
                   "index's book, the indexes before it exempting the names they already list); or give one --epub "
                   "per index, in the same order, to check each against its own book")
    s.set_defaults(fn=cmd_validate)

    s = sub.add_parser("share", help="turn an index into one share bundle for a registry (scrubbed, with book checks)")
    s.add_argument("index")
    s.add_argument("--epub", help="the book: adds the book-checks and spoiler-gate attestations")
    s.add_argument("--series", help="the series manifest (required when the index has `series`)")
    s.add_argument("--derived-from", metavar="DIGEST", help="digest of the shared index this one improves")
    s.add_argument("-o", "--output", required=True)
    s.add_argument("--now", help="ISO time for the attestations (tests)")
    s.add_argument("--json", action="store_true", help="print a JSON report")
    s.set_defaults(fn=cmd_share)

    s = sub.add_parser("registry", help="run a file-only registry: check, add, remove, build")
    rsub = s.add_subparsers(dest="registry_cmd", required=True)
    for name, helptext in (("check", "verify a bundle as `add` would, writing nothing"),
                           ("add", "check a bundle and file it in the source tree")):
        r = rsub.add_parser(name, help=helptext)
        r.add_argument("bundle")
        r.add_argument("--publisher", required=True)
        r.add_argument("--source", required=True, metavar="DIR")
        r.add_argument("--now", help="ISO time (tests)")
        r.add_argument("--json", action="store_true")
        r.set_defaults(fn=cmd_registry)
    r = rsub.add_parser("remove", help="delete a listing and record it in removed.json")
    r.add_argument("id")
    r.add_argument("--source", required=True, metavar="DIR")
    r.add_argument("--reason", required=True)
    r.add_argument("--with-dependents", action="store_true", help="also remove later books of the series that require it")
    r.add_argument("--now", help="ISO time (tests)")
    r.add_argument("--json", action="store_true")
    r.set_defaults(fn=cmd_registry)
    r = rsub.add_parser("build", help="write the static registry (lookup files, listings, indexes) to a directory")
    r.add_argument("src", metavar="SRC")
    r.add_argument("-o", "--output", required=True)
    r.add_argument("--base-path", default="", help="path the site is served under, e.g. /lorekeeper-registry")
    r.add_argument("--name", default="Lorekeeper registry")
    r.add_argument("--json", action="store_true")
    r.set_defaults(fn=cmd_registry)

    s = sub.add_parser("view", help="print the gated view at a position")
    s.add_argument("index", nargs="+")
    s.add_argument("--series")
    s.add_argument("--order")
    s.add_argument("--book")
    s.add_argument("--anchor")
    s.add_argument("--finished", help="comma-separated book keys (default: none; earlier books count only when named)")
    s.set_defaults(fn=cmd_view)

    s = sub.add_parser("locate", help="map a reader's locator (block, CFI, XPointer, spine+word/progress) to a block and the current anchor")
    s.add_argument("index")
    s.add_argument("--epub", required=True)
    s.add_argument("--seq", type=int, help="block seq in this EPUB")
    s.add_argument("--cfi", help='EPUB CFI, e.g. "epubcfi(/6/22!/4/108/1:0)"')
    s.add_argument("--xpointer", help="KOReader XPointer, e.g. /body/DocFragment[11]/body/div[3]/p[7]/text().0")
    s.add_argument("--spine", type=int, help="0-based linear spine document; with --word or --progress")
    s.add_argument("--word", type=int, help="0-based word index within --spine")
    s.add_argument("--progress", type=float, help="fraction 0..1 of the words of --spine")
    s.add_argument("--inclusive", action="store_true", help="count the current block (default: it does not count, §3.7)")
    s.set_defaults(fn=cmd_locate)

    s = sub.add_parser("toc", help="list an EPUB's table of contents: the first column is the TOC position that --chapters "
                       "takes, the label beside it the book's own chapter number")
    s.add_argument("epub")
    s.set_defaults(fn=cmd_toc)

    s = sub.add_parser("kind", help="print what kind of book an EPUB is (fiction, non-fiction, self-help) and why")
    s.add_argument("epub")
    _add_provider_args(s, "ollama")
    s.add_argument("--model", default=None, help="ask this model when the subjects and chapter titles are silent (default: no model)")
    s.add_argument("--ollama-url", default="http://localhost:11434")
    s.add_argument("--num-ctx", type=int, default=16384)
    s.set_defaults(fn=cmd_kind)

    s = sub.add_parser("generate", help="generate an index from an EPUB with a local Ollama model or a cloud model (your own key)")
    s.add_argument("epub")
    s.add_argument("-o", "--output", required=True)
    _add_provider_args(s, "ollama")
    s.add_argument("--model", default="gemma4:12b-it-qat", help="Ollama model, or a cloud model id (default: the provider's own default, e.g. claude-haiku-5-5, gpt-5-mini, gemini-2.5-flash)")
    s.add_argument("--chapters", help="table-of-contents entries to index, e.g. 5-6 or 5,7-9 (see `toc`)")
    s.add_argument("--chunk-words", type=int, default=None,
                   help="words per model call (default: 8000, about a chapter, for a cloud model; 2500 for Ollama)")
    mode = s.add_mutually_exclusive_group()
    mode.add_argument("--parts", choices=["words", "chapter"], default=None,
                   help="words: fixed-size parts (--chunk-words); chapter: one model call per chapter whatever its length "
                        "(cut at a scene break past 20,000 words, or the model's context for Ollama; --chunk-words is then ignored). "
                        "Default: chapter for a cloud model, words for Ollama; --chunk-words alone means words; --resume keeps the run's own mode")
    mode.add_argument("--whole-chapters", action="store_true", help="alias for --parts chapter")
    s.add_argument("--check-model", default=None, help="cloud model of the same provider for the fact-check (e.g. claude-sonnet-5-5); default: the same model")
    s.add_argument("--depth", choices=["light", "standard", "deep"], default="standard")
    s.add_argument("--kind", choices=["auto", "fiction", "non-fiction", "self-help"], default="auto",
                   help="what kind of book this is (default: auto, inferred from the EPUB and recorded as bookKind)")
    s.add_argument("--no-events", action="store_true", help="skip the timeline (faster)")
    s.add_argument("--no-verify", action="store_true", help="skip the support check (faster, less accurate)")
    s.add_argument("--resume", action="store_true", help="continue an interrupted run")
    s.add_argument("--previous", metavar="INDEX",
                   help="the earlier index of this same edition this run replaces: its ids are kept for the same people, events and notes")
    s.add_argument("--id", help="index id (default: from the title)")
    s.add_argument("--series-id")
    s.add_argument("--book-key")
    s.add_argument("--license", default="CC0-1.0")
    s.add_argument("--ollama-url", default="http://localhost:11434")
    s.add_argument("--num-ctx", type=int, default=16384)
    s.set_defaults(fn=cmd_generate)

    s = sub.add_parser("web", help="run the local Studio + Reader web UI")
    s.add_argument("--host", default=os.environ.get("LOREKEEPER_HOST") or "127.0.0.1",
                   help="address to bind (env LOREKEEPER_HOST); anything but a local address switches the Host check off")
    s.add_argument("--port", type=int, default=_env_int("LOREKEEPER_PORT", 8765), help="env LOREKEEPER_PORT")
    s.add_argument("--data", default=os.environ.get("LOREKEEPER_DATA") or "lorekeeper-data",
                   help="uploads, jobs and generated indexes (env LOREKEEPER_DATA)")
    s.add_argument("--library", action="append", default=["examples", "bench/runs"],
                   help="extra directories with index files (repeatable)")
    s.add_argument("--corpus", action="append", default=["corpus"],
                   help="directories with EPUBs used to map reading positions (repeatable)")
    s.add_argument("--ollama-url", default=os.environ.get("LOREKEEPER_OLLAMA_URL") or "http://localhost:11434",
                   help="env LOREKEEPER_OLLAMA_URL")
    s.add_argument("--api-token", help="require this bearer token on /v0 (overrides LOREKEEPER_API_TOKEN; visible in shell history)")
    s.add_argument("--api-token-file", help="read the bearer token from the first line of this file")
    s.add_argument("--no-auth", action="store_true",
                   help="turn the admin sign-in off (env LOREKEEPER_AUTH=off); only for trusted local use")
    s.set_defaults(fn=cmd_web)

    s = sub.add_parser("reset-password", help="set a new generated password for admin and sign everyone out")
    s.add_argument("--data", default=os.environ.get("LOREKEEPER_DATA") or "lorekeeper-data",
                   help="the web app's data directory (env LOREKEEPER_DATA)")
    s.set_defaults(fn=cmd_reset_password)

    s = sub.add_parser("docs", help="the documentation site")
    dsub = s.add_subparsers(required=True)
    d = dsub.add_parser("export", help="write the static docs site (with spec and styles) to a directory")
    d.add_argument("dir")
    d.add_argument("--force", action="store_true", help="export into a non-empty directory")
    d.set_defaults(fn=cmd_docs_export)

    s = sub.add_parser("profiles", help="tidy entities and backfill profiles in existing indexes")
    s.add_argument("index", nargs="+", help="index files, in series reading order")
    s.add_argument("--tidy", action="store_true", help="also remove description entries and bare kin or role words (Mama, Father), fold wrapped names and kin descriptions")
    s.add_argument("--no-profiles", action="store_true", help="only tidy")
    s.add_argument("--redo", action="store_true", help="rewrite existing profiles (with the current prompt)")
    _add_provider_args(s, "claude")
    s.add_argument("--model", default=None, help="model name (default: the provider's default)")
    s.add_argument("--backup", default="lorekeeper-data/backups", help="where originals are copied first")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_profiles)

    s = sub.add_parser("repair-names", help="move names an index reveals before the book first uses them to that first "
                       "use (no model; a dry run unless --write)")
    s.add_argument("index", nargs="+", help="index files (a series: in reading order)")
    s.add_argument("--epub", nargs="+", required=True, help="the book of each index, in the same order")
    s.add_argument("--series", help="the series manifest, for a series book")
    s.add_argument("--prior", nargs="+", action="extend", help="indexes of earlier series books, in reading order (only read; repeatable)")
    s.add_argument("--write", action="store_true", help="write the repaired indexes (originals copied to --backup first)")
    s.add_argument("--backup", default="lorekeeper-data/backups", help="where originals are copied first")
    s.set_defaults(fn=cmd_repair_names)

    s = sub.add_parser("audit-joins", help="list entries that show two names as one before the book links them "
                       "(no model; writes nothing)")
    s.add_argument("index", nargs="+", help="index files (a series: any order; --series gives the reading order)")
    s.add_argument("--epub", nargs="+", action="extend", required=True,
                   help="the books, any order: each index is matched to the edition it was built from")
    s.add_argument("--series", nargs="+", action="extend", help="series manifests, for the reading order")
    s.set_defaults(fn=cmd_audit_joins)

    s = sub.add_parser("repair-identity", help="split another person's names off an entry, move a relative's titled "
                       "name out, remove the book's credits from the cast (no model; a dry run unless --write)")
    s.add_argument("index", nargs="+", help="index files (a series: in reading order)")
    s.add_argument("--epub", nargs="+", required=True, help="the book of each index, in the same order")
    s.add_argument("--series", help="the series manifest, for a series book")
    s.add_argument("--prior", nargs="+", action="extend", help="indexes of earlier series books, in reading order (only read; repeatable)")
    s.add_argument("--write", action="store_true", help="write the repaired indexes (originals copied to --backup first)")
    s.add_argument("--backup", default="lorekeeper-data/backups", help="where originals are copied first")
    s.set_defaults(fn=cmd_repair_identity)

    s = sub.add_parser("ties", help="tag kinship ties family and normalise their labels in existing indexes")
    s.add_argument("index", nargs="+")
    s.add_argument("--write", action="store_true", help="save the changes (a .bak copy is kept beside each file)")
    s.set_defaults(fn=cmd_ties)

    s = sub.add_parser("portraits", help="rewrite profiles from every passage that mentions each entity (a cloud model)")
    s.add_argument("index", nargs="+", help="index files, in series reading order")
    s.add_argument("--epub", action="append", help="each index's EPUB, in the same order (default: the web app's copy)")
    s.add_argument("--data", default="lorekeeper-data")
    _add_provider_args(s, "claude")
    s.add_argument("--model", default=None, help="model name (default: the provider's cheap model; for Claude, "
                                                  "claude-sonnet-5-5 is sharper at ~20x the cost)")
    s.add_argument("--prior", action="append", help="an earlier series book's index, read only (repeatable, reading order)")
    s.add_argument("--redo", action="store_true", help="remove existing portraits first")
    s.add_argument("--out", help="write the results to this directory instead of in place")
    s.add_argument("--backup", default="lorekeeper-data/backups", help="where originals are copied first")
    s.set_defaults(fn=cmd_portraits)

    for name, fn, helptext in (
            ("backfill-settings", cmd_backfill_settings, "give an index's events a setting (where they happen) with a cheap model, read from the scene up to each event, and link them to places, no rebuild"),
            ("backfill-groups", cmd_backfill_groups, "tie each person and creature to the group entities (caste, people, house, order) the text says they belong to, with a cheap model, no rebuild")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("index", nargs="+", help="index files, written in place (a .bak copy first)")
        s.add_argument("--epub", action="append", required=True, help="each index's EPUB, in the same order")
        s.add_argument("--prior", action="append", metavar="INDEX", help="an earlier series book's index (its places or groups are offered too); repeat")
        _add_provider_args(s, "claude")
        s.add_argument("--model", default=None, help="model name (default: the provider's cheap model)")
        s.add_argument("--dry-run", action="store_true", help="print the plan and the estimate; call and write nothing")
        s.add_argument("--cap", type=float, default=None, metavar="DOLLARS", help="stop before spending more than this")
        s.add_argument("--data", default="lorekeeper-data", help="the server's data dir, to see whether a job is writing the index")
        if name == "backfill-settings":
            s.add_argument("--no-check", action="store_true", help="skip the fact-check of each place (more settings, now and then one the text does not put there)")
        else:
            s.set_defaults(no_check=False)
        s.set_defaults(fn=fn)

    s = sub.add_parser("arcs", help="write a short arc per entity per book from the index's events (a cloud model)")
    s.add_argument("index", nargs="+", help="index files, in series reading order")
    s.add_argument("--epub", action="append", help="each index's EPUB, in the same order, for exact chapter ends (default: the index's chapter recaps)")
    _add_provider_args(s, "claude")
    s.add_argument("--model", default=None, help="model name (default: the provider's cheap model)")
    s.add_argument("--prior", action="append", help="an earlier series book's index, read only (repeatable, reading order)")
    s.add_argument("--redo", action="store_true", help="remove existing arcs first")
    s.add_argument("--out", help="write the results to this directory instead of in place")
    s.add_argument("--backup", default="lorekeeper-data/backups", help="where originals are copied first")
    s.set_defaults(fn=cmd_arcs)

    s = sub.add_parser("faces", help="dry run of the series faces: the cast, the faces held and the portraits usable as one (no model call)")
    s.add_argument("index", nargs="+", help="index files of one series, in reading order")
    s.add_argument("--art", help="the folder holding the art sets (<textHash>/<style>/art.json); default: art/ beside each index")
    s.add_argument("--style", default="digital-art", help="the style whose folder is looked in when --art is not given")
    s.set_defaults(fn=cmd_faces)

    s = sub.add_parser("illustrate", help="draw chapter pictures and portraits for an index (Gemini or OpenAI for the pictures; a cheap text model writes the scene prompts and makes the choosing calls, a strong one the portrait prompts)")
    s.add_argument("index", nargs="+", help="index files of the run, in series reading order")
    s.add_argument("--epub", action="append", help="each index's EPUB, in the same order (required)")
    s.add_argument("--series", help="the series manifest, when the indexes are series books")
    s.add_argument("--prior", action="append", help="an earlier series book's index, read only: its art set (if any) is inherited (repeatable, reading order)")
    s.add_argument("--style", default="digital-art", help="one of: " + ", ".join(__import__("lorekeeper.art", fromlist=["STYLES"]).STYLES)
                   + "; or your own sentence describing the look (never an artist's name)")
    s.add_argument("--level", choices=["main", "all", "none"], default=None,
                   help="main: one picture per chapter; all: every drawable moment; none: no chapter pictures, portraits only (default: main for the last INDEX; earlier INDEX books get portraits only unless this is given)")
    s.add_argument("--portraits", choices=["main", "all", "none"], default="main",
                   help="whose portraits to draw: main, the recurring characters, named by at least 3 events (up to 30 a book); all, everyone "
                        "with a part; none (default: main)")
    s.add_argument("--faces", choices=["cast", "all", "none"], default="none",
                   help="the one face per character of the series, drawn first: cast, the recurring characters of every INDEX book (named by at least 3 "
                        "events of a book); all, everyone with a part; none (default: none). A face is filed in the book where the character first appears")
    s.add_argument("--no-portraits", dest="portraits", action="store_const", const="none", help="the same as --portraits none")
    s.add_argument("--provider", choices=list(_llm_images()), default="gemini", help="image provider (Claude cannot draw)")
    s.add_argument("--model", default=None, help="image model (default: the provider's own default)")
    s.add_argument("--quality", choices=["draft", "standard", "best"], default="standard")
    s.add_argument("--api-key-file", metavar="PATH", help="file holding the image provider's key (default: its environment variable)")
    s.add_argument("--text-provider", default=None, help="provider of the text models (default: claude when a key exists, else the image provider): its cheap model writes the scene prompts and makes the choosing calls, its strong model the portrait prompts, unless --writer, --picker or --portrait-writer say otherwise")
    s.add_argument("--text-model", default=None, help="the model that writes the scene prompts and makes the choosing calls (default: the provider's cheap model); portrait prompts stay with the strong model unless --portrait-writer is given")
    s.add_argument("--writer", metavar="PROVIDER:MODEL", default=None,
                   help="the model that writes the scene prompts (chapter and moment pictures; default: --text-provider's cheap model, or --text-model)")
    s.add_argument("--portrait-writer", metavar="PROVIDER:MODEL", default=None,
                   help="the model that writes the prompts of portraits, places and things (default: --text-provider's strong model)")
    s.add_argument("--picker", metavar="PROVIDER:MODEL", default=None,
                   help="the model that makes the choosing calls: chapter screening, the look index, the look sentences (default: --text-model when given, else --text-provider's cheap model)")
    s.add_argument("--portrait-model", metavar="[PROVIDER:]MODEL", default=None,
                   help="the image model that draws portraits, places and things (PROVIDER:MODEL, or a model of --provider; default: the scene image model)")
    s.add_argument("--base-url", default=None, help=argparse.SUPPRESS)
    s.add_argument("--cap", type=float, default=10.0, help="stop when the run has cost this many dollars (default 10); what was drawn is kept")
    s.add_argument("--limit", type=int, default=None, help="draw at most this many pictures")
    s.add_argument("--chapters", help="table-of-contents entries to draw chapter pictures for, e.g. 5-7 (see `toc`)")
    s.add_argument("--out", help="where to write the art set of the last index (default: art/<textHash>/<style>/ beside the index)")
    s.set_defaults(fn=cmd_illustrate)

    s = sub.add_parser("draw", help="draw one picture from a prompt with an image model (Gemini or OpenAI, your own key)")
    from . import llm as _llm
    s.add_argument("prompt")
    s.add_argument("-o", "--output", required=True, help="where to write the picture (an extension is added from its type if missing)")
    s.add_argument("--provider", choices=list(_llm.IMAGE_PROVIDERS), default="gemini",
                   help="gemini or openai; Claude cannot draw. Keys come from --api-key-file or GEMINI_API_KEY / OPENAI_API_KEY.")
    s.add_argument("--model", help="image model id (default: the provider's default)")
    s.add_argument("--shape", choices=["square", "portrait", "landscape"], default="landscape")
    s.add_argument("--quality", choices=["draft", "standard", "best"], default="standard")
    s.add_argument("--ref", action="append", metavar="FILE", help="a picture the result should resemble (repeatable, at most 6)")
    s.add_argument("--api-key-file", metavar="PATH", help="file holding the API key (default: the provider's environment variable)")
    s.set_defaults(fn=cmd_draw)

    s = sub.add_parser("conformance", help="run (or regenerate) conformance cases")
    s.add_argument("dir", nargs="?", default="conformance")
    s.add_argument("--update", action="store_true", help="rewrite expected views from the reference implementation")
    s.set_defaults(fn=cmd_conformance)

    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
