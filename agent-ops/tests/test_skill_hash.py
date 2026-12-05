import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import skill_hash  # noqa: E402


def make_skill(root: Path, files: dict[str, bytes]) -> Path:
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return root


class PublishedVectors(unittest.TestCase):
    """The three test vectors published in the vercel-labs/skills README."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "skill"
        self.root.mkdir()
        self.addCleanup(self.tmp.cleanup)

    def test_empty_folder(self) -> None:
        self.assertEqual(
            skill_hash.compute_hash(self.root),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        )

    def test_single_file(self) -> None:
        make_skill(self.root, {"SKILL.md": b"# hi\n"})
        self.assertEqual(
            skill_hash.compute_hash(self.root),
            "93c36952d8843b33e68ae970ebabcc03e1687c9bb0dd1ecaf357060318952f55",
        )

    def test_nested_file(self) -> None:
        make_skill(self.root, {"SKILL.md": b"a\n", "docs/b.md": b"b\n"})
        self.assertEqual(
            skill_hash.compute_hash(self.root),
            "b22c4d22aa319d2924312fa18fcbfedc88fa89c74dbd8f298c683e1caf7b7f24",
        )

    def test_nested_vector_matches_the_documented_byte_stream(self) -> None:
        stream = b"SKILL.md\x002\x00a\ndocs/b.md\x002\x00b\n"
        self.assertEqual(
            hashlib.sha256(stream).hexdigest(),
            "b22c4d22aa319d2924312fa18fcbfedc88fa89c74dbd8f298c683e1caf7b7f24",
        )


class Rules(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "skill"
        self.root.mkdir()
        self.addCleanup(self.tmp.cleanup)

    def test_crlf_text_hashes_like_lf(self) -> None:
        make_skill(self.root, {"SKILL.md": b"# hi\r\n"})
        self.assertEqual(
            skill_hash.compute_hash(self.root),
            "93c36952d8843b33e68ae970ebabcc03e1687c9bb0dd1ecaf357060318952f55",
        )

    def test_binary_files_are_not_normalised(self) -> None:
        make_skill(self.root, {"a.bin": b"\x00\r\n"})
        files = skill_hash.collect_files(self.root)
        self.assertEqual(files["a.bin"], b"\x00\r\n")

    def test_excluded_files_and_folders_do_not_change_the_hash(self) -> None:
        make_skill(self.root, {"SKILL.md": b"# hi\n"})
        baseline = skill_hash.compute_hash(self.root)
        make_skill(
            self.root,
            {
                "metadata.json": b"{}",
                "sub/metadata.json": b"{}",
                ".git/HEAD": b"ref",
                "__pycache__/x.pyc": b"\x00",
                "__pypackages__/y": b"y",
            },
        )
        self.assertEqual(skill_hash.compute_hash(self.root), baseline)

    def test_any_content_change_changes_the_hash(self) -> None:
        make_skill(self.root, {"SKILL.md": b"# hi\n"})
        before = skill_hash.compute_hash(self.root)
        make_skill(self.root, {"scripts/run.sh": b"echo hi\n"})
        self.assertNotEqual(skill_hash.compute_hash(self.root), before)

    def test_paths_sort_by_utf8_bytes(self) -> None:
        files = {"b.md": b"1", "B.md": b"2", "a/z.md": b"3", "é.md": b"4"}
        expected = hashlib.sha256()
        for rel in sorted(files, key=lambda p: p.encode("utf-8")):
            expected.update(rel.encode() + b"\x00" + str(len(files[rel])).encode() + b"\x00")
            expected.update(files[rel])
        self.assertEqual(skill_hash.hash_files(files), expected.hexdigest())
        self.assertEqual(sorted(files, key=lambda p: p.encode("utf-8"))[0], "B.md")

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unavailable")
    def test_symlinks(self) -> None:
        make_skill(self.root, {"SKILL.md": b"# hi\n", "real/doc.md": b"doc\n"})
        outside = Path(self.tmp.name) / "outside.md"
        outside.write_bytes(b"secret\n")
        os.symlink(self.root / "real", self.root / "alias")
        os.symlink(outside, self.root / "leak.md")
        os.symlink(self.root / "missing", self.root / "broken.md")
        os.symlink(self.root, self.root / "loop")
        files = skill_hash.collect_files(self.root)
        self.assertEqual(sorted(files), ["SKILL.md", "alias/doc.md", "real/doc.md"])

    def test_cli_reports_missing_folder(self) -> None:
        self.assertEqual(skill_hash.main(["skill_hash.py", str(self.root / "nope")]), 1)
        self.assertEqual(skill_hash.main(["skill_hash.py"]), 2)


if __name__ == "__main__":
    unittest.main()
