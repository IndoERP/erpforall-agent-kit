import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _load import load

levels = load("test-levels")


def checkout(folder: Path) -> Path:
    """A git repository that looks like a framework checkout, with one commit."""
    (folder / "scripts").mkdir()
    (folder / "scripts" / "check.sh").write_text("#!/bin/sh\n")
    (folder / "Cargo.toml").write_text("[workspace]\n")
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    for argv in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "first"]):
        subprocess.run(["git", "-C", str(folder), *argv], check=True, env=env, capture_output=True)
    return folder


FULL = {"mode": "full", "run_rust": True, "run_web": False, "packages": ["erp-addon-base", "erp-cli"],
        "reason": "Cargo.lock changed; running full Rust suite"}
AFFECTED = {"mode": "affected", "run_rust": True, "run_web": False, "packages": ["erp-addon-sale"],
            "reason": "1 affected package(s)"}


def stub_planner(root: Path, answer: dict | None, code: int = 0) -> Path:
    """A scripts/affected-packages.py that records its arguments and prints `answer` as JSON, or fails with `code`."""
    record = root.parent / "planner-args.txt"
    lines = ["import json, sys", f"open({str(record)!r}, 'w').write(' '.join(sys.argv[1:]))"]
    if code:
        lines += ["sys.stderr.write('error: cargo metadata failed\\n')", f"sys.exit({code})"]
    else:
        lines.append(f"print(json.dumps({answer!r}))")
    (root / "scripts" / "affected-packages.py").write_text("\n".join(lines) + "\n")
    return record


def without_database() -> dict[str, str]:
    """The environment minus the database URLs, so no run can reach a database server."""
    return {key: value for key, value in os.environ.items() if key not in ("DATABASE_URL", "ERP_TEST_DATABASE_URLS")}


class PlanTest(unittest.TestCase):
    def plan(self, level, **over):
        options = {"base": "origin/main", "web": False, "client_tests": [], "deploy": False, "fast": False, "threads": None, **over}
        return levels.plan(level, **options)

    def test_basic_checks_what_changed_without_a_database_and_can_deploy(self):
        steps = self.plan("basic", deploy=True)
        self.assertEqual([s.command for s in steps], ["scripts/check.sh --affected origin/main", "scripts/install.sh --rebuild"])
        self.assertFalse(any(s.database for s in steps))
        self.assertEqual(self.plan("basic", deploy=True, fast=True)[-1].command, "scripts/install.sh --rebuild --fast")
        self.assertEqual([s.name for s in self.plan("basic", web=True)], ["check", "web-typecheck"])

    def test_normal_tests_the_affected_packages_and_the_changed_client_tests(self):
        steps = self.plan("normal", web=True, client_tests=["../addons/x/static/tests/a.test.ts"], threads=2)
        self.assertEqual([s.name for s in steps], ["check-and-tests", "web-typecheck", "web-tests"])
        self.assertEqual(steps[0].command, "scripts/check.sh --affected origin/main --tests")
        self.assertTrue(steps[0].database)
        self.assertEqual(steps[0].env, {"NEXTEST_TEST_THREADS": "2"})
        self.assertTrue(steps[2].command.endswith("pnpm exec vitest run ../addons/x/static/tests/a.test.ts"))
        # nothing of the client changed: no client step at all
        self.assertEqual([s.name for s in self.plan("normal")], ["check-and-tests"])

    def test_advanced_is_the_whole_workspace_and_the_whole_client_suite(self):
        steps = self.plan("advanced")
        self.assertEqual([s.name for s in steps], ["check-and-tests", "web-typecheck", "web-tests"])
        self.assertEqual(steps[0].command, "scripts/check.sh --tests")
        self.assertTrue(steps[2].command.endswith("pnpm run test"))
        self.assertEqual(self.plan("advanced", deploy=True)[-1].name, "deploy")

    def test_an_unknown_level_is_refused(self):
        with self.assertRaises(ValueError):
            self.plan("quick")

    def test_packages_replace_the_affected_scope(self):
        self.assertEqual(self.plan("basic", packages=["erp-addon-sale", "erp-suite-sale"])[0].command,
                         "scripts/check.sh -p erp-addon-sale -p erp-suite-sale")
        step = self.plan("normal", packages=["erp-addon-sale"], threads=2)[0]
        self.assertEqual(step.command, "scripts/check.sh -p erp-addon-sale --tests")
        self.assertTrue(step.database)
        self.assertEqual(step.env, {"NEXTEST_TEST_THREADS": "2"})
        with self.assertRaises(ValueError):
            self.plan("advanced", packages=["erp-addon-sale"])


class HelpersTest(unittest.TestCase):
    def test_a_database_password_never_survives(self):
        self.assertEqual(levels.redact("at postgres://erp:s3cret@127.0.0.1:5432/x and postgresql://a:b@h/y"),
                         "at postgres://erp:***@127.0.0.1:5432/x and postgresql://a:***@h/y")
        self.assertEqual(levels.redact("postgres://erp@localhost/x"), "postgres://erp@localhost/x")

    def test_environment_failures_are_named(self):
        self.assertIn("--threads 2", levels.classify("db error: out of shared memory (53200)"))
        self.assertIn("stop editing", levels.classify("NodeDigest(... artifact changed during lifecycle operation)"))
        self.assertIsNone(levels.classify("assertion `left == right` failed"))
        self.assertIn("--clean-cache", levels.classify("error: failed to write target/debug/deps/x: No space left on device (os error 28)"))
        # with a debug cache budget --clean-cache trims instead of removing target/debug: the advice says both
        self.assertIn("debug-cache-limit-gib", levels.classify("No space left on device"))

    def test_a_full_or_unknown_plan_refuses_normal(self):
        refusal = levels.full_plan_refusal(FULL, "")
        for part in ("mode=full (Cargo.lock changed; running full Rust suite)", "--package", "--allow-full"):
            self.assertIn(part, refusal)
        self.assertIn("not known (boom)", levels.full_plan_refusal(None, "boom"))
        self.assertIsNone(levels.full_plan_refusal(AFFECTED, ""))
        missing = levels.full_plan_refusal({"mode": "full", "reason": "base ref 'origin/main' is not available locally"}, "")
        self.assertIn("git fetch origin", missing)
        self.assertIn("--base", missing)
        self.assertNotIn("git fetch", refusal)

    def test_the_disk_floor(self):
        refusal = levels.disk_refusal("normal", 5 * levels.GIB, 20, Path("/w/target"))
        for part in ("5.0 GiB free", "20 GiB", "--clean-cache", "--min-free-gib"):
            self.assertIn(part, refusal)
        self.assertIsNone(levels.disk_refusal("normal", 25 * levels.GIB, 20, Path("/w/target")))
        self.assertIsNone(levels.disk_refusal("normal", 0, 0, Path("/w/target")))
        # a CARGO_TARGET_DIR outside the checkout: --clean-cache does not clean it
        moved = levels.disk_refusal("normal", 5 * levels.GIB, 20, Path("/big/t"), redirected=True)
        self.assertIn("CARGO_TARGET_DIR", moved)
        self.assertIn("/big/t/debug", moved)

    def test_the_build_grows_where_cargo_puts_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(levels.target_dir(root, {}), root)
            (root / "target").mkdir()
            self.assertEqual(levels.target_dir(root, {}), root / "target")
            self.assertEqual(levels.target_dir(root, {"CARGO_TARGET_DIR": "/big/t"}), Path("/big/t"))
            # relative to the checkout root, where scripts/check.sh runs cargo
            self.assertEqual(levels.target_dir(root, {"CARGO_TARGET_DIR": "build/t"}), root / "build" / "t")
            self.assertEqual(levels.target_dir(root, {"CARGO_TARGET_DIR": ""}), root / "target")

    def test_the_scope_of_a_run(self):
        self.assertEqual(levels.receipt_scope("normal", [], AFFECTED, False),
                         {"kind": "affected", "mode": "affected", "reason": "1 affected package(s)"})
        self.assertEqual(levels.receipt_scope("normal", [], AFFECTED, True)["kind"], "affected")
        self.assertEqual(levels.receipt_scope("normal", ["a", "b"], None, False), {"kind": "packages", "packages": ["a", "b"]})
        self.assertEqual(levels.receipt_scope("basic", ["a"], None, False), {"kind": "packages", "packages": ["a"]})
        self.assertEqual(levels.receipt_scope("normal", [], FULL, True), {"kind": "full"})
        self.assertEqual(levels.receipt_scope("normal", [], None, True), {"kind": "full"})
        self.assertEqual(levels.receipt_scope("basic", [], None, False), {"kind": "affected"})
        self.assertEqual(levels.receipt_scope("advanced", [], None, False), {"kind": "workspace"})
        shown = [levels.describe_scope({"scope": scope}) for scope in (
            {"kind": "packages", "packages": ["a", "b"]}, {"kind": "affected", "mode": "affected", "reason": "2 affected package(s)"},
            {"kind": "full"}, {"kind": "affected"}, {"kind": "workspace"})]
        self.assertEqual(shown, ["package-scoped: -p a -p b", "affected: mode=affected (2 affected package(s))", "full (--allow-full)",
                                 "affected (the plan is in the step log)", "whole workspace"])
        self.assertEqual(levels.describe_scope({"level": "normal"}), "unknown scope")

    def test_changed_files_select_client_tests_and_addons_to_upgrade(self):
        changed = ["addons/sale/views/sale_views.xml", "addons/sale/src/order.rs", "addons/hr/manifest.toml",
                   "addons/reporting/static/tests/report.test.ts", "web/tests/shell.test.ts", "docs/install.md"]
        self.assertEqual(levels.changed_client_tests(changed), ["../addons/reporting/static/tests/report.test.ts", "tests/shell.test.ts"])
        self.assertEqual(levels.changed_data_addons(changed), ["hr", "sale"])

    def test_a_level_is_satisfied_by_itself_or_a_higher_one_on_a_clean_tree(self):
        run = lambda level, verdict="passed", clean=True: {"level": level, "verdict": verdict, "clean_tree": clean}
        self.assertTrue(levels.satisfied([run("advanced")], "normal"))
        self.assertFalse(levels.satisfied([run("basic")], "normal"))
        self.assertFalse(levels.satisfied([run("normal", "failed"), run("normal", clean=False), run("normal", "invalid")], "normal"))

    def test_preflight_names_what_is_missing(self):
        steps = levels.plan("normal", base="origin/main", web=False, client_tests=[], deploy=False, fast=False, threads=None)
        problems = levels.preflight(steps, {}, {"nextest": "not available"})
        self.assertEqual(len(problems), 2)
        self.assertIn("DATABASE_URL", problems[0])
        self.assertIn("cargo-nextest", problems[1])
        self.assertEqual(levels.preflight(steps, {"DATABASE_URL": "x"}, {"nextest": "cargo-nextest 0.9"}), [])
        basic = levels.plan("basic", base="origin/main", web=False, client_tests=[], deploy=True, fast=False, threads=None)
        self.assertEqual(levels.preflight(basic, {}, {"nextest": "not available"}), [])


class CheckoutTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "erpforall"
        self.root.mkdir()
        checkout(self.root)
        self.out = Path(self._tmp.name) / "runs"

    def tearDown(self):
        self._tmp.cleanup()


class RunTest(CheckoutTest):
    def run_level(self, runner, level="normal"):
        steps = levels.plan(level, base="origin/main", web=True, client_tests=[], deploy=False, fast=False, threads=None)
        with contextlib.redirect_stdout(io.StringIO()):
            return levels.execute(level, steps, self.root, self.out, {}, "origin/main", runner=runner)

    def test_a_passing_run_writes_a_receipt_the_status_accepts(self):
        def runner(step, root, log, environ):
            log.write_text("ok\n")
            return 0
        receipt = self.run_level(runner)
        self.assertEqual((receipt["verdict"], receipt["clean_tree"]), ("passed", True))
        self.assertEqual([s["name"] for s in receipt["steps"]], ["check-and-tests", "web-typecheck"])
        found = levels.receipts(self.out, receipt["revision"])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["steps"][0]["command"], "scripts/check.sh --affected origin/main --tests")
        self.assertTrue(levels.satisfied(found, "basic"))
        self.assertFalse(levels.satisfied(found, "advanced"))
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            code = levels.main(["status", "--root", str(self.root), "--out", str(self.out), "--require", "normal"])
        self.assertEqual(code, 0, shown.getvalue())

    def test_the_receipt_records_the_scope(self):
        steps = levels.plan("normal", base="origin/main", web=False, client_tests=[], deploy=False, fast=False, threads=None,
                            packages=["erp-addon-sale"])
        scope = {"kind": "packages", "packages": ["erp-addon-sale"]}
        with contextlib.redirect_stdout(io.StringIO()):
            receipt = levels.execute("normal", steps, self.root, self.out, {}, "origin/main", runner=lambda *a: 0, scope=scope)
        self.assertEqual(levels.receipts(self.out, receipt["revision"])[0]["scope"], scope)

    def test_status_shows_the_scope_of_every_run(self):
        head = levels.tree_state(self.root)[0]

        def write(folder, verdict, scope=None):
            receipt = {"level": "normal", "revision": head, "clean_tree": True, "verdict": verdict, "started_utc": folder}
            if scope is not None:
                receipt["scope"] = scope
            (self.out / f"normal-{head[:12]}-{folder}").mkdir(parents=True)
            (self.out / f"normal-{head[:12]}-{folder}" / "receipt.json").write_text(json.dumps(receipt))

        write("1", "passed", {"kind": "packages", "packages": ["erp-addon-sale", "erp-suite-sale"]})
        write("2", "failed", {"kind": "affected", "mode": "affected", "reason": "1 affected package(s)"})
        write("3", "failed", {"kind": "full"})
        write("4", "failed")  # a receipt from before scopes were recorded
        status = ["status", "--root", str(self.root), "--out", str(self.out), "--require", "normal"]
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(levels.main(status), 0)
        lines = shown.getvalue().splitlines()
        for part in ("package-scoped: -p erp-addon-sale -p erp-suite-sale", "affected: mode=affected (1 affected package(s))",
                     "full (--allow-full)", "unknown scope"):
            self.assertEqual(len([line for line in lines if line.endswith(part)]), 1, (part, lines))
        self.assertEqual(lines[-1], "normal: satisfied (package-scoped: -p erp-addon-sale -p erp-suite-sale)")
        # a passing run of the whole affected plan satisfies without the package note
        write("5", "passed", {"kind": "affected", "mode": "affected", "reason": "1 affected package(s)"})
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(levels.main(status), 0)
        self.assertEqual(shown.getvalue().splitlines()[-1], "normal: satisfied")

    def test_a_failure_stops_the_run_and_an_environment_cause_is_recorded(self):
        calls = []

        def runner(step, root, log, environ):
            calls.append(step.name)
            log.write_text("db error: out of shared memory\n")
            return 101
        receipt = self.run_level(runner)
        self.assertEqual(receipt["verdict"], "failed")
        self.assertEqual(calls, ["check-and-tests"])
        self.assertIn("--threads 2", receipt["steps"][0]["environment"])

    def test_a_tree_that_changes_under_the_tests_makes_the_run_invalid(self):
        def runner(step, root, log, environ):
            log.write_text("ok\n")
            (root / "Cargo.toml").write_text("[workspace]\nmembers = []\n")
            return 0
        receipt = self.run_level(runner)
        self.assertEqual(receipt["verdict"], "invalid")
        self.assertIn("working tree changed", receipt["invalid"])
        self.assertFalse(levels.satisfied(levels.receipts(self.out, receipt["revision"]), "basic"))

    def test_dry_run_prints_the_plan_and_runs_nothing(self):
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            code = levels.main(["advanced", "--root", str(self.root), "--out", str(self.out), "--dry-run", "--base", "HEAD", "--threads", "4"])
        self.assertEqual(code, 0)
        self.assertIn("1. check-and-tests [database]: NEXTEST_TEST_THREADS=4 scripts/check.sh --tests", shown.getvalue())
        self.assertFalse(self.out.exists())

    def test_outside_a_checkout_and_bad_arguments_are_refused(self):
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(levels.main(["basic", "--root", self._tmp.name]), 2)
            self.assertEqual(levels.main(["basic", "--root", str(self.root), "--threads", "0"]), 2)
            self.assertEqual(levels.main(["basic", "--root", str(self.root), "--base=--upload-pack=x"]), 2)
        self.assertIn("scripts/check.sh was not found", said.getvalue())


class GuardTest(CheckoutTest):
    """The checks before normal and advanced start. The stub planner is the only planner these tests run; no test
    reaches a database server or depends on the free disk of the machine."""

    def cli(self, *argv, dry=False, environ=None):
        args = [*argv, "--root", str(self.root), "--out", str(self.out), *(["--dry-run"] if dry else [])]
        with mock.patch.dict(os.environ, without_database() if environ is None else environ, clear=True), \
                contextlib.redirect_stdout(io.StringIO()) as shown, contextlib.redirect_stderr(io.StringIO()) as said:
            code = levels.main(args)
        return code, shown.getvalue(), said.getvalue()

    def test_normal_refuses_a_full_plan_and_runs_nothing(self):
        record = stub_planner(self.root, FULL)
        code, _, said = self.cli("normal", "--threads", "2")
        self.assertEqual(code, 2, said)
        for part in ("mode=full (Cargo.lock changed; running full Rust suite)", "--package", "--allow-full"):
            self.assertIn(part, said)
        self.assertFalse(self.out.exists())
        self.assertEqual(record.read_text(), "--base origin/main --format json")

    def test_the_dry_run_shows_the_plan_and_what_would_be_refused(self):
        stub_planner(self.root, AFFECTED)
        code, shown, _ = self.cli("normal", dry=True)
        self.assertEqual(code, 0)
        self.assertIn("affected plan: mode=affected (1 affected package(s))", shown)
        self.assertNotIn("would refuse: the affected plan", shown)
        stub_planner(self.root, FULL)
        self.assertIn("would refuse: the affected plan is mode=full", self.cli("normal", dry=True)[1])
        stub_planner(self.root, None, code=1)
        shown = self.cli("normal", dry=True)[1]
        self.assertIn("would refuse: the affected plan is not known", shown)
        self.assertIn("error: cargo metadata failed", shown)
        self.assertFalse(self.out.exists())

    def test_a_failing_planner_gives_one_line_and_no_traceback(self):
        # as the real planner dies when cargo is not on PATH: `cargo metadata` raises inside the script
        (self.root / "scripts" / "affected-packages.py").write_text(
            "raise FileNotFoundError(2, 'No such file or directory', 'cargo')\n")
        shown = self.cli("normal", dry=True)[1]
        self.assertIn("would refuse: the affected plan is not known", shown)
        self.assertIn("FileNotFoundError: [Errno 2] No such file or directory: 'cargo'", shown)
        self.assertIn("cargo must be on PATH", shown)
        self.assertNotIn("Traceback", shown)
        code, _, said = self.cli("normal", "--threads", "2")
        self.assertEqual(code, 2)
        self.assertIn("cargo must be on PATH", said)
        self.assertNotIn("Traceback", said)
        self.assertEqual(len([line for line in said.splitlines() if "affected plan" in line]), 1)
        self.assertFalse(self.out.exists())
        # a planner that exits non-zero: its last stderr line, and no cargo advice it did not earn
        stub_planner(self.root, None, code=3)
        shown = self.cli("normal", dry=True)[1]
        self.assertIn("exited 3: error: cargo metadata failed", shown)
        self.assertNotIn("cargo must be on PATH", shown)
        # the planner's interpreter itself is missing
        with mock.patch.object(levels, "PLANNER", ("/nonexistent/python3", "-I", "scripts/affected-packages.py")):
            code, _, said = self.cli("normal", "--threads", "2")
        self.assertEqual(code, 2)
        self.assertIn("the affected plan is not known", said)
        self.assertIn("did not finish", said)
        self.assertNotIn("Traceback", said)

    def test_allow_full_and_package_pass_the_guard(self):
        record = stub_planner(self.root, FULL)
        code, shown, _ = self.cli("normal", "--allow-full", dry=True)
        self.assertEqual(code, 0)
        self.assertIn("affected plan: mode=full (Cargo.lock changed; running full Rust suite)", shown)
        self.assertNotIn("would refuse: the affected plan", shown)
        record.unlink()
        code, shown, _ = self.cli("normal", "--package", "erp-addon-sale", "-p", "erp-suite-sale", dry=True)
        self.assertEqual(code, 0)
        self.assertIn("1. check-and-tests [database]: scripts/check.sh -p erp-addon-sale -p erp-suite-sale --tests", shown)
        self.assertFalse(record.exists())
        self.assertFalse(self.out.exists())

    def test_the_disk_floor_stops_normal_and_advanced_and_basic_only_when_asked(self):
        huge = str(10 ** 9)
        code, shown, _ = self.cli("advanced", "--min-free-gib", huge, dry=True)
        self.assertEqual(code, 0)
        self.assertIn("would refuse:", shown)
        self.assertIn("GiB free", shown)
        code, _, said = self.cli("advanced", "--threads", "2", "--min-free-gib", huge)
        self.assertEqual(code, 2)
        self.assertIn("--clean-cache", said)
        self.assertFalse(self.out.exists())
        self.assertNotIn("would refuse", self.cli("basic", dry=True)[1])
        self.assertIn("would refuse:", self.cli("basic", "--min-free-gib", huge, dry=True)[1])

    def test_a_refused_run_probes_nothing(self):
        # a database URL and no --threads: before the fix the psql probe of the lock memory ran first
        environ = {**without_database(), "DATABASE_URL": "postgres://nobody@127.0.0.1:1/none"}
        for answer, extra in ((FULL, ()), (AFFECTED, ("--min-free-gib", str(10 ** 9)))):
            stub_planner(self.root, answer)
            with mock.patch.object(levels, "lock_memory", return_value=None) as locks, \
                    mock.patch.object(levels, "tool_versions", return_value={}) as versions:
                code, shown, said = self.cli("normal", *extra, environ=environ)
            self.assertEqual(code, 2, said)
            locks.assert_not_called()
            versions.assert_not_called()
            self.assertNotIn("max_locks_per_transaction", shown)
        self.assertFalse(self.out.exists())

    def test_a_plan_that_passes_the_guard_goes_on_to_the_preflight(self):
        stub_planner(self.root, AFFECTED)
        with mock.patch.object(levels, "tool_versions", return_value={"nextest": "cargo-nextest 0.9"}):
            code, shown, said = self.cli("normal", "--min-free-gib", "0")
        self.assertEqual(code, 2)
        self.assertIn("DATABASE_URL is not set", said)
        self.assertNotIn("the affected plan is", said)
        self.assertIn("affected plan: mode=affected (1 affected package(s))", shown)

    def test_a_run_hands_its_scope_to_the_receipt(self):
        environ = {**without_database(), "DATABASE_URL": "postgres://nobody@127.0.0.1:1/none"}
        done = {"verdict": "passed", "revision": "0" * 40, "clean_tree": True, "steps": []}
        stub_planner(self.root, AFFECTED)
        for extra, scope in ((("--package", "erp-addon-sale"), {"kind": "packages", "packages": ["erp-addon-sale"]}),
                             ((), {"kind": "affected", "mode": "affected", "reason": "1 affected package(s)"})):
            with mock.patch.object(levels, "tool_versions", return_value={"nextest": "cargo-nextest 0.9"}), \
                    mock.patch.object(levels, "lock_memory", return_value=None), \
                    mock.patch.object(levels, "execute", return_value=done) as execute:
                code, _, said = self.cli("normal", "--min-free-gib", "0", *extra, environ=environ)
            self.assertEqual(code, 0, said)
            self.assertEqual(execute.call_args.kwargs["scope"], scope)

    def test_the_floor_measures_cargo_target_dir(self):
        elsewhere = Path(self._tmp.name) / "elsewhere"
        elsewhere.mkdir()
        shown = self.cli("advanced", dry=True, environ={**without_database(), "CARGO_TARGET_DIR": str(elsewhere)})[1]
        self.assertIn(f"GiB on {elsewhere}", shown)
        # a target directory cargo has not created yet: measured on the nearest folder that exists
        shown = self.cli("advanced", dry=True, environ={**without_database(), "CARGO_TARGET_DIR": str(elsewhere / "a" / "b")})[1]
        self.assertIn(f"GiB on {elsewhere / 'a' / 'b'}", shown)
        self.assertNotIn("free disk: unknown", shown)

    def test_bad_packages_and_floors_are_refused(self):
        code, _, said = self.cli("normal", "--package", "x;rm -rf ~")
        self.assertEqual(code, 2)
        self.assertIn("is not a Cargo package name", said)
        code, _, said = self.cli("advanced", "--package", "erp-addon-sale")
        self.assertEqual(code, 2)
        self.assertIn("advanced runs the whole workspace", said)
        code, _, said = self.cli("normal", "--min-free-gib=-1")
        self.assertEqual(code, 2)
        self.assertIn("--min-free-gib", said)


if __name__ == "__main__":
    unittest.main()
