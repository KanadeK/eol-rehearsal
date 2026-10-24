# eol-rehearsal

[![CI](https://github.com/KanadeK/eol-rehearsal/actions/workflows/ci.yml/badge.svg)](https://github.com/KanadeK/eol-rehearsal/actions/workflows/ci.yml)

Measure what **native Git** checks out under four line-ending configurations, then test
what `git add --renormalize` would change. The source worktree, index and config stay untouched.
Python 3.11+, Git 2.43+, no third-party Python runtime dependencies.

[中文说明](README.zh-CN.md) · [Design and boundaries](DESIGN.md) · [Security](SECURITY.md)

## The problem it solves

You change `.gitattributes` and want to know whether a Windows-oriented checkout will
produce different bytes, whether a UTF-16 script will round trip, or whether existing
committed CRLF blobs need normalization. `git ls-files --eol` shows the current checkout.
This command measures a committed snapshot across explicit profiles without resetting
or staging anything in your repository.

## Install and demonstrate

```sh
git clone https://github.com/KanadeK/eol-rehearsal.git
cd eol-rehearsal
python -m venv .venv
```

```powershell
# Windows PowerShell
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe examples/demo.py
```

```sh
# macOS/Linux
.venv/bin/python -m pip install .
.venv/bin/python examples/demo.py
```

The demo creates a temporary Git fixture. Its uncontrolled LF file first fails the
variance gate; adding and committing `* text=auto eol=lf` makes the same gate pass.
These are actual Git commands and installed-CLI calls. The fixture is removed on exit.
No repository is pushed. Git must already be installed; it is not bundled.
Release wheels are available from [Releases](https://github.com/KanadeK/eol-rehearsal/releases).
This project has not been published to PyPI.

## Use it on your repository

With the venv active, or using its executable path:

```sh
eol-rehearsal /path/to/your/repository --ref HEAD
eol-rehearsal /path/to/your/repository --format json
eol-rehearsal /path/to/your/repository --profiles lf,autocrlf --fail-on roundtrip
```

On Windows, paths such as `D:\work\project` are accepted. The reference must resolve to
a commit. **Uncommitted content and uncommitted attribute changes are excluded**. Commit
the proposed attributes on your own branch first, then inspect that ref. Bare repositories
and packed objects are supported. Missing promisor objects fail without being fetched.

| Profile | `core.autocrlf` | `core.eol` |
|---|---|---|
| `lf` | `false` | `lf` |
| `crlf` | `false` | `crlf` |
| `autocrlf` | `true` | `lf` |
| `input` | `input` | `lf` |

Committed root/nested attributes take precedence according to Git. Global/system attributes,
source `.git/info/attributes`, inherited Git environment settings and external filter
definitions are excluded. A committed `filter=...` attribute causes an explicit refusal;
it is never silently treated as a faithful checkout.

The profiles vary **Git settings on the current host**. They do not emulate other operating
systems, Git versions, filesystem semantics or iconv implementations.

## Reading results

Each file includes its original blob ID, resolved attributes, raw-byte statistics and
SHA-256 for the committed blob and each measured checkout. `renormalized_oid` is the
object ID after native Git re-cleans that checkout with `git add --renormalize --all`
inside the isolated repository. It is compared with the original committed blob.

* `variance`: checkout SHA-256 differs across the selected profiles.
* `roundtrip_changed`: at least one verified re-clean changes the committed object ID.
* `failed_profiles`: Git or filesystem diagnostics prevented complete measurement.

Statistics count byte patterns, **not decoded text lines**. For example UTF-16 CR/LF
code units are interleaved with NUL bytes, so its raw `crlf_pairs` is usually zero.
Use the encoding attribute, hashes and byte counts together.

| Gate policy | Exit `1` when |
|---|---|
| `any` (default) | Variance, re-clean changes or incomplete profiles |
| `roundtrip` | Re-clean changes or incomplete profiles |
| `variance` | Checkout variance or incomplete profiles |
| `none` | A profile is incomplete; observed differences alone are allowed |

Exit `0` means the selected policy passed. Exit `2` means unsupported input or a tool error.
Legitimate platform-dependent line endings can trigger the default gate; that is an explicit
policy choice, not proof of corruption. Selecting one profile cannot establish cross-profile
equivalence. Check profile completion before interpreting individual measurements.

Git sometimes emits a conversion error **with exit code zero**. Such diagnostics cause
incomplete measurement here. Unexpected stderr from attribute, checkout or re-clean commands
is handled conservatively; private diagnostic strings are not echoed into reports.

## Resource and security boundaries

Default caps: 2,000 tracked regular files, 64 MiB total committed blob bytes, 16 MiB per
blob. `--max-files` can raise the count to 20,000; `--max-bytes` can raise the total to
256 MiB. Converted files larger than 128 MiB are rejected after Git writes them.
Git commands have a 60-second timeout. Enumeration and Git's internal allocation happen
before some limits are checked; these are volume limits, not a memory/disk/process sandbox.
Several snapshots and encoded copies may consume substantially more scratch space than
the source byte count. Use an overall CI timeout for large repositories.

Only regular files are supported. Symlinks, submodules, empty snapshots, non-UTF-8 paths,
case/NFC collisions, file/directory conflicts, colon/backslash names, trailing dot/space
names, control characters and paths over 4,096 bytes are refused. Git's NTFS/HFS protections
are enabled too. This is intentionally conservative so an incomplete snapshot cannot pass.

Use an up-to-date Git and a trusted local clone. The tool is not a sandbox for a hostile
Git executable or arbitrary `.git` configuration. It never clones, fetches, runs hooks,
executes an external clean/smudge filter or creates a commit during analysis. Verified blob
objects are copied into temporary repositories; only their indexes are modified.

Temporary files are cleaned on normal completion and handled exceptions. A process crash
or forced termination can leave `eol-rehearsal-*` directories in your OS temporary folder;
remove those specific directories if needed. They may contain your source bytes. Cleanup
does not securely erase data. Reports include relative filenames, attribute values and
hashes; they omit file contents and the absolute source path. Review before sharing.

## Alternatives and design sources

Use `git ls-files --eol` for the current index/worktree and `core.safecrlf` for Git's own
conversion checks. [gitattributes templates](https://github.com/gitattributes/gitattributes)
help author policy; [textcheck](https://github.com/F0Rextasy/textcheck) checks source-file style.
This tool adds an empirical multi-profile checkout plus re-clean rehearsal.
See [Git attributes](https://git-scm.com/docs/gitattributes),
[checkout-index](https://git-scm.com/docs/git-checkout-index) and
[add --renormalize](https://git-scm.com/docs/git-add). No Git implementation code is copied.
Git is an external GPL-2.0 tool; this original Python orchestration is MIT licensed.

## Development and removal

```sh
python -m pip install -e . ruff==0.17.2 build==1.6.1
python -m unittest discover -s tests -v
ruff check .
ruff format --check .
python -m build
python -m pip uninstall eol-rehearsal
```

Run in an activated venv. Remove the venv and clone when no longer needed. There is no
persistent configuration or automatic report output; redirected reports can be deleted.
