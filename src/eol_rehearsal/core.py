"""Measure Git's own conversions without checking out the source repository."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import unicodedata
import zlib
from pathlib import Path

PROFILES = {
    "lf": {"core.autocrlf": "false", "core.eol": "lf"},
    "crlf": {"core.autocrlf": "false", "core.eol": "crlf"},
    "autocrlf": {"core.autocrlf": "true", "core.eol": "lf"},
    "input": {"core.autocrlf": "input", "core.eol": "lf"},
}
DEFAULT_BYTES = 64 * 1024 * 1024
FILE_LIMIT = 16 * 1024 * 1024


class InputError(ValueError):
    """Snapshot is unsupported or cannot be read."""


class GitError(RuntimeError):
    """Git operation failed; never echo private stderr."""


def clean_env(extra=None):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
            "LC_ALL": "C",
            "LANG": "C",
        }
    )
    if extra:
        env.update(extra)
    return env


def run(repo, args, *, data=None, config=None, extra=None, limit=16 * 1024 * 1024):
    executable = shutil.which("git")
    if executable is None:
        raise GitError("git_unavailable")
    defaults = {
        "core.fsmonitor": "false",
        "core.hooksPath": os.devnull,
        "core.attributesFile": os.devnull,
        "core.excludesFile": os.devnull,
        "core.autocrlf": "false",
        "core.eol": "lf",
        "core.safecrlf": "false",
        "gc.auto": "0",
        "maintenance.auto": "false",
        "core.symlinks": "false",
        "core.protectNTFS": "true",
        "core.protectHFS": "true",
    }
    defaults.update(config or {})
    command = [executable, "--no-pager", "--no-optional-locks"]
    for key, value in defaults.items():
        command += ["-c", key + "=" + value]
    command += ["-C", str(repo), *args]
    try:
        result = subprocess.run(
            command, input=data, capture_output=True, env=clean_env(extra), timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError("git_transport_or_timeout") from exc
    if result.returncode:
        raise GitError("git_operation_failed")
    if result.stderr and args[0] in ("check-attr", "checkout-index", "add"):
        # Git can emit conversion errors while returning zero. A diagnostic
        # makes this measurement incomplete; never pass it as verified output.
        raise GitError("git_conversion_diagnostic")
    if len(result.stdout) > limit:
        raise GitError("git_output_limit")
    return result.stdout


def stats(data: bytes) -> dict:
    crlf = data.count(b"\r\n")
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "crlf_pairs": crlf,
        "lf_without_cr": data.count(b"\n") - crlf,
        "cr_without_lf": data.count(b"\r") - crlf,
        "nul_bytes": data.count(b"\0"),
    }


def safe_path(raw: bytes) -> str:
    try:
        path = raw.decode("utf-8")
    except UnicodeError as exc:
        raise InputError("Snapshot paths must be UTF-8") from exc
    parts = path.split("/")
    if len(raw) > 4096 or any(
        part in ("", ".", "..")
        or part.casefold() == ".git"
        or part.endswith((".", " "))
        or ":" in part
        or "\\" in part
        or any(ord(c) < 32 for c in part)
        for part in parts
    ):
        raise InputError("Snapshot contains an unsupported or unsafe pathname")
    return path


def snapshot(repo: Path, ref: str, max_files: int, max_bytes: int):
    if (
        type(max_files) is not int
        or not 1 <= max_files <= 20000
        or type(max_bytes) is not int
        or not 1 <= max_bytes <= 256 * 1024 * 1024
    ):
        raise InputError("Limits: 1–20000 files and 1–268435456 total blob bytes")
    if not isinstance(ref, str) or not ref or len(ref) > 512 or any(ord(c) < 32 for c in ref):
        raise InputError("Invalid committed reference")
    try:
        commit = run(repo, ["rev-parse", "--verify", "--end-of-options", ref + "^{commit}"]).strip()
        object_format = run(repo, ["rev-parse", "--show-object-format"]).strip().decode("ascii")
        if object_format not in ("sha1", "sha256"):
            raise InputError("Unsupported Git object format")
        listing = run(repo, ["ls-tree", "-r", "-z", "-l", "--full-tree", commit.decode()])
    except GitError as exc:
        raise InputError("Cannot read local committed snapshot (Git 2.43+ required)") from exc
    entries = []
    total = 0
    for record in listing.split(b"\0"):
        if not record:
            continue
        metadata, raw_path = record.split(b"\t", 1)
        mode, kind, oid, raw_size = metadata.split()
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            raise InputError(
                "Only regular committed files are supported; no symlinks or submodules"
            )
        if not raw_size.isdigit():
            # ls-tree prints BAD for a missing promised blob, even with exit 0.
            raise InputError(
                "Snapshot blob is unavailable locally; missing objects are not fetched"
            )
        size = int(raw_size)
        total += size
        entries.append(
            {"mode": mode.decode(), "oid": oid.decode(), "path": safe_path(raw_path), "size": size}
        )
        if len(entries) > max_files or total > max_bytes or size > FILE_LIMIT:
            raise InputError("Snapshot exceeds file-count, total-byte or 16 MiB per-blob limit")
    if not entries:
        raise InputError("Committed snapshot has no regular files")
    portable_keys = [unicodedata.normalize("NFC", e["path"]).casefold() for e in entries]
    key_set = set(portable_keys)
    if len(key_set) != len(portable_keys) or any(
        "/".join(key.split("/")[:i]) in key_set
        for key in portable_keys
        for i in range(1, len(key.split("/")))
    ):
        raise InputError("Case/Unicode path collision or file-directory conflict is unsupported")
    # One cat-file invocation avoids a child process per file. Immutable object ids
    # prevent dirty worktrees or moving branch names from changing the selected data.
    unique = dict.fromkeys(e["oid"] for e in entries)
    try:
        raw = run(
            repo,
            ["cat-file", "--batch"],
            data="".join(oid + "\n" for oid in unique).encode(),
            limit=max_bytes + max_files * 100,
        )
    except GitError as exc:
        raise InputError("Cannot read snapshot blobs; missing objects are not fetched") from exc
    blobs = {}
    offset = 0
    for oid in unique:
        end = raw.find(b"\n", offset)
        header = raw[offset:end].split()
        if end < offset or len(header) != 3 or header[0].decode() != oid or header[1] != b"blob":
            raise InputError("Unexpected Git object response")
        size = int(header[2])
        start = end + 1
        content = raw[start : start + size]
        if len(content) != size or raw[start + size : start + size + 1] != b"\n":
            raise InputError("Truncated Git object response")
        if (
            hashlib.new(object_format, b"blob " + str(size).encode() + b"\0" + content).hexdigest()
            != oid
        ):
            raise InputError("Git blob hash does not match its object id")
        blobs[oid] = content
        offset = start + size + 1
    if offset != len(raw):
        raise InputError("Unexpected trailing Git object data")
    return commit.decode(), object_format, entries, blobs


def init_repo(directory: Path, template: Path, object_format: str, extra=None):
    directory.mkdir()
    run(
        directory,
        ["init", "-q", "--template=" + str(template), "--object-format=" + object_format],
        extra=extra,
    )


def index_data(entries):
    return b"".join(f"{e['mode']} {e['oid']}\t{e['path']}".encode() + b"\0" for e in entries)


def rehearse(
    repo: Path, *, ref="HEAD", profiles=None, max_files=2000, max_bytes=DEFAULT_BYTES, fail_on="any"
) -> dict:
    profiles = list(PROFILES) if profiles is None else list(profiles)
    if (
        not profiles
        or len(profiles) != len(set(profiles))
        or any(p not in PROFILES for p in profiles)
        or fail_on not in ("any", "roundtrip", "variance", "none")
    ):
        raise InputError("Invalid or repeated profile, or invalid gate policy")
    commit, object_format, entries, blobs = snapshot(repo.resolve(), ref, max_files, max_bytes)
    rows = {
        e["path"]: {
            "path": e["path"],
            "blob_oid": e["oid"],
            "source": stats(blobs[e["oid"]]),
            "attributes": {},
            "profiles": {},
        }
        for e in entries
    }
    with tempfile.TemporaryDirectory(prefix="eol-rehearsal-") as scratch:
        root = Path(scratch)
        template = root / "empty-template"
        template.mkdir()
        shared = root / "snapshot"
        init_repo(shared, template, object_format)
        # Store only verified blob objects; do not clone source config, hooks, refs,
        # remotes, templates or executable filter definitions.
        for oid, content in blobs.items():
            target = shared / ".git" / "objects" / oid[:2] / oid[2:]
            target.parent.mkdir(exist_ok=True)
            header = b"blob " + str(len(content)).encode() + b"\0"
            target.write_bytes(zlib.compress(header + content))
        indexed = index_data(entries)
        run(shared, ["update-index", "-z", "--index-info"], data=indexed)
        attrs = run(
            shared,
            [
                "check-attr",
                "--cached",
                "-z",
                "--stdin",
                "text",
                "eol",
                "working-tree-encoding",
                "filter",
                "ident",
            ],
            data=b"".join(e["path"].encode() + b"\0" for e in entries),
        ).split(b"\0")
        for i in range(0, len(attrs) - 1, 3):
            path, attribute, value = (
                v.decode("utf-8", errors="backslashreplace") for v in attrs[i : i + 3]
            )
            rows[path]["attributes"][attribute] = value
            if attribute == "filter" and value not in ("unspecified", "unset"):
                raise InputError(
                    "External filter attributes are unsupported; no filter will be executed"
                )
        profile_reports = []
        for profile in profiles:
            directory = root / profile
            extra = {"GIT_ALTERNATE_OBJECT_DIRECTORIES": str(shared / ".git" / "objects")}
            config = PROFILES[profile]
            try:
                init_repo(directory, template, object_format, extra)
                run(
                    directory,
                    ["update-index", "-z", "--index-info"],
                    data=indexed,
                    extra=extra,
                    config=config,
                )
                run(directory, ["checkout-index", "--all", "--force"], config=config, extra=extra)
                for entry in entries:
                    with (directory / Path(entry["path"])).open("rb") as stream:
                        transformed = stream.read(FILE_LIMIT * 8 + 1)
                    if len(transformed) > FILE_LIMIT * 8:
                        raise GitError("converted_file_limit")
                    rows[entry["path"]]["profiles"][profile] = stats(transformed)
                # Native Git performs clean/encoding conversion on the isolated index.
                run(directory, ["add", "--renormalize", "--all"], config=config, extra=extra)
                staged = run(directory, ["ls-files", "--stage", "-z"], config=config, extra=extra)
                for record in staged.split(b"\0"):
                    if not record:
                        continue
                    meta, path = record.split(b"\t", 1)
                    _, oid, _ = meta.split()
                    row = rows[path.decode()]
                    row["profiles"][profile]["renormalized_oid"] = oid.decode()
                    row["profiles"][profile]["roundtrip_changed"] = oid.decode() != row["blob_oid"]
                profile_reports.append({"id": profile, "passed": True, "issue": None})
            except (GitError, OSError) as exc:
                issue = str(exc) if isinstance(exc, GitError) else "filesystem_error"
                profile_reports.append({"id": profile, "passed": False, "issue": issue})
    for row in rows.values():
        row["variance"] = len({p["sha256"] for p in row["profiles"].values()}) > 1
        row["roundtrip_changed"] = any(
            p.get("roundtrip_changed", False) for p in row["profiles"].values()
        )
    summary = {
        "files": len(rows),
        "variance_files": sum(r["variance"] for r in rows.values()),
        "roundtrip_changed_files": sum(r["roundtrip_changed"] for r in rows.values()),
        "failed_profiles": sum(not p["passed"] for p in profile_reports),
    }
    passed = not summary["failed_profiles"]
    if fail_on in ("any", "roundtrip") and summary["roundtrip_changed_files"]:
        passed = False
    if fail_on in ("any", "variance") and summary["variance_files"]:
        passed = False
    return {
        "schema_version": 1,
        "tool_version": "0.1.0",
        "commit": commit,
        "object_format": object_format,
        "git_version": run(repo, ["--version"]).decode().strip(),
        "fail_on": fail_on,
        "passed": passed,
        "summary": summary,
        "profiles": profile_reports,
        "files": list(rows.values()),
    }
