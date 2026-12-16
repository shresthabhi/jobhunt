"""`python -m jobhunt.matching --run <id>`: run one queued match run.

Logs go to stdout/stderr; the launcher sends them to `data/logs/match-<id>.log`.
Exit codes: 0 ok, 0 when the run was not queued (left alone), 1 failed, 143 stopped by
SIGTERM (the run is marked failed on the way out).
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys

from jobhunt.matching import run


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m jobhunt.matching")
    ap.add_argument("--run", type=int, required=True, metavar="RUN_ID", help="match_runs.id")
    args = ap.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # a stop request unwinds through run.execute's handler, which marks the run failed
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        run.execute(args.run)
    except run.Skipped as e:
        logging.getLogger(__name__).warning("%s", e)
        return 0
    except Exception:
        return 1  # already logged and recorded on the run
    return 0


if __name__ == "__main__":
    sys.exit(main())
