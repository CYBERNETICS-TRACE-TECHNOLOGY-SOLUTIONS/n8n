import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT / "scripts"))

import validate_skills  # noqa: E402


class SkillCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def skill(self, dir_name: str, frontmatter: str, body: str = "# Body\n") -> Path:
        folder = self.root / dir_name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\n{frontmatter}\n---\n{body}", encoding="utf-8")
        return folder

    def errors(self, dir_name: str, frontmatter: str, body: str = "# Body\n") -> list[str]:
        return validate_skills.validate_skill(self.skill(dir_name, frontmatter, body)).errors


class SpecExamples(SkillCase):
    """Valid and invalid examples taken from agentskills.io/specification."""

    def test_valid_names(self) -> None:
        for name in ("pdf-processing", "data-analysis", "code-review", "a", "x1-y2"):
            with self.subTest(name=name):
                self.assertEqual(self.errors(name, f"name: {name}\ndescription: Does a thing."), [])

    def test_invalid_names(self) -> None:
        for name in ("PDF-Processing", "-pdf", "pdf-", "pdf--processing", "pdf_processing", "n8n:x"):
            with self.subTest(name=name):
                folder = self.root / f"case-{abs(hash(name))}"
                folder.mkdir()
                (folder / "SKILL.md").write_text(
                    f'---\nname: "{name}"\ndescription: Does a thing.\n---\n', encoding="utf-8"
                )
                errors = validate_skills.validate_skill(folder).errors
                self.assertTrue(any("must use only" in e for e in errors), errors)

    def test_full_example_with_optional_fields(self) -> None:
        frontmatter = (
            "name: pdf-processing\n"
            "description: Extract PDF text, fill forms, merge files. Use when handling PDFs.\n"
            "license: Apache-2.0\n"
            "compatibility: Requires Python 3.14+ and uv\n"
            "metadata:\n  author: example-org\n  version: \"1.0\"\n"
            "allowed-tools: Bash(git:*) Bash(jq:*) Read"
        )
        result = validate_skills.validate_skill(self.skill("pdf-processing", frontmatter))
        self.assertEqual(result.errors, [])
        self.assertEqual(result.warnings, [])


class Limits(SkillCase):
    def test_name_must_match_directory(self) -> None:
        errors = self.errors("other-dir", "name: my-skill\ndescription: Does a thing.")
        self.assertTrue(any("must match the directory name" in e for e in errors), errors)

    def test_name_length_boundary(self) -> None:
        ok, long = "a" * 64, "a" * 65
        self.assertEqual(self.errors(ok, f"name: {ok}\ndescription: d"), [])
        self.assertTrue(any("limit is 64" in e for e in self.errors(long, f"name: {long}\ndescription: d")))

    def test_description_length_boundary(self) -> None:
        self.assertEqual(self.errors("ok-desc", f"name: ok-desc\ndescription: {'d' * 1024}"), [])
        errors = self.errors("long-desc", f"name: long-desc\ndescription: {'d' * 1025}")
        self.assertTrue(any("limit is 1024" in e for e in errors), errors)

    def test_required_fields(self) -> None:
        self.assertIn("missing required field: name", self.errors("no-name", "description: d"))
        self.assertIn("missing required field: description", self.errors("no-desc", "name: no-desc"))
        self.assertIn(
            "missing required field: description",
            self.errors("blank-desc", 'name: blank-desc\ndescription: "   "'),
        )

    def test_compatibility_limit(self) -> None:
        errors = self.errors("compat", f"name: compat\ndescription: d\ncompatibility: {'c' * 501}")
        self.assertTrue(any("limit is 500" in e for e in errors), errors)

    def test_metadata_must_be_a_mapping_and_non_string_values_warn(self) -> None:
        folder = self.skill("meta", "name: meta\ndescription: d\nmetadata:\n  count: 3")
        result = validate_skills.validate_skill(folder)
        self.assertEqual(result.errors, [])
        self.assertEqual(result.warnings, ["metadata.count is not a string"])
        errors = self.errors("meta2", "name: meta2\ndescription: d\nmetadata: flat")
        self.assertIn("metadata must be a mapping", errors)

    def test_names_in_other_scripts_follow_the_reference_validator(self) -> None:
        self.assertEqual(self.errors("技能", "name: 技能\ndescription: d"), [])
        self.assertEqual(self.errors("café-notes", "name: café-notes\ndescription: d"), [])

    def test_extension_fields_and_long_bodies_are_warnings(self) -> None:
        folder = self.skill(
            "ext", "name: ext\ndescription: d\nargument-hint: <file>", "line\n" * 501
        )
        result = validate_skills.validate_skill(folder)
        self.assertEqual(result.errors, [])
        self.assertEqual(len(result.warnings), 2)
        self.assertIn("argument-hint", result.warnings[0])
        self.assertIn("501 lines", result.warnings[1])


class Structure(SkillCase):
    def test_missing_skill_file(self) -> None:
        (self.root / "empty").mkdir()
        self.assertEqual(validate_skills.validate_skill(self.root / "empty").errors, ["SKILL.md not found"])

    def test_missing_or_unclosed_frontmatter(self) -> None:
        for text, expected in (("# no frontmatter\n", "must start with"), ("---\nname: x\n", "not closed")):
            with self.subTest(text=text):
                folder = self.root / f"bad-{len(text)}"
                folder.mkdir()
                (folder / "SKILL.md").write_text(text, encoding="utf-8")
                errors = validate_skills.validate_skill(folder).errors
                self.assertTrue(any(expected in e for e in errors), errors)

    def test_invalid_yaml_is_an_error_not_a_crash(self) -> None:
        errors = self.errors("bad-yaml", "name: bad-yaml\ndescription: [unclosed")
        self.assertEqual(len(errors), 1)

    def test_discover_accepts_one_skill_or_a_folder_of_skills(self) -> None:
        one = self.skill("pack/one", "name: one\ndescription: d")
        self.skill("pack/two", "name: two\ndescription: d")
        (self.root / "pack" / "notes").mkdir()
        self.assertEqual(validate_skills.discover(one), [one])
        self.assertEqual([p.name for p in validate_skills.discover(self.root / "pack")], ["one", "two"])


class MinimalParser(unittest.TestCase):
    """The stdlib fallback used when PyYAML is not installed."""

    def test_scalars_block_scalars_and_nested_map(self) -> None:
        data = validate_skills.parse_frontmatter_minimal(
            'name: my-skill\n'
            'description: >-\n  Guides users through a task.\n  Use when asked.\n'
            'license: "MIT"\n'
            "# a comment\n"
            "metadata:\n  author: me\n  version: '2'\n"
            "notes: |\n  line one\n  line two\n"
        )
        self.assertEqual(data["name"], "my-skill")
        self.assertEqual(data["description"], "Guides users through a task. Use when asked.")
        self.assertEqual(data["license"], "MIT")
        self.assertEqual(data["metadata"], {"author": "me", "version": "2"})
        self.assertEqual(data["notes"], "line one\nline two")

    def test_rejects_lines_without_a_key(self) -> None:
        with self.assertRaises(validate_skills.FrontmatterError):
            validate_skills.parse_frontmatter_minimal("just some text")


class Cli(SkillCase):
    def run_cli(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = validate_skills.main(list(args))
        return code, out.getvalue()

    def test_exit_codes_and_json(self) -> None:
        good = self.skill("good", "name: good\ndescription: d")
        bad = self.skill("bad", "name: Bad\ndescription: d")
        self.assertEqual(self.run_cli(str(good))[0], 0)
        code, output = self.run_cli("--json", str(good), str(bad))
        self.assertEqual(code, 1)
        report = json.loads(output)
        self.assertEqual((report["checked"], report["failed"]), (2, 1))

    def test_strict_fails_on_warnings_and_empty_paths_fail(self) -> None:
        warned = self.skill("warned", "name: warned\ndescription: d\nmodel: x")
        self.assertEqual(self.run_cli(str(warned))[0], 0)
        self.assertEqual(self.run_cli("--strict", str(warned))[0], 1)
        (self.root / "nothing").mkdir()
        self.assertEqual(self.run_cli(str(self.root / "nothing"))[0], 1)


class KitSkills(unittest.TestCase):
    """Every skill shipped by this kit must pass with no warnings."""

    def test_kit_skills_are_spec_clean(self) -> None:
        skills = validate_skills.discover(KIT / "skills")
        self.assertGreaterEqual(len(skills), 4)
        for skill in skills:
            with self.subTest(skill=skill.name):
                result = validate_skills.validate_skill(skill)
                self.assertEqual(result.errors, [])
                self.assertEqual(result.warnings, [])


if __name__ == "__main__":
    unittest.main()
