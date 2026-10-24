import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from eol_rehearsal.cli import main
from eol_rehearsal.core import GitError, InputError, rehearse, run, safe_path, stats


def make_repo(root, files, *, object_format="sha1", modes=None):
    root.mkdir()
    template = root.parent / ("empty-" + root.name)
    template.mkdir()
    run(root, ["init", "-q", "--template=" + str(template), "--object-format=" + object_format])
    records = []
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(content)
        oid = run(root, ["hash-object", "-w", "--no-filters", "--stdin"], data=content).strip()
        mode = (modes or {}).get(name, "100644")
        records.append(mode.encode() + b" " + oid + b"\t" + name.encode() + b"\0")
    run(root, ["update-index", "-z", "--index-info"], data=b"".join(records))
    run(
        root,
        [
            "-c",
            "user.name=KanadeK",
            "-c",
            "user.email=121669563+KanadeK@users.noreply.github.com",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "--allow-empty",
            "-qm",
            "fixture",
        ],
    )
    return root


class NativeGitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def fixture(self, files=None, **kwargs):
        return make_repo(
            self.root / "source", files if files is not None else {"a.txt": b"a\nb\n"}, **kwargs
        )

    def file(self, result, name):
        return next(f for f in result["files"] if f["path"] == name)

    def test_uncontrolled_checkout_variance_measured_with_real_git(self):
        source = self.fixture()
        result = rehearse(source)
        row = self.file(result, "a.txt")
        self.assertFalse(result["passed"])
        self.assertEqual(row["profiles"]["lf"]["crlf_pairs"], 0)
        self.assertEqual(row["profiles"]["autocrlf"]["crlf_pairs"], 2)
        self.assertTrue(row["variance"])
        self.assertFalse(row["roundtrip_changed"])

    def test_pinned_lf_is_identical_across_profiles(self):
        source = self.fixture({".gitattributes": b"* text=auto eol=lf\n", "a.txt": b"a\nb\n"})
        result = rehearse(source)
        self.assertTrue(result["passed"])
        self.assertEqual(result["summary"]["variance_files"], 0)

    def test_pinned_crlf_keeps_the_same_checkout_bytes(self):
        source = self.fixture({".gitattributes": b"*.bat text eol=crlf\n", "run.bat": b"echo hi\n"})
        result = rehearse(source)
        row = self.file(result, "run.bat")
        self.assertFalse(row["variance"])
        self.assertTrue(all(v["crlf_pairs"] == 1 for v in row["profiles"].values()))
        self.assertFalse(row["roundtrip_changed"])

    def test_nested_attributes_are_read_from_snapshot(self):
        source = self.fixture(
            {
                ".gitattributes": b"* text eol=lf\n",
                "nested/.gitattributes": b"*.txt eol=crlf\n",
                "nested/a.txt": b"a\n",
            }
        )
        result = rehearse(source)
        row = self.file(result, "nested/a.txt")
        self.assertEqual(row["attributes"]["eol"], "crlf")
        self.assertTrue(all(v["crlf_pairs"] == 1 for v in row["profiles"].values()))

    def test_noncanonical_committed_crlf_is_detected_by_renormalization(self):
        source = self.fixture({".gitattributes": b"*.txt text\n", "a.txt": b"a\r\nb\r\n"})
        result = rehearse(source, fail_on="roundtrip")
        self.assertFalse(result["passed"])
        self.assertTrue(self.file(result, "a.txt")["roundtrip_changed"])

    def test_binary_is_preserved(self):
        content = b"\x00\x01\r\n\xff"
        source = self.fixture({"blob.bin": content})
        result = rehearse(source)
        row = self.file(result, "blob.bin")
        self.assertTrue(result["passed"])
        self.assertTrue(
            all(
                v["sha256"] == hashlib.sha256(content).hexdigest() for v in row["profiles"].values()
            )
        )

    def test_explicit_binary_overrides_text_rule(self):
        source = self.fixture(
            {".gitattributes": b"* text eol=lf\n*.bin -text\n", "blob.bin": b"x\r\ny\n"}
        )
        result = rehearse(source)
        self.assertFalse(self.file(result, "blob.bin")["roundtrip_changed"])

    def test_utf16_working_tree_encoding_uses_native_git(self):
        source = self.fixture(
            {
                ".gitattributes": b"* text=auto eol=lf\n*.ps1 text working-tree-encoding=UTF-16LE eol=crlf\n",
                "a.ps1": 'Write-Output "中文"\n'.encode(),
            }
        )
        result = rehearse(source)
        row = self.file(result, "a.ps1")
        self.assertTrue(result["passed"])
        converted = 'Write-Output "中文"\r\n'.encode("utf-16-le")
        self.assertTrue(
            all(
                v["sha256"] == hashlib.sha256(converted).hexdigest()
                for v in row["profiles"].values()
            )
        )

    def test_bad_encoding_fails_profiles_instead_of_passing(self):
        source = self.fixture(
            {".gitattributes": b"*.txt working-tree-encoding=NOT-A-CODEC\n", "a.txt": b"x\n"}
        )
        result = rehearse(source)
        self.assertFalse(result["passed"])
        self.assertEqual(result["summary"]["failed_profiles"], 4)

    def test_source_worktree_index_and_config_unchanged_even_when_dirty(self):
        source = self.fixture({".gitattributes": b"* text eol=lf\n", "a.txt": b"committed\n"})
        (source / ".gitattributes").write_text("* filter=untrusted\n")
        (source / "a.txt").write_bytes(b"private uncommitted contents")
        paths = [
            source / ".git" / "index",
            source / ".git" / "config",
            source / ".gitattributes",
            source / "a.txt",
        ]
        before = {p: p.read_bytes() for p in paths}
        result = rehearse(source)
        self.assertTrue(result["passed"])
        self.assertNotIn("private uncommitted", json.dumps(result))
        self.assertEqual(before, {p: p.read_bytes() for p in paths})
        self.assertFalse((source / ".git" / "index.lock").exists())

    def test_filter_refused_before_execution(self):
        source = self.fixture({".gitattributes": b"*.txt filter=evil\n", "a.txt": b"x\n"})
        marker = self.root / "must-not-exist"
        run(source, ["config", "filter.evil.smudge", "touch " + str(marker)])
        run(source, ["config", "filter.evil.required", "true"])
        with self.assertRaises(InputError):
            rehearse(source)
        self.assertFalse(marker.exists())

    def test_inherited_git_environment_and_global_attributes_are_not_used(self):
        source = self.fixture({".gitattributes": b"* text eol=lf\n", "a.txt": b"x\n"})
        with patch.dict(
            os.environ,
            {
                "GIT_DIR": str(self.root / "absent"),
                "GIT_INDEX_FILE": str(self.root / "do-not-create"),
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "core.autocrlf",
                "GIT_CONFIG_VALUE_0": "true",
            },
        ):
            self.assertTrue(rehearse(source)["passed"])
        self.assertFalse((self.root / "do-not-create").exists())

    def test_source_info_attributes_do_not_leak_into_snapshot(self):
        source = self.fixture({".gitattributes": b"* text eol=lf\n", "a.txt": b"x\n"})
        info = source / ".git" / "info"
        info.mkdir(exist_ok=True)
        (info / "attributes").write_text("* filter=evil\n")
        self.assertTrue(rehearse(source)["passed"])

    def test_missing_promisor_blob_is_not_fetched(self):
        source = self.fixture({"a.txt": b"local-only fixture\n"})
        oid = run(source, ["rev-parse", "HEAD:a.txt"]).strip().decode()
        obj = source / ".git" / "objects" / oid[:2] / oid[2:]
        self.assertTrue(obj.resolve().is_relative_to((source / ".git" / "objects").resolve()))
        obj.chmod(0o600)  # Git marks loose objects read-only on Windows.
        obj.unlink()
        run(source, ["config", "remote.origin.url", str(self.root / "absent-upstream")])
        run(source, ["config", "remote.origin.promisor", "true"])
        original_index = (source / ".git" / "index").read_bytes()
        with self.assertRaises(InputError):
            rehearse(source)
        self.assertEqual((source / ".git" / "index").read_bytes(), original_index)
        self.assertFalse((source / ".git" / "FETCH_HEAD").exists())

    def test_sha256_object_repository(self):
        source = self.fixture(
            {".gitattributes": b"* text eol=lf\n", "a.txt": b"x\n"}, object_format="sha256"
        )
        result = rehearse(source)
        self.assertTrue(result["passed"])
        self.assertEqual(result["object_format"], "sha256")
        self.assertEqual(len(result["commit"]), 64)

    def test_bare_and_packed_repositories(self):
        source = self.fixture({".gitattributes": b"* text eol=lf\n", "a.txt": b"x\n"})
        run(source, ["repack", "-ad"])
        bare = self.root / "bare.git"
        run(source, ["clone", "--bare", "--no-hardlinks", str(source), str(bare)])
        self.assertTrue(rehearse(bare)["passed"])

    def test_space_unicode_and_dash_paths(self):
        source = self.fixture(
            {".gitattributes": b"* text eol=lf\n", "-option.txt": b"x\n", "目录/a b.txt": b"x\n"}
        )
        result = rehearse(source)
        self.assertTrue(result["passed"])
        self.assertEqual(
            {r["path"] for r in result["files"]}, {".gitattributes", "-option.txt", "目录/a b.txt"}
        )

    def test_case_collision_rejected_without_checkout(self):
        source = self.fixture({"A.txt": b"upper", "a.txt": b"lower"})
        with self.assertRaises(InputError):
            rehearse(source)

    def test_symlink_mode_is_rejected_without_creating_a_symlink(self):
        source = self.fixture({"link": b"../../outside"}, modes={"link": "120000"})
        with self.assertRaises(InputError):
            rehearse(source)

    def test_empty_snapshot_is_rejected(self):
        with self.assertRaises(InputError):
            rehearse(self.fixture({}))

    def test_file_and_byte_limits(self):
        source = self.fixture({"a.txt": b"12345", "b.txt": b"12345"})
        for kwargs in ({"max_files": 1}, {"max_bytes": 9}, {"max_files": 0}, {"max_bytes": 0}):
            with self.subTest(kwargs=kwargs), self.assertRaises(InputError):
                rehearse(source, **kwargs)
        with patch("eol_rehearsal.core.FILE_LIMIT", 4), self.assertRaises(InputError):
            rehearse(source)

    def test_refs_and_profile_validation(self):
        source = self.fixture()
        for kwargs in (
            {"ref": "--help"},
            {"ref": "absent"},
            {"profiles": []},
            {"profiles": ["lf", "lf"]},
            {"profiles": ["unknown"]},
            {"fail_on": "typo"},
        ):
            with self.assertRaises(InputError):
                rehearse(source, **kwargs)

    def test_gate_policy_can_allow_legitimate_profile_variance(self):
        source = self.fixture()
        self.assertTrue(rehearse(source, fail_on="roundtrip")["passed"])
        self.assertTrue(rehearse(source, fail_on="none")["passed"])
        self.assertFalse(rehearse(source, fail_on="variance")["passed"])

    def test_only_selected_profiles_are_run(self):
        result = rehearse(self.fixture(), profiles=["lf", "input"])
        self.assertTrue(result["passed"])
        self.assertEqual([p["id"] for p in result["profiles"]], ["lf", "input"])

    def test_cli_json_and_exit_codes(self):
        source = self.fixture()
        for gate, expected in (("any", 1), ("roundtrip", 0)):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = main([str(source), "--fail-on", gate, "--format", "json"])
            self.assertEqual(code, expected)
            self.assertEqual(json.loads(output.getvalue())["passed"], expected == 0)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main([str(source), "--ref", "absent"]), 2)


class UtilityTests(unittest.TestCase):
    def test_zero_exit_with_conversion_diagnostic_is_not_success(self):
        result = SimpleNamespace(returncode=0, stdout=b"", stderr=b"error: encoding failed\n")
        with patch("subprocess.run", return_value=result), self.assertRaises(GitError):
            run(Path("."), ["checkout-index", "--all"])

    def test_unsafe_paths(self):
        for raw in (
            b"/absolute",
            b"../escape",
            b"a/../b",
            b"C:/escape",
            b".git/config",
            b"a/.GIT/hooks",
            b"a\\b",
            b"a//b",
            b"a.",
            b"a ",
            b"\xff",
            b"a\n",
        ):
            with self.subTest(raw=raw), self.assertRaises(InputError):
                safe_path(raw)

    def test_stats_are_byte_patterns(self):
        result = stats(b"a\r\nb\nc\rd\0")
        self.assertEqual(
            (
                result["crlf_pairs"],
                result["lf_without_cr"],
                result["cr_without_lf"],
                result["nul_bytes"],
            ),
            (1, 1, 1, 1),
        )

    def test_missing_git(self):
        with patch("shutil.which", return_value=None), self.assertRaises(GitError):
            run(Path("."), ["--version"])


if __name__ == "__main__":
    unittest.main()
