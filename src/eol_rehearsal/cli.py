import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .core import DEFAULT_BYTES, PROFILES, GitError, InputError, rehearse


def main(argv=None):
    parser = argparse.ArgumentParser(description="Rehearse native Git checkout and renormalization")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("repo", nargs="?", type=Path, default=Path("."))
    parser.add_argument(
        "--ref", default="HEAD", help="Committed ref; dirty files are not inspected"
    )
    parser.add_argument(
        "--profiles", default=",".join(PROFILES), help="Comma-separated profile names"
    )
    parser.add_argument(
        "--fail-on", choices=("any", "roundtrip", "variance", "none"), default="any"
    )
    parser.add_argument("--max-files", type=int, default=2000)
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_BYTES)
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        result = rehearse(
            args.repo,
            ref=args.ref,
            profiles=args.profiles.split(","),
            max_files=args.max_files,
            max_bytes=args.max_bytes,
            fail_on=args.fail_on,
        )
    except (InputError, GitError, OSError) as exc:
        message = (
            str(exc) if isinstance(exc, (InputError, GitError)) else "Filesystem operation failed"
        )
        print("Input/tool error: " + message, file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=True))
    else:
        for profile in result["profiles"]:
            print(
                f"Profile {profile['id']}: " + ("PASS" if profile["passed"] else profile["issue"])
            )
        for row in result["files"]:
            if row["variance"] or row["roundtrip_changed"]:
                print(
                    f"{json.dumps(row['path'], ensure_ascii=True)}: "
                    f"variance={row['variance']}, roundtrip_changed={row['roundtrip_changed']}"
                )
        print(json.dumps(result["summary"], sort_keys=True))
        print("Gate: " + ("PASS" if result["passed"] else "FAIL"))
    return 0 if result["passed"] else 1
