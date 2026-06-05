"""PRAETOR command-line demo.

    python -m praetor run FSLR                 # diligence on First Solar (default)
    python -m praetor run AAPL --offline       # use only cached data, no network
    python -m praetor run NEE --out memo.md     # write the full memo to a file
    python -m praetor run FSLR --only INTEGRITAS,FISCUS,LEX

Renders the verdict, the ranked red-flag register and (optionally) the full
cited memo. Runs keyless and offline-capable by design.
"""
from __future__ import annotations

import argparse
import os
import sys

from .models import Recommendation, Severity, Workstream


def _maybe_rich():
    try:
        from rich.console import Console
        return Console()
    except Exception:
        return None


_SEV_TAG = {
    Severity.CRITICAL: "CRIT", Severity.HIGH: "HIGH", Severity.MEDIUM: "MED ",
    Severity.LOW: "LOW ", Severity.INFO: "INFO",
}
_REC_TXT = {
    Recommendation.GO: "GO", Recommendation.NO_GO: "NO-GO",
    Recommendation.CONDITIONAL: "CONDITIONAL",
}


def _print_console(result: dict, console) -> None:
    deal = result["deal"]
    verdict = result["verdict"]
    findings = result["findings"]

    def line(s=""):
        if console:
            console.print(s)
        else:
            print(_strip(s))

    line()
    line(f"[bold]══ PRAETOR · {deal.code_name} ══[/bold]")
    line(f"Target: [bold]{deal.target_name}[/bold]  ·  {deal.sector}  ·  {deal.jurisdiction}")
    line()
    color = {"GO": "green", "NO-GO": "red", "CONDITIONAL": "yellow"}[
        _REC_TXT[verdict.recommendation]]
    line(f"VERDICT: [{color} bold]{_REC_TXT[verdict.recommendation]}[/{color} bold] "
         f"(confidence {verdict.confidence:.0%})")
    line(f"  {verdict.headline}")
    line()

    counts = {s: len([f for f in findings if f.severity == s]) for s in Severity}
    line(f"Register: [red]{counts[Severity.CRITICAL]} critical[/red] · "
         f"[dark_orange]{counts[Severity.HIGH]} high[/dark_orange] · "
         f"[yellow]{counts[Severity.MEDIUM]} medium[/yellow] · "
         f"{counts[Severity.LOW]} low · {counts[Severity.INFO]} info")
    line()
    line("[bold]Top findings (by deal impact):[/bold]")
    shown = [f for f in findings if f.severity.rank >= Severity.MEDIUM.rank][:14]
    for f in shown:
        cite = f.source_refs[0].short() if f.source_refs else "uncited"
        sevc = {"CRIT": "red", "HIGH": "dark_orange", "MED ": "yellow"}.get(
            _SEV_TAG[f.severity], "white")
        line(f"  [{sevc}]{_SEV_TAG[f.severity]}[/{sevc}] [{f.workstream.value}] "
             f"{f.claim}  [dim]· {cite}[/dim]")
    line()
    if verdict.conditions_precedent:
        line("[bold]Conditions precedent:[/bold]")
        for c in verdict.conditions_precedent[:5]:
            line(f"  • {c}")
        line()
    if result.get("gates"):
        line("[bold]Human gates raised:[/bold]")
        for g in result["gates"]:
            line(f"  • [{g.severity.value.upper()}] {g.reason} ({len(g.finding_ids)} findings)")
        line()
    live = "live LLM" if result.get("_llm_live") else "offline/templated narration"
    line(f"[dim]{len(result.get('audit', []))} audit events · {live} · "
         "public SEC filings only — not investment advice[/dim]")


def _strip(s: str) -> str:
    import re
    return re.sub(r"\[/?[a-z0-9_ #]+\]", "", s)


def cmd_run(args) -> int:
    if args.offline:
        os.environ["PRAETOR_OFFLINE"] = "1"
    # import after env is set so config picks it up
    from .config import get_config
    get_config.cache_clear()  # type: ignore[attr-defined]
    from .orchestrator import Orchestrator
    from .report import render_memo

    console = _maybe_rich()
    progress = (lambda m: console.print(f"[dim]{m}[/dim]")) if console else (lambda m: print(m))

    only = None
    if args.only:
        try:
            only = [Workstream(w.strip().upper()) for w in args.only.split(",") if w.strip()]
        except ValueError as e:
            print(f"Unknown workstream in --only: {e}", file=sys.stderr)
            return 2

    orch = Orchestrator(progress=progress)
    try:
        result = orch.run_ticker(args.ticker, workstreams=only, buyer=args.buyer)
    except ValueError as e:
        print(f"\nError: {e}", file=sys.stderr)
        return 1
    result["_llm_live"] = orch.llm.live

    _print_console(result, console)

    if args.out:
        memo = render_memo(result)
        with open(args.out, "w") as fh:
            fh.write(memo)
        print(f"\nFull memo written to {args.out}")
    elif args.memo:
        print("\n" + "=" * 70 + "\n")
        print(render_memo(result))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="praetor", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd")

    r = sub.add_parser("run", help="run diligence on a US-listed ticker")
    r.add_argument("ticker", nargs="?", default="FSLR",
                   help="ticker or company name (default: FSLR / First Solar)")
    r.add_argument("--offline", action="store_true", help="use cached data only")
    r.add_argument("--only", help="comma-separated workstreams (e.g. INTEGRITAS,FISCUS)")
    r.add_argument("--buyer", default="", help="buyer name for the memo")
    r.add_argument("--out", help="write the full Markdown memo to this file")
    r.add_argument("--memo", action="store_true", help="print the full Markdown memo")
    r.set_defaults(func=cmd_run)

    args = p.parse_args(argv)
    if not getattr(args, "func", None):
        p.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
