"""Scenario runner: plays every test scenario against the live agent and scores it.

    .venv/bin/python -m marico_agent.evaluate                    # all scenarios
    .venv/bin/python -m marico_agent.evaluate --only CS04,CS07   # a subset
    .venv/bin/python -m marico_agent.evaluate --repeat 3         # reliability
    .venv/bin/python -m marico_agent.evaluate --rerun-failed     # last run's failures
    .venv/bin/python -m marico_agent.evaluate --combine          # report: latest result per scenario

Each scenario runs on a fresh copy of the database. Results go to
reports/runs/<timestamp>/ (one JSON per scenario, with the transcript) and a
summary to reports/scenario_report.md. After partial reruns, --combine rewrites that
report from the latest scored result of every scenario across all runs.
"""
from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path

from . import config
from .agent import TelecallAgent
from .catalog import Catalog
from .data import Store, build_database
from .scenarios import BY_ID, DEFAULT_LINES, SCENARIOS, Run, Scenario

REPORTS = config.ROOT / "reports"


class ScriptedRetailer:
    """Says the scenario's lines in order, reacting to the agent's state."""

    def __init__(self, sc: Scenario):
        self.sc = sc
        self.stage = "identity"
        self.beat = 0
        self.read_back_replies = list(sc.on_read_back)
        self.closing_used = 0
        self.language = sc.language
        self.affirmed = False

    def _lines(self) -> dict:
        return DEFAULT_LINES[self.language]

    def next_line(self, agent: TelecallAgent) -> str | None:
        s = agent.session
        if self.stage == "identity":
            self.stage = "beats" if self.sc.skip_time_reply or self.sc.identity else "time"
            return self.sc.identity or self._lines()["identity"]
        if self.stage == "time":
            self.stage = "beats"
            return self._lines()["time"]
        if self.beat < len(self.sc.beats):
            if self.sc.switch_beat is not None and self.beat >= self.sc.switch_beat:
                self.language = self.sc.switch_language
            line = self.sc.beats[self.beat]
            self.beat += 1
            return line
        # The agent re-asking about the retailer's own request after the engine
        # refused a line (unclear pack/quantity) gets a "yes, that one".
        last = agent.session.events[-6:]
        refused = any(e["event"] == "evidence_rejected" for e in last)
        if refused and not self.affirmed:
            self.affirmed = True
            return self._lines()["affirm"]
        read_back_pending = bool(s.lines) and s.read_back_version == s.version and not s.order_id
        if read_back_pending:
            return self.read_back_replies.pop(0) if self.read_back_replies else self._lines()["confirm"]
        closing = self._lines()["closing"]
        if self.closing_used < len(closing):
            self.closing_used += 1
            return closing[self.closing_used - 1]
        return None                                    # retailer hangs up


def play(sc: Scenario, template_db: Path, workdir: Path) -> dict:
    db = workdir / f"{sc.id}.db"
    shutil.copy(template_db, db)
    store = Store(db)
    catalog = Catalog(store.products)
    agent = TelecallAgent(store, catalog, sc.retailer_id)
    actor = ScriptedRetailer(sc)
    t0 = time.time()
    first = agent.start()
    turns = [{"retailer": None, "agent": first.text, "events": first.tool_events,
              "latency_s": first.latency_s}]
    while not agent.ended and len(turns) <= sc.max_turns:
        line = actor.next_line(agent)
        if line is None:
            break
        r = agent.respond(line)
        turns.append({"retailer": line, "agent": r.text, "events": r.tool_events,
                      "latency_s": r.latency_s})
    if not agent.ended:
        agent.hang_up()
    run = Run(sc, agent.session, store, turns, agent.brief)
    checks = []
    for chk in sc.checks:
        try:
            name, ok, detail = chk(run)
        except Exception as e:                      # a broken check is a failure, not a crash
            name, ok, detail = (getattr(chk, "__qualname__", "check"), False, f"error: {e}")
        checks.append({"check": name, "passed": bool(ok), "detail": detail})
    llm_errors = [e for t in turns for e in t["events"] if e["tool"] == "llm_error"]
    usage = agent.llm.usage_log
    status = "ERROR" if llm_errors else ("PASS" if all(c["passed"] for c in checks) else "FAIL")
    order, tasks = run.order_lines(), run.tasks()
    store.con.close()
    return {
        "id": sc.id, "name": sc.name, "tests": sc.tests, "retailer_id": sc.retailer_id,
        "language": sc.language, "status": status, "checks": checks,
        "outcome": agent.session.outcome, "order": order, "tasks": tasks,
        "turns": len(turns), "seconds": round(time.time() - t0, 1),
        "llm_requests": sum(1 for u in usage if "failed" not in u),
        "llm_failed_attempts": sum(1 for u in usage if "failed" in u),
        "llm_errors": sorted({u["failed"] for u in usage if "failed" in u}),
        "avg_turn_latency_s": round(sum(t["latency_s"] for t in turns) / len(turns), 2),
        "max_turn_latency_s": max(t["latency_s"] for t in turns),
        "avg_model_latency_s": round(sum(u["latency_s"] for u in usage if "failed" not in u)
                                     / max(1, sum(1 for u in usage if "failed" not in u)), 2),
        "input_tokens": sum(u.get("promptTokenCount", 0) for u in usage),
        "output_tokens": sum(u.get("candidatesTokenCount", 0) for u in usage),
        "transcript": [{"retailer": t["retailer"], "agent": t["agent"],
                        "tools": [f"{e['tool']}({json.dumps(e.get('args', {}), ensure_ascii=False)})"
                                  f" -> {'ok' if e['result'].get('ok', True) else e['result'].get('error')}"
                                  for e in t["events"] if isinstance(e.get("result"), dict)]}
                       for t in turns],
    }


def write_report(results: list[dict], run_dir: Path) -> Path:
    passed = sum(r["status"] == "PASS" for r in results)
    errors = sum(r["status"] == "ERROR" for r in results)
    lat = [r["avg_turn_latency_s"] for r in results]
    lines = [
        "# Scenario test report", "",
        f"Run: {run_dir.name} · model: gemini-3.5-flash-lite (free tier)", "",
        f"**{passed} / {len(results)} passed**"
        + (f" · {errors} not scored (LLM/API error)" if errors else ""), "",
        f"Average turn latency {sum(lat) / len(lat):.1f}s (includes waiting for the free-tier "
        f"15 requests/min quota) · model latency per request "
        f"{sum(r['avg_model_latency_s'] for r in results) / len(results):.1f}s · "
        f"LLM requests {sum(r['llm_requests'] for r in results)} · "
        f"failed attempts {sum(r['llm_failed_attempts'] for r in results)} · "
        f"tokens in/out {sum(r['input_tokens'] for r in results):,} / "
        f"{sum(r['output_tokens'] for r in results):,}", "",
        "| ID | Scenario | Lang | Result | Outcome | Checks | Turns | Avg latency |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        ok = sum(c["passed"] for c in r["checks"])
        lines.append(f"| {r['id']} | {r['name']} | {r['language']} | **{r['status']}** | "
                     f"{r['outcome']} | {ok}/{len(r['checks'])} | {r['turns']} | "
                     f"{r['avg_turn_latency_s']}s |")
    bad = [r for r in results if r["status"] != "PASS"]
    if bad:
        lines += ["", "## Failures", ""]
        for r in bad:
            lines.append(f"### {r['id']} {r['name']} ({r['status']})")
            for c in r["checks"]:
                if not c["passed"]:
                    lines.append(f"- ✗ {c['check']}: {c['detail']}")
            lines.append("")
            lines.append("```")
            for t in r["transcript"]:
                if t["retailer"]:
                    lines.append(f"RETAILER: {t['retailer']}")
                for tool in t["tools"]:
                    lines.append(f"   tool: {tool}")
                if t["agent"]:
                    lines.append(f"AGENT:    {t['agent']}")
            lines.append("```")
    path = REPORTS / "scenario_report.md"
    path.write_text("\n".join(lines) + "\n")
    (run_dir / "summary.md").write_text("\n".join(lines) + "\n")
    return path


def combine_report() -> Path:
    """Latest scored result per scenario across reports/runs/*, in scenario order.

    A run cut short by the API (status ERROR) was never scored, so it does not replace an
    earlier PASS or FAIL; such runs are listed separately so nothing is hidden.
    """
    latest: dict[str, tuple[str, dict]] = {}
    history: dict[str, list[str]] = {}
    unscored: list[str] = []
    for run_dir in sorted(p for p in (REPORTS / "runs").iterdir() if p.is_dir() and p.name[:1].isdigit()):
        for f in sorted(run_dir.glob("*-*.json")):
            r = json.loads(f.read_text())
            if "status" not in r:
                continue
            history.setdefault(r["id"], []).append(r["status"])
            if r["status"] == "ERROR":
                unscored.append(f"{r['id']} in {run_dir.name}")
            else:
                latest[r["id"]] = (run_dir.name, r)
    rows = [(sc, *latest[sc.id]) for sc in SCENARIOS if sc.id in latest]
    passed = sum(r["status"] == "PASS" for _, _, r in rows)
    lines = [
        "# Scenario test report", "",
        f"Latest scored result of each scenario across all runs in `reports/runs/`, against the real model "
        f"(gemini-3.5-flash-lite, free tier). Built with `python -m marico_agent.evaluate --combine`.", "",
        f"**{passed} / {len(SCENARIOS)} passed** on their latest scored run"
        + (f" · {len(SCENARIOS) - len(rows)} never scored" if len(rows) < len(SCENARIOS) else ""), "",
        "| ID | Scenario | Lang | Result | Outcome | Checks | Turns | Run | All runs |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for sc, run, r in rows:
        ok = sum(c["passed"] for c in r["checks"])
        lines.append(f"| {r['id']} | {r['name']} | {r['language']} | **{r['status']}** | {r['outcome']} | "
                     f"{ok}/{len(r['checks'])} | {r['turns']} | [{run}](runs/{run}/{r['id']}-{r.get('repeat', 0)}.json) | "
                     f"{' '.join(history[r['id']])} |")
    lines += ["", "Every run's full results and transcripts are in `reports/runs/<run>/`. "
              "Earlier failures in the *All runs* column were fixed in code and re-run; "
              "the reasons are in each run's `summary.md`."]
    if unscored:
        lines += ["", "Runs cut short by the free-tier API quota (not scored): " + ", ".join(unscored) + "."]
    bad = [(run, r) for _, run, r in rows if r["status"] != "PASS"]
    if bad:
        lines += ["", "## Not passing on the latest run", ""]
        for run, r in bad:
            lines.append(f"### {r['id']} {r['name']} ({r['status']}, run {run})")
            lines += [f"- ✗ {c['check']}: {c['detail']}" for c in r["checks"] if not c["passed"]]
            lines.append("")
    path = REPORTS / "scenario_report.md"
    path.write_text("\n".join(lines) + "\n")
    return path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="comma-separated scenario IDs")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--rerun-failed", action="store_true")
    ap.add_argument("--combine", action="store_true", help="rewrite the report from all runs, no calls")
    a = ap.parse_args()
    if a.combine:
        print(f"report: {combine_report()}")
        return

    if a.only:
        chosen = [BY_ID[i.strip().upper()] for i in a.only.split(",")]
    elif a.rerun_failed:
        last = json.loads((REPORTS / "last_results.json").read_text())
        chosen = [BY_ID[r["id"]] for r in last if r["status"] != "PASS"]
    else:
        chosen = SCENARIOS

    run_dir = REPORTS / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    workdir = Path(tempfile.mkdtemp())
    template = build_database(workdir / "template.db")
    config.DATA_DIR = run_dir                      # transcripts land in the run folder

    results, consecutive_errors = [], 0
    for rep in range(a.repeat):
        for sc in chosen:
            r = play(sc, template, workdir)
            r["repeat"] = rep
            results.append(r)
            (run_dir / f"{sc.id}-{rep}.json").write_text(json.dumps(r, ensure_ascii=False, indent=2))
            mark = {"PASS": "✓", "FAIL": "✗", "ERROR": "!"}[r["status"]]
            failed = [c["check"] for c in r["checks"] if not c["passed"]]
            print(f"{mark} {sc.id:5} {sc.name:34} {r['status']:5} {r['outcome'] or '-':18} "
                  f"{r['turns']:2} turns {r['avg_turn_latency_s']:>4}s"
                  + (f"  failed: {failed}" if failed and r["status"] == "FAIL" else ""), flush=True)
            consecutive_errors = consecutive_errors + 1 if r["status"] == "ERROR" else 0
            if consecutive_errors >= 2:
                print("Stopping: the LLM API keeps failing (daily quota reached?).")
                break
        else:
            continue
        break
    (REPORTS / "last_results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))
    path = write_report(results, run_dir)
    from .dashboard import import_results
    import_results(results, run_dir / "calls.db")     # shown in the outcomes dashboard
    passed = sum(r["status"] == "PASS" for r in results)
    print(f"\n{passed}/{len(results)} passed · report: {path}")


if __name__ == "__main__":
    main()
