"""Text-mode call simulator: you play the retailer.

    .venv/bin/python -m marico_agent.chat R031            # Tamil retailer
    .venv/bin/python -m marico_agent.chat R002 --trace    # show tool calls

In-call commands: /order (current cart), /brief (what the agent knows),
/quit (hang up).
"""
from __future__ import annotations

import argparse
import json

from . import open_store
from .agent import DoNotCallError, TelecallAgent

DIM, BOLD, CYAN, GREEN, YELLOW, RED, RESET = ("\033[2m", "\033[1m", "\033[36m", "\033[32m",
                                              "\033[33m", "\033[31m", "\033[0m")


def _short(result: dict) -> str:
    keep = {k: v for k, v in result.items() if k not in ("cart", "candidates", "order",
                                                         "alternatives", "lines")}
    s = json.dumps(keep, ensure_ascii=False)
    return s if len(s) < 220 else s[:217] + "..."


def show(reply, trace: bool) -> None:
    if trace:
        for e in reply.tool_events:
            ok = e["result"].get("ok", True) if isinstance(e["result"], dict) else False
            colour = GREEN if ok else YELLOW
            print(f"{DIM}  ⚙ {e['tool']}({json.dumps(e.get('args', {}), ensure_ascii=False)})"
                  f" → {colour}{_short(e['result']) if isinstance(e['result'], dict) else e['result']}"
                  f"{RESET}")
    if reply.text:
        print(f"{CYAN}{BOLD}Meera:{RESET} {reply.text}  {DIM}({reply.latency_s}s){RESET}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("retailer_id")
    ap.add_argument("--trace", action="store_true", help="show tool calls and results")
    ap.add_argument("--allow-dnc", action="store_true", help="call even if flagged do-not-call")
    a = ap.parse_args()

    store, catalog = open_store()
    try:
        agent = TelecallAgent(store, catalog, a.retailer_id.upper(), allow_dnc=a.allow_dnc)
    except DoNotCallError as e:
        print(f"{RED}Call blocked:{RESET} {e}")
        return
    r = agent.brief["retailer"]
    print(f"{DIM}Calling {r['name']} ({r['id']}), {r['city']} · language {r['agent_language']}"
          f" · distributor {r['distributor_id']} · call {agent.session.call_id}{RESET}\n")
    show(agent.start(), a.trace)

    while not agent.ended:
        try:
            text = input(f"{BOLD}You (retailer):{RESET} ").strip()
        except (EOFError, KeyboardInterrupt):
            text = "/quit"
        if not text:
            continue
        if text == "/order":
            print(json.dumps(agent.session.cart(), indent=2, ensure_ascii=False))
            continue
        if text == "/brief":
            print(agent.system_prompt.split("CALL BRIEF", 1)[1])
            continue
        if text == "/quit":
            agent.hang_up()
            break
        show(agent.respond(text), a.trace)

    s = agent.session
    print(f"\n{DIM}Call ended · outcome {s.outcome} · tasks {s.tasks or '-'}{RESET}")
    if s.order_id:
        row = store.con.execute("SELECT record_json FROM orders WHERE order_id=?",
                                (s.order_id,)).fetchone()
        print(f"{GREEN}{BOLD}Order record sent to distributor:{RESET}")
        print(json.dumps(json.loads(row[0]), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
