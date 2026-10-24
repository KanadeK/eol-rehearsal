# Design and independent review

Target workflow: a maintainer commits proposed attributes on a branch, inspects checkout
profiles, identifies differing bytes or noncanonical blobs, and reruns after correcting policy.

1. Resolve a local committed reference once, enumerate regular blobs and reject unsupported
   paths/modes or declared volume. Dirty worktree data is never used.
2. Read objects in one native `cat-file --batch` operation. Verify each raw blob hash.
3. Write only these original blobs in Git's documented loose-object representation into
   a new temporary object store. No source config, hooks, refs or remotes are copied.
4. Populate an isolated index and ask Git to resolve committed attributes. Refuse any
   external filter attribute before performing checkout. Ignore global/system/info attributes.
5. Run native `checkout-index`, measure resulting bytes, run native `add --renormalize`,
   and compare the new index object IDs with the original. Batch operations avoid a Git
   process per file. Repeat for selected profiles, then clean temporary state.

The loose-object framing follows the documented Git object format. No GPL implementation
source, tutorial code or competitor code was copied. Git is invoked as a separate executable.
No third-party Python runtime dependencies are used.

Review found that native Git can return status zero while printing encoding conversion
errors. The runner now rejects diagnostics from attribute, checkout and clean operations;
a dedicated regression test and invalid-codec fixture exercise this case. Native UTF-16LE
byte hashes are tested against independently encoded expected bytes. Root attributes themselves
must be considered when testing profile invariance; the fixture now pins their line endings too.

Tests also cover packed/bare and SHA-256 repositories, nested rules, dirty-source byte
preservation, missing promisor blobs, external-filter refusal, inherited Git environment,
binary content, unsafe paths, colliding paths, selected profiles, strict exits and volume limits.

Boundary: input limits are checked around native Git operations, not inside Git's allocator.
Use a trusted local repository and updated Git. Git reads local configuration for source
plumbing, while risky hooks, fsmonitor, lazy fetch, replacement objects and inherited Git
environment are disabled. Safe ownership checks are preserved; no safe.directory override
is used. Source files and private diagnostics are never emitted in reports.

The missing-promisor-object fixture also exposed Git's `BAD` size marker in otherwise
successful `ls-tree` output. Nondecimal sizes are now rejected as a clear input error;
no fetch is attempted and the source index remains byte-identical.
