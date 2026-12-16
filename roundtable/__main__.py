"""Run a roundtable on an ADV-1 request from the command line, offline.

    python -m roundtable REQUEST.json --script SCRIPT.json
    python -m roundtable REQUEST.json --dry-run

--script replays canned agent answers (see ScriptedBackend); --dry-run has
every agent back the default. Neither calls an LLM. For live agents, use
the Jac walker in jac/roundtable/.
Exit codes: 0 recommendation printed, 2 request rejected, 3 no
recommendation (the request's default stands).
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from .backends import DefaultHoldingBackend, ScriptedBackend
from .session import NoRecommendation, RequestRejected, run_session


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m roundtable")
    ap.add_argument("request")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--script")
    src.add_argument("--dry-run", action="store_true")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--now", help="RFC 3339 time to run as (default: now)")
    args = ap.parse_args(argv)

    request = json.loads(Path(args.request).read_text(encoding="utf-8"))
    backend = (DefaultHoldingBackend() if args.dry_run
               else ScriptedBackend(json.loads(Path(args.script).read_text(encoding="utf-8"))))
    now = datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now else None
    try:
        result = run_session(request, backend, rounds=args.rounds, now=now)
    except RequestRejected as exc:
        print(f"rejected: {exc}", file=sys.stderr)
        return 2
    except NoRecommendation as exc:
        print(f"no recommendation, default stands: {exc}", file=sys.stderr)
        return 3
    for p in result.problems:
        print(f"note: {p}", file=sys.stderr)
    print(json.dumps(result.recommendation, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
