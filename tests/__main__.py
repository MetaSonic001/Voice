"""The test runner (ADR 0039). Run from the repository root with the brain's Python:

    python -m tests list                                  every suite, what it costs
    python -m tests run unit                              one suite; results on the Testing page and in brain/data/testruns
    python -m tests run conversation --set pack=regression --set mode=replay
    python -m tests run voice-engine --set calls=C01,C05 --set repeat=1      (live: real Bedrock and Sarvam)
    python -m tests worker                                run what the Testing page queues (TEST_RUNNER=queue)
    python -m tests catalogue                             refresh the list of every test the page shows

The plain commands still work: `python -m pytest tests/unit`, `python -m pytest tests` (every pytest suite).
"""

import argparse
import sys

from tests.kit import catalogue, runner, suites


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m tests")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("suite")
    r.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="a suite option (tests/suites.yaml)")
    r.add_argument("--run-id", default=None)
    sub.add_parser("worker")
    sub.add_parser("catalogue")
    a = p.parse_args()
    if a.cmd == "list":
        for s in suites.load():
            print(f"{s['id']:14} {s['cost']:7} {s['title']}: {s['what']}")
        return 0
    if a.cmd == "catalogue":
        path = catalogue.build()
        print(f"catalogue: {path}")
        return 0
    if a.cmd == "worker":
        try:
            runner.worker()
        except KeyboardInterrupt:
            pass
        return 0
    params = dict(x.split("=", 1) for x in a.set)
    result = runner.run(a.suite, params, run_id=a.run_id)
    print(f"\n{result.get('status')}: {result.get('summary')} -> brain/data/testruns/{result.get('id')}")
    return 0 if result.get("status") == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
