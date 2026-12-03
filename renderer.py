"""
MathJax render worker, started by the mathjaxRender plugin as a subprocess.

mini-racer (V8) deadlocks in a gevent monkey-patched process, which the CTFd
gunicorn workers are, so V8 runs here, in a plain Python process.

Protocol: one JSON request per line on stdin,
    [[tex, display], ...]
one JSON response per line on stdout, in the same order,
    [{"svg": "<svg ..."} | {"error": "message"}, ...]
"""

import json
import os
import sys

from py_mini_racer import MiniRacer

BUNDLE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "server", "mathjax.js"
)


def main():
    engine = MiniRacer()
    with open(BUNDLE, encoding="utf-8") as f:
        engine.eval(f.read())

    for line in sys.stdin:
        try:
            jobs = json.loads(line)
        except ValueError as e:
            jobs, response = [], [{"error": f"bad request: {e}"}]
        else:
            response = []
        for tex, display in jobs:
            try:
                response.append({"svg": engine.call("renderTeX", tex, bool(display))})
            except Exception as e:  # report, keep serving
                response.append({"error": str(e)})
        sys.stdout.write(json.dumps(response) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
