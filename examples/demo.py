"""Run the installed CLI before and after pinning an actual temporary Git fixture."""

import subprocess
import sys
import tempfile
from pathlib import Path

from eol_rehearsal.core import run


def commit(repo, message):
    run(repo, ["add", "--all"])
    run(
        repo,
        [
            "-c",
            "user.name=KanadeK",
            "-c",
            "user.email=121669563+KanadeK@users.noreply.github.com",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            message,
        ],
    )


def main():
    with tempfile.TemporaryDirectory(prefix="eol-demo-") as scratch:
        root = Path(scratch)
        template = root / "empty-template"
        template.mkdir()
        source = root / "source"
        source.mkdir()
        run(source, ["init", "-q", "--template=" + str(template)])
        (source / "hello.txt").write_bytes(b"First line\nSecond line\n")
        commit(source, "Uncontrolled checkout fixture")
        for pinned, expected in ((False, 1), (True, 0)):
            if pinned:
                (source / ".gitattributes").write_bytes(b"* text=auto eol=lf\n")
                commit(source, "Pin LF checkout for all profiles")
            print(f"Pinned LF = {pinned}; expected CLI exit {expected}", flush=True)
            result = subprocess.run(
                [sys.executable, "-m", "eol_rehearsal", str(source)], check=False
            )
            if result.returncode != expected:
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
