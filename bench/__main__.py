"""`uv run python -m bench <command>`: build the semester corpus step by step."""
from __future__ import annotations

import argparse
import json
import tarfile
import os
import sys
from pathlib import Path

from bench.paths import corpus_root

SEMESTER = ("2026-08-01", "2026-12-31")


def _dsn() -> str:
    dsn = os.environ.get("PORTAL_DATABASE_URL")
    if not dsn:
        sys.exit("Set PORTAL_DATABASE_URL to the Portal's DIRECT_URL (it is never printed).")
    return dsn


def cmd_inventory(args: argparse.Namespace) -> None:
    from bench import inventory, portal_db
    with portal_db.connect(_dsn()) as conn:
        jobs = portal_db.fetch_jobs(conn, args.start, args.end)
        pubs = portal_db.fetch_publications(conn, args.start, args.end)
        manual = portal_db.fetch_manual_dates(conn, args.start, args.end)
        rules = portal_db.fetch_house_rules(conn)
    records = inventory.build_records(jobs, pubs, manual)
    root = corpus_root()
    inventory.write_csv(inventory.to_rows(records), root / "inventory.csv")
    (root / "records.json").write_text(
        json.dumps([inventory.record_to_json(r) for r in records], indent=1, default=str))
    (root / "house_rules.txt").write_text(rules or "")
    aired = sum(1 for r in records if r.publication and r.publication.get("videoId"))
    print(f"{len(records)} show dates, {len(jobs)} jobs, {aired} aired → {root / 'inventory.csv'}")


def load_records() -> list:
    from bench.inventory import record_from_json
    path = corpus_root() / "records.json"
    if not path.exists():
        sys.exit("Run `python -m bench inventory` first.")
    return [record_from_json(d) for d in json.loads(path.read_text())]


def cmd_collect(args: argparse.Namespace) -> None:
    import dataclasses

    from bench import collect, nas
    if not os.environ.get("SSHPASS"):
        sys.exit("Export SSHPASS with the NAS password first (see CLAUDE.md).")
    records = [r for r in load_records() if (r.publication or {}).get("videoId")]
    if args.dates:
        records = [r for r in records if r.date in args.dates]
    names = None
    for rec in records:
        if not rec.recording_paths:
            names = names if names is not None else nas.list_names("Shows")
            rec = dataclasses.replace(rec, recording_paths=tuple(collect.recordings_by_date(rec.date, names)))
        print(f"{rec.date}: pulling …", flush=True)
        collect.collect_show(rec, corpus_root())
        meta = json.loads((corpus_root() / rec.date / "show.json").read_text())
        note = f" (missing: {', '.join(meta['missing'])})" if meta["missing"] else ""
        print(f"{rec.date}: done, aired from {meta['aired_source']}{note}", flush=True)


def cmd_feedback(args: argparse.Namespace) -> None:
    from bench import feedback
    sheet = corpus_root() / "feedback.csv"
    if args.count:
        for kind, n in feedback.count(sheet).items():
            print(f"{n:3d}  {kind}")
        return
    items = feedback.extract(load_records())
    feedback.write_sheet(items, sheet)
    print(f"{len(items)} items → {sheet} (fill the kinds column, then run with --count)")


def cmd_keys(args: argparse.Namespace) -> None:
    from bench import keys, package
    hand = []
    for rec in load_records():
        show = corpus_root() / rec.date
        if not (rec.publication or {}).get("videoId"):
            continue
        if rec.hand_edited or not rec.aired_job_id:
            hand.append(rec.date)
            continue
        job = next(j for j in rec.jobs if j["id"] == rec.aired_job_id)
        tar = keys.bundle_for_version(show, job["id"], job["version"])
        if tar is None:
            print(f"{rec.date}: no debug bundle for v{job['version']}; no key")
            continue
        aired = keys.aired_file(show)
        if aired is None:
            print(f"{rec.date}: no single finished aired file; no key")
            continue
        bundle = keys.read_bundle(tar)
        gap = keys.length_gap(bundle["edl"], keys.file_resolver(show, package.default()), aired)
        check = "length unchecked (a package isn't here)" if gap is None else f"length off by {gap:+.2f} s"
        if gap is not None and abs(gap) > 1.0:
            print(f"{rec.date}: {check}; the aired file isn't v{job['version']}, treating it as a hand edit")
            hand.append(rec.date)
            continue
        key = {**keys.editor_key(bundle, rec), "verified": gap is not None}
        keys.write_key(show, key, keys.claim_for(bundle["brief"], rec))
        print(f"{rec.date}: key from {key['origin']}, {check}")
    (corpus_root() / "hand_edits.json").write_text(json.dumps(hand))
    for date in hand:
        hand_key_for(date)


def hand_key_for(date: str) -> None:
    from bench import align, cuts, handkey, keys
    show = corpus_root() / date
    recordings = sorted((show / "recordings").glob("*.mov"))
    aired = keys.aired_file(show)
    if len(recordings) != 1 or aired is None:
        print(f"{date}: hand key needs one recording and the aired file, found {len(recordings)}; skipped")
        return
    files = {"main": recordings[0]}
    spans = align.align(align.envelope_of(aired), {"main": align.envelope_of(recordings[0])})
    spans = cuts.refine(aired, spans, files)
    try:
        key = handkey.hand_key(spans, cuts.probe_fps(recordings[0]), "M")
    except handkey.KeyError_ as e:
        print(f"{date}: {e}; no key")
        return
    golden = show / "golden"
    golden.mkdir(exist_ok=True)
    (golden / "expected.json").write_text(json.dumps(key, indent=2))
    unknown = sum(x.get("seconds", 0) for x in key["segments"] if x["kind"] == "unknown")
    takes = sum(1 for x in key["segments"] if x["kind"] == "source")
    print(f"{date}: hand key, {takes} takes, min confidence {key['min_confidence']:.2f}, {unknown:.1f} s unknown")


def cmd_split(args: argparse.Namespace) -> None:
    from bench import split
    facts = split.show_facts(corpus_root())
    result = split.split(facts)
    split.save(result, corpus_root() / "split.json", force=args.force)
    print(json.dumps(result))


def cmd_review(args: argparse.Namespace) -> None:
    from bench import review
    for date in json.loads((corpus_root() / "hand_edits.json").read_text()):
        show = corpus_root() / date
        if (show / "golden" / "expected.json").exists():
            print(review.sheet(show, corpus_root() / "review" / f"{date}.jpg"))


FIXTURE_CLAIMS = {"2026-10-21": Path("~/InFocusEditor/fixtures/2026-10-21/golden/claim.json").expanduser()}


def cmd_claims(args: argparse.Namespace) -> None:
    from bench import claims
    rules_path = corpus_root() / "house_rules.txt"
    rules = rules_path.read_text() if rules_path.exists() else ""
    for rec in load_records():
        show = corpus_root() / rec.date
        if not (rec.publication or {}).get("videoId"):
            continue
        out = show / "bench" / "claim.json"
        if rec.date in FIXTURE_CLAIMS and FIXTURE_CLAIMS[rec.date].exists():
            claim, how = json.loads(FIXTURE_CLAIMS[rec.date].read_text()), "fixture claim"
        else:
            try:
                claim, how = claims.first_edit(show, rec, rules), "first edit"
            except claims.ClaimError as e:
                print(f"{rec.date}: skipped ({e})")
                continue
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(claim, indent=1))
        print(f"{rec.date}: {how}, {len(claim['downloads'])} files")


def pick_shows(which: str) -> list[Path]:
    """`dev`, `held_out`, `rest` (from split.json), `all`, or comma-separated dates; only shows with a claim."""
    root = corpus_root()
    if which in ("dev", "held_out", "rest"):
        dates = json.loads((root / "split.json").read_text())[which]
    elif which == "all":
        dates = [p.parent.parent.name for p in root.glob("*/bench/claim.json")]
    else:
        dates = which.split(",")
    shows = [root / d for d in sorted(dates)]
    missing = [s.name for s in shows if not (s / "bench" / "claim.json").exists()]
    if missing:
        sys.exit(f"No claim for {', '.join(missing)}; run `python -m bench claims` first.")
    return shows


def cmd_run(args: argparse.Namespace) -> None:
    from bench import ledger, run
    ledger_csv = corpus_root() / "runs" / "ledger.csv"
    specs = run.plan(pick_shows(args.shows), args.setup.split(","), args.repeat, corpus_root() / "runs" / args.set,
                     retry=args.retry)
    started = ledger.count(ledger_csv)
    print(f"{len(specs)} run(s) planned; runs started so far {started}, after this set {started + len(specs)} "
          f"(budget {run.BUDGET}, hard stop {run.HARD_STOP})")
    for spec in specs:
        print(f"  {spec.show.name} {spec.setup} #{spec.n} -> {spec.dir}")
    if args.dry_run or not specs:
        return
    try:
        run.execute(specs, ledger_csv, over_budget=args.over_budget)
    except run.BudgetError as e:
        sys.exit(f"Stopped: {e}")


def score_set(name: str) -> list[dict]:
    from bench import score
    rows = []
    for run_dir in sorted((corpus_root() / "runs" / name).glob("*-sol-*-*")):
        show, _, rest = run_dir.name.partition("-sol-")
        setup, _, n = ("sol-" + rest).rpartition("-")
        key_path, claim_path = (corpus_root() / show / "golden" / "expected.json",
                                corpus_root() / show / "bench" / "claim.json")
        if not key_path.exists():
            print(f"{run_dir.name}: no answer key; not scored")
            continue
        row = score.score_run(run_dir, json.loads(key_path.read_text()), json.loads(claim_path.read_text()))
        rows.append({"show": show, "setup": setup, "n": int(n), **row})
    return rows


def cmd_report(args: argparse.Namespace) -> None:
    from bench import ledger, report
    rows = score_set(args.set)
    held = set(json.loads((corpus_root() / "split.json").read_text())["held_out"])
    out = [f"# Run set {args.set}", "", report.table(rows, held)]
    baseline_path = corpus_root() / "runs" / "baseline.json"
    if args.against:
        base = json.loads(baseline_path.read_text())
        dev = set(json.loads((corpus_root() / "split.json").read_text())["dev"])
        if dev - set(base):
            raise SystemExit(f"the baseline has no run of {', '.join(sorted(dev - set(base)))}: it can't gate a release")
        cand = report.gate_rows([r for r in rows if r["show"] in dev], args.setup)
        ok, reasons = report.gate({s: r for s, r in base.items() if s in dev}, cand)
        out += ["", f"## Ship gate against the baseline: {'PASS' if ok else 'FAIL'}", ""]
        out += [f"- {r}" for r in reasons]
    out += ["", f"Agent runs started so far: {ledger.count(corpus_root() / 'runs' / 'ledger.csv')} of the 110 budget."]
    path = corpus_root() / "runs" / args.set / "report.md"
    path.write_text("\n".join(out) + "\n")
    if args.save_baseline:
        baseline_path.write_text(json.dumps(report.baseline_rows(rows, held, args.setup), indent=1))
    print("\n".join(out))


def cmd_timings(args: argparse.Namespace) -> None:
    import csv
    from bench import timings
    rows = []
    for show in sorted(p for p in corpus_root().iterdir() if (p / "debug").is_dir()):
        for tar in sorted((show / "debug").glob("*.tar.gz")):
            try:
                rows.append({"date": show.name, **timings.for_bundle(tar)})
            except (tarfile.TarError, OSError, ValueError) as e:
                print(f"{show.name}: skipped {tar.name} ({e.__class__.__name__})")
    fields = ["date", "bundle", "version", "kind"]
    fields += sorted({k for r in rows for k in r if k.endswith("_s") and k != "total_s"})
    fields += ["total_s", "agent_turns", "input_tokens", "cached_input_tokens", "output_tokens"]
    with (corpus_root() / "timings.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} bundles -> {corpus_root() / 'timings.csv'}")


def cmd_replay(args: argparse.Namespace) -> None:
    import subprocess
    from bench import package, replay
    script = Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts/announcement_media.py"

    def stand_in(path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, str(script), "make", replay.STAND_IN, str(path)], check=True)

    out = args.out or corpus_root() / "runs" / "replay"
    for date in args.shows.split(","):
        print(replay.rebuild(corpus_root() / date, out, package.default(), stand_in))


def cmd_summary(args: argparse.Namespace) -> None:
    from bench import summary
    print(summary.write(corpus_root()))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="bench")
    sub = parser.add_subparsers(dest="command", required=True)
    inv = sub.add_parser("inventory", help="read the Portal (read-only) and list the semester's shows")
    inv.add_argument("--from", dest="start", default=SEMESTER[0])
    inv.add_argument("--to", dest="end", default=SEMESTER[1])
    inv.set_defaults(func=cmd_inventory)
    col = sub.add_parser("collect", help="pull recordings, aired files and debug bundles from the NAS")
    col.add_argument("--date", dest="dates", action="append", help="only this show date (repeatable)")
    col.set_defaults(func=cmd_collect)
    fb = sub.add_parser("feedback", help="write the producer-feedback sheet, or count its labels")
    fb.add_argument("--count", action="store_true")
    fb.set_defaults(func=cmd_feedback)
    sub.add_parser("keys", help="answer keys from the aired editor versions").set_defaults(func=cmd_keys)
    sp = sub.add_parser("split", help="choose held-out and dev shows (once)")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_split)
    sub.add_parser("review", help="contact sheets for checking hand keys by eye").set_defaults(func=cmd_review)
    sub.add_parser("summary", help="write SUMMARY.md").set_defaults(func=cmd_summary)
    sub.add_parser("timings", help="stage times and tokens from every debug bundle").set_defaults(func=cmd_timings)
    rl = sub.add_parser("replay", help="rebuild finished jobs so the pipeline scripts can run with no agent")
    rl.add_argument("--shows", required=True, help="comma-separated dates")
    rl.add_argument("--out", type=Path)
    rl.set_defaults(func=cmd_replay)
    sub.add_parser("claims", help="rebuild each show's first-edit claim for the bench").set_defaults(func=cmd_claims)
    rp = sub.add_parser("run", help="run the editor on corpus shows (counts against the run budget)")
    rp.add_argument("--set", required=True, help="name of the run set, e.g. baseline")
    rp.add_argument("--shows", default="dev", help="dev, held_out, rest, all, or comma-separated dates")
    rp.add_argument("--setup", default="sol-medium", help="sol-low, sol-medium, or both comma-separated")
    rp.add_argument("--repeat", type=int, default=1)
    rp.add_argument("--retry", action="store_true", help="run again the runs that didn't reach review")
    rp.add_argument("--over-budget", action="store_true", help="allow runs past 110 (never past 130)")
    rp.add_argument("--dry-run", action="store_true")
    rp.set_defaults(func=cmd_run)
    rep = sub.add_parser("report", help="score a run set; optionally save it as the baseline or gate it")
    rep.add_argument("--set", required=True)
    rep.add_argument("--save-baseline", action="store_true", help="save this set's non-held-out first runs")
    rep.add_argument("--setup", default="sol-medium", help="the setup the baseline and the gate use")
    rep.add_argument("--against", action="store_true", help="apply the ship gate against runs/baseline.json "
                     "(a show's latest repeat counts: re-run one with --shows <date> --repeat 2)")
    rep.set_defaults(func=cmd_report)
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
