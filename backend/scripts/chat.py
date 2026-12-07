"""Chat with the agent graph from the terminal (no web UI needed).

    python -m scripts.chat                 # as customer 1 (Alex)
    python -m scripts.chat --customer 2    # as Jordan
    python -m scripts.chat --mode single --no-critic

Commands:  /approve  /reject [note]  (decide the pending action as an admin)   /new   /quit
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agents.runner import AgentRunner, pending_actions  # noqa: E402
from app.db import init_db  # noqa: E402
from app.seed import run as seed  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--customer", type=int, default=1)
    ap.add_argument("--mode", default=None, choices=["multi", "single"])
    ap.add_argument("--no-critic", action="store_true")
    args = ap.parse_args()
    init_db()
    seed(index=True)
    agent = AgentRunner(mode=args.mode, use_critic=False if args.no_critic else None)
    conv: str | None = None
    print("SupportPilot CLI. Type a message, or /approve, /reject [note], /new, /quit.\n")
    while True:
        try:
            msg = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not msg:
            continue
        if msg == "/quit":
            break
        if msg == "/new":
            conv = None
            continue
        if msg.startswith(("/approve", "/reject")):
            acts = pending_actions(conv) if conv else []
            if not acts:
                print("  (no pending action)")
                continue
            res = agent.resume(acts[0].id, msg.startswith("/approve"), "cli-admin", msg.partition(" ")[2] or None)
            print(f"bot> {res['message']['content']}\n")
            continue
        for e in agent.run_turn(args.customer, msg, conv):
            if e["type"] == "conversation":
                conv = e["id"]
            elif e["type"] == "step":
                print(f"  .. {e['label']}")
            elif e["type"] == "message":
                print(f"bot> {e['content']}\n  [intent={e['intent']} status={e['status']} "
                      f"latency={e['latency_ms']}ms tokens={e['tokens']} cost=${e['cost_usd']:.5f}]\n")
            elif e["type"] in ("notice", "error"):
                print(f"  !! {e.get('text') or e.get('message')}\n")


if __name__ == "__main__":
    main()
