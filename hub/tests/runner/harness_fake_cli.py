"""A fake local CLI harness for h17 tests. It never calls a model or the network.

Run it as `[sys.executable, this_file, --record <dir>, ...]`. It appends one JSON record
to `<dir>/runs.jsonl` with argv, cwd, the environment variable NAMES (never values),
stdin, the files named by `--mcp-config` and `--system-prompt-file`, and start and end
times. Options: `--sleep S`, `--exit N`, `--print TEXT` (stdout), `--usage TEXT`
(stdout, a harness usage result), `--noise TEXT` (stdout and stderr),
`--grandchild PIDFILE` (start a sleeping child first), `--grandchild-sleep S`
(override its sleep), `--stdout-chunks N` (write N blocks of 64 KiB before usage).
Unknown arguments are recorded and ignored.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path


def option(argv: list[str], name: str) -> str | None:
    if name in argv:
        index = argv.index(name)
        if index + 1 < len(argv):
            return argv[index + 1]
    return None


def read(path: str | None) -> str | None:
    if path is None:
        return None
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return None


def main() -> int:
    argv = sys.argv[1:]
    record_dir = Path(option(argv, "--record") or ".")
    started = time.time()
    stdin = sys.stdin.read()
    grandchild = option(argv, "--grandchild")
    if grandchild is not None:
        duration = option(argv, "--grandchild-sleep") or "120"
        child = subprocess.Popen(
            [sys.executable, "-c", "import sys, time; time.sleep(float(sys.argv[1]))", duration]
        )
        Path(grandchild).write_text(str(child.pid), encoding="utf-8")
    record = {
        "argv": argv,
        "cwd": os.getcwd(),
        "cwd_listing": sorted(os.listdir(".")),
        "env_names": sorted(os.environ),
        "stdin": stdin,
        "mcp_config": read(option(argv, "--mcp-config")),
        "system_prompt": read(option(argv, "--system-prompt-file")),
        "started": started,
    }
    with (record_dir / "runs.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record) + "\n")
    noise = option(argv, "--noise")
    if noise is not None:
        print(noise, flush=True)
        print(noise, file=sys.stderr, flush=True)
    sleep = option(argv, "--sleep")
    if sleep is not None:
        time.sleep(float(sleep))
    printed = option(argv, "--print")
    if printed is not None:
        sys.stdout.write(printed)
        sys.stdout.flush()
    chunks = int(option(argv, "--stdout-chunks") or 0)
    for _ in range(chunks):
        sys.stdout.buffer.write(b"x" * (64 * 1024))
    sys.stdout.buffer.flush()
    usage = option(argv, "--usage")
    if usage is not None:
        sys.stdout.write(usage)
        sys.stdout.flush()
    with (record_dir / "ends.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"started": started, "ended": time.time()}) + "\n")
    return int(option(argv, "--exit") or 0)


if __name__ == "__main__":
    raise SystemExit(main())
