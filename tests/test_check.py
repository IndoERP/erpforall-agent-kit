import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from _load import ROOT
import importlib.util
import sys

spec = importlib.util.spec_from_file_location("check", ROOT / "scripts" / "check.py")
check = importlib.util.module_from_spec(spec)
sys.modules["check"] = check
spec.loader.exec_module(check)

DESC = "Demo skill for tests. Use when a test needs a valid skill file with a description."

GOOD = """---
name: erpforall-demo
description: Demo skill for tests. Use when a test needs a valid skill file with a description.
---

# Demo

Read `views.md` first.

## Sources

- docs/addon-guide/views.md
- addons/x/manifest.toml
"""


class CheckTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.src = self.root / "src"
        (self.src / "docs/addon-guide").mkdir(parents=True)
        (self.src / "docs/addon-guide/views.md").write_text("x")
        (self.src / "addons/x").mkdir(parents=True)
        (self.src / "addons/x/manifest.toml").write_text("x")
        self.skills = self.root / "skills"
        self.dir = self.skills / "erpforall-demo"
        self.dir.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, text):
        (self.dir / "SKILL.md").write_text(text)

    def errs(self, source=True):
        return check.check_skill(self.dir, self.src if source else None)

    def test_good_skill(self):
        self.write(GOOD)
        self.assertEqual(self.errs(), [])

    def test_missing_frontmatter(self):
        self.write("# Demo\n")
        self.assertIn("frontmatter", self.errs()[0])

    def test_name_must_match_directory_and_format(self):
        self.write(GOOD.replace("name: erpforall-demo", "name: Other_Name"))
        msgs = " ".join(self.errs())
        self.assertIn("does not match the directory", msgs)
        self.assertIn("lowercase", msgs)

    def test_description_length(self):
        self.write(GOOD.replace("Demo skill for tests. Use when a test needs a valid skill file with a description.", "x" * 1025))
        self.assertIn("1025 characters", " ".join(self.errs()))
        self.write(GOOD.replace("Demo skill for tests. Use when a test needs a valid skill file with a description.", "short"))
        self.assertIn("too short", " ".join(self.errs()))

    def test_sources_section_required_last_and_nonempty(self):
        self.write(GOOD.split("## Sources")[0])
        self.assertIn("## Sources", " ".join(self.errs()))
        self.write(GOOD + "\n## After\n")
        self.assertIn("last section", " ".join(self.errs()))
        self.write(GOOD.split("- docs")[0])
        self.assertIn("empty", " ".join(self.errs()))

    def test_source_paths_must_exist_when_checked(self):
        self.write(GOOD.replace("addons/x/manifest.toml", "addons/y/manifest.toml"))
        self.assertIn("does not exist", " ".join(self.errs()))
        self.assertEqual(self.errs(source=False), [])  # not verified without --source

    def test_absolute_or_escaping_sources_refused(self):
        self.write(GOOD.replace("addons/x/manifest.toml", "../outside.md"))
        self.assertIn("repo-relative", " ".join(self.errs()))

    def test_named_guide_page_must_exist(self):
        self.write(GOOD.replace("`views.md`", "`ghost.md`"))
        self.assertIn("ghost.md", " ".join(self.errs()))

    def test_hygiene(self):
        self.write(GOOD.replace("Read", "Mail me at a.person@example.org or use build.internal. Read"))
        msgs = " ".join(self.errs())
        self.assertIn("a.person@example.org", msgs)
        self.assertIn("build.internal", msgs)

    def test_main_exit_codes_and_extra_forbid(self):
        self.write(GOOD)
        forbid = self.root / "forbid.txt"
        forbid.write_text("valid skill\n")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(check.main(["--skills", str(self.skills), "--source", str(self.src)]), 0)
            self.assertEqual(check.main(["--skills", str(self.skills), "--source", str(self.src), "--forbid", str(forbid)]), 1)
            self.assertEqual(check.main(["--skills", str(self.root / "none")]), 2)
            self.assertEqual(check.main(["--skills", str(self.skills), "--source", str(self.root / "nope")]), 2)

    def test_public_source_verifies_code_paths_and_skips_internal_guides(self):
        self.write(GOOD)
        pub = self.root / "pub"
        (pub / "addons/x").mkdir(parents=True)
        (pub / "addons/x/manifest.toml").write_text('name = "X"\n')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(check.main(["--skills", str(self.skills), "--public-source", str(pub)]), 0)
            (pub / "addons/x/manifest.toml").unlink()
            self.assertEqual(check.main(["--skills", str(self.skills), "--public-source", str(pub)]), 1)

    def test_frontmatter_value_reads_like_yaml(self):
        cases = [
            ("Plain text, with a - dash, a::path and <id>.", "Plain text, with a - dash, a::path and <id>.", False),
            ('"Quoted text with #[model] and a: colon."', "Quoted text with #[model] and a: colon.", False),
            ('Ends with "quoted words"', 'Ends with "quoted words"', False),
            ("", "", False),
            ("Has a #[model] macro", None, True),
            ("Has a\t#tab comment", None, True),
            ("Use when: something", None, True),
            ("Ends with a colon:", None, True),
            ("*alias", None, True),
            ("[draft] text", None, True),
            ("- item", None, True),
            ("'single quoted'", None, True),
            ('"never closed', None, True),
            ('"has \\"escaped\\" quotes"', None, True),
            ('"C:\\path"', None, True),
        ]
        for raw, text, refused in cases:
            with self.subTest(raw=raw):
                got, problem = check.frontmatter_value(raw)
                self.assertEqual(problem is not None, refused, problem)
                if text is not None:
                    self.assertEqual(got, text)

    def test_unquoted_hash_in_description_is_refused(self):
        self.write(GOOD.replace(DESC, "Declare models with the #[model] macro. Use when a test needs a cut description."))
        msgs = " ".join(self.errs())
        self.assertIn("description contains ' #'", msgs)
        self.assertIn("double quotes", msgs)

    def test_quoted_description_with_hash_passes(self):
        self.write(GOOD.replace(DESC, '"Declare models with the #[model] macro. Use when a test needs a quoted description."'))
        self.assertEqual(self.errs(), [])

    def test_values_yaml_would_misread_are_refused(self):
        for raw in [
            "Use when: a test needs a nested mapping that YAML refuses.",
            "*Demo* skill for tests. Use when a test needs an alias YAML refuses.",
            "'Demo skill for tests. Use when a test needs single quotes.'",
            '"Demo skill for tests. Use when a test needs a quote that never closes.',
            '"Demo skill with a \\"quoted\\" word. Use when a test needs escapes."',
        ]:
            with self.subTest(raw=raw):
                self.write(GOOD.replace(DESC, raw))
                self.assertIn("erpforall-demo: description ", " ".join(self.errs()))

    def test_frontmatter_lines_yaml_refuses_are_malformed(self):
        line = "description: " + DESC + "\n"
        for old, new, reason in [
            ("name: erpforall-demo\n", "name: erpforall-demo\nname: erpforall-demo\n", "line 3: duplicate key 'name'"),
            ("description: Demo", "description:Demo", "line 3: needs a space after the colon"),
            (line, line + "  continued on a second line.\n", "line 4: not a `key: value` line"),
            (line, line.replace("\n", "\t\n"), "line 3: ends with a tab"),
            (line, line.replace("\n", " \t \n"), "line 3: ends with a tab"),
            (line, 'description: "' + DESC + '"\t\n', "line 3: ends with a tab"),
            ("---\n\n#", "\n#", "not closed by a '---' line"),
        ]:
            with self.subTest(new=new):
                self.write(GOOD.replace(old, new))
                errs = self.errs()
                self.assertEqual(len(errs), 1, errs)
                self.assertIn("erpforall-demo: frontmatter malformed: " + reason, errs[0])

    def test_frontmatter_forms_yaml_reads_the_same_pass(self):
        for text in [
            GOOD.replace("\n", "\r\n"),
            GOOD.replace(DESC, DESC + "   "),
            GOOD.replace(DESC, '"' + DESC + '"  '),
            GOOD.replace(DESC, '"' + DESC + '"  ').replace("\n", "\r\n"),
            GOOD.replace("name: erpforall-demo", 'name: "erpforall-demo"'),
        ]:
            with self.subTest(text=text[:120]):
                self.write(text)
                self.assertEqual(self.errs(), [])

    def test_comment_after_quoted_description_is_refused(self):
        self.write(GOOD.replace(DESC, '"' + DESC + '" # comment'))
        self.assertIn('erpforall-demo: description must be one "..." that closes at the end of the line', " ".join(self.errs()))

    def test_repository_skills_pass_without_source(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(check.main([]), 0)


if __name__ == "__main__":
    unittest.main()
