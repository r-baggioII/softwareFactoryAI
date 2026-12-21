"""`sfai-intake chat`: talk to the intake from a terminal, through the API (ADR 19).

It is a channel like the portal's chat or the voice agent: it only sends the client's words
to `/intake/sessions` and prints the replies. Needs `make api` and a client token.
"""

import argparse
import os
import sys
from typing import Any

import httpx


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    chat = sub.add_parser("chat", help="start a conversation, or continue one with --session")
    chat.add_argument("--api", default="http://127.0.0.1:18000")
    chat.add_argument("--repo", default="r-baggioII/whiteabord")
    chat.add_argument("--language", default="es")
    chat.add_argument("--session", help="the id of a session to continue")
    args = parser.parse_args(argv)
    token = os.environ.get("SFAI_TOKEN")
    if not token:
        sys.exit("set SFAI_TOKEN to a client token (make token)")
    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(base_url=args.api, headers=headers, timeout=600) as http:
        if args.session:
            session = _ok(http.get(f"/intake/sessions/{args.session}"))
            print(f"agent> {session['messages'][-1]['text']}\n")
        else:
            body = {"repo": args.repo, "language": args.language}
            started = _ok(http.post("/intake/sessions", json=body))
            session = started["session"]
            print(f"session {session['id']} (trace {session['trace_id']})\n")
            print(f"agent> {started['reply']}\n")
        while session["state"] != "confirmed":
            try:
                text = input("you> ").strip()
            except (EOFError, KeyboardInterrupt):
                print(f"\ncontinue later with: sfai-intake chat --session {session['id']}")
                return
            if not text:
                continue
            response = http.post(f"/intake/sessions/{session['id']}/messages", json={"text": text})
            if response.status_code == 502:
                print("(the model did not answer; say it again)\n")
                continue
            turn = _ok(response)
            session = turn["session"]
            print(f"\nagent> {turn['reply']}\n")
        print(f"Work Item {session['workitem_id']} is confirmed: the factory takes over.")


def _ok(response: httpx.Response) -> dict[str, Any]:
    if response.is_error:
        sys.exit(f"{response.status_code}: {response.text}")
    return dict(response.json())
