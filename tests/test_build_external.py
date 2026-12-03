import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "build-external.py"


def make_fake_framework(base: Path) -> Path:
    """Create a minimal fake ERPForAll checkout for standalone external addon tests."""
    fw = base / "ERPForAll"
    # Minimal base addon defining res.partner and partner_form so cross-addon lint resolves cleanly
    (fw / "addons" / "base" / "models").mkdir(parents=True)
    (fw / "addons" / "base" / "data").mkdir(parents=True)
    (fw / "addons" / "base" / "manifest.toml").write_text(
        'name = "Base"\nversion = "1.0.0"\ndepends = []\ndata = ["data/partner_views.xml"]\n',
        encoding="utf-8",
    )
    (fw / "addons" / "base" / "models" / "10_partner.toml").write_text(
        '[[model]]\nname = "res.partner"\ndescription = "Contact"\n'
        '[[model.field]]\nname = "name"\ntype = "char"\n'
        '[[model.field]]\nname = "phone"\ntype = "char"\n',
        encoding="utf-8",
    )
    (fw / "addons" / "base" / "data" / "partner_views.xml").write_text(
        '<erp><record id="partner_form" model="ir.ui.view">'
        '<field name="name">res.partner.form</field>'
        '<field name="model">res.partner</field>'
        '<field name="arch" type="xml"><form><field name="name"/><field name="phone"/></form></field>'
        "</record></erp>\n",
        encoding="utf-8",
    )
    # Minimal web + reporting client manifests for build-assets auto-discovery
    for addon in ("web", "reporting", "theme_office_blue"):
        sdir = fw / "addons" / addon / "static"
        sdir.mkdir(parents=True)
        (sdir / "client.json").write_text(
            '{"schema":1,"entry":"src/client.ts","templates":[],"styles":[]}\n',
            encoding="utf-8",
        )
    (fw / "web" / "scripts").mkdir(parents=True)
    (fw / "web" / "scripts" / "build-human-ui.mjs").write_text("// stub\n", encoding="utf-8")
    return fw


class BuildExternalTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.fw = make_fake_framework(self.tmp)

    def tearDown(self):
        self._tmp.cleanup()

    def run_tool(self, *args: str, ok: bool = True) -> subprocess.CompletedProcess:
        r = subprocess.run([sys.executable, "-I", str(TOOL), *args], capture_output=True, text=True)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def test_init_lint_and_export_data_only_external_addon(self):
        repo = self.tmp / "custom_repo"
        self.run_tool("init", str(repo), "partner_loyalty", "--kind", "data-only", "--framework-root", str(self.fw))
        addon = repo / "addons" / "partner_loyalty"
        self.assertTrue((repo / "scripts" / "build.sh").is_file())
        self.assertTrue(os.access(repo / "scripts" / "build.sh", os.X_OK))
        self.assertTrue((addon / "manifest.toml").is_file())
        self.assertTrue((addon / "models" / "10_item.toml").is_file())
        self.assertTrue((addon / "security" / "ir.access.csv").is_file())
        self.assertTrue((addon / "views" / "partner_loyalty_views.xml").is_file())

        # Lint against fake framework passes strictly
        self.run_tool("lint", str(addon), "--framework-root", str(self.fw), "--strict")

        # Build exports a clean symlink-free bundle
        out = repo / "dist"
        self.run_tool("build", str(addon), "--framework-root", str(self.fw), "--out-dir", str(out))
        exported = out / "partner_loyalty"
        self.assertTrue((exported / "manifest.toml").is_file())
        self.assertTrue((exported / "views" / "partner_loyalty_views.xml").is_file())

    def test_data_only_build_refuses_symlinks(self):
        repo = self.tmp / "sym_repo"
        self.run_tool("init", str(repo), "bad_sym", "--kind", "data-only", "--framework-root", str(self.fw))
        addon = repo / "addons" / "bad_sym"
        (addon / "README_link.md").symlink_to(repo / "README.md")
        r = self.run_tool("build", str(addon), "--framework-root", str(self.fw), "--skip-lint", ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("symbolic link", r.stderr)

    def test_init_lint_and_dry_run_wasm_external_addon(self):
        repo = self.tmp / "wasm_repo"
        self.run_tool("init", str(repo), "partner_badge", "--kind", "wasm", "--framework-root", str(self.fw))
        addon = repo / "addons" / "partner_badge"
        cargo = (addon / "Cargo.toml").read_text(encoding="utf-8")
        self.assertIn("[patch.crates-io]", cargo)
        self.assertIn("erp-sdk", cargo)
        self.assertIn('unsafe_code = "deny"', cargo)
        manifest = (addon / "manifest.toml").read_text(encoding="utf-8")
        self.assertIn('sdk_version = "1.0"', manifest)
        lib_rs = (addon / "src" / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("erp_sdk::export_component!();", lib_rs)
        self.assertIn("erp_sdk::model_ref!", lib_rs)

        # Lint against fake framework passes strictly
        self.run_tool("lint", str(addon), "--framework-root", str(self.fw), "--strict")

        # Dry-run wasm build prints both `erp addon build` and `erp addon package`
        out = repo / "dist"
        r = self.run_tool(
            "build", str(addon),
            "--framework-root", str(self.fw),
            "--out-dir", str(out),
            "--dry-run",
        )
        self.assertIn("kind=wasm", r.stdout)
        self.assertIn("addon build", r.stdout)
        self.assertIn("--target wasm", r.stdout)
        self.assertIn("addon package", r.stdout)
        self.assertIn("partner_badge-1.0.0.erpaddon", r.stdout)

    def test_build_refuses_non_wasm_native_crate(self):
        addon = self.tmp / "native_only"
        addon.mkdir()
        (addon / "manifest.toml").write_text('name = "Native"\nversion = "1.0.0"\ndepends = ["base"]\n', encoding="utf-8")
        (addon / "Cargo.toml").write_text('[package]\nname = "erp-addon-native_only"\nversion = "1.0.0"\n', encoding="utf-8")
        r = self.run_tool("build", str(addon), "--framework-root", str(self.fw), "--skip-lint", ok=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("without [wasm]", r.stderr)

    def test_build_assets_auto_discovers_client_addons_and_dry_runs(self):
        out = self.tmp / "assets_out"
        r = self.run_tool(
            "build-assets",
            "--framework-root", str(self.fw),
            "--addons", "auto",
            "--out-dir", str(out),
            "--dry-run",
        )
        self.assertIn("addons=web,reporting,theme_office_blue", r.stdout)
        self.assertIn("ERP_UI_COMPILER=", r.stdout)
        self.assertIn(f"ERP_UI_OUTPUT_DIR={out.resolve()}", r.stdout)
        self.assertIn("build-human-ui.mjs", r.stdout)

    def test_build_assets_refuses_list_without_web(self):
        r = self.run_tool(
            "build-assets",
            "--framework-root", str(self.fw),
            "--addons", "reporting",
            "--dry-run",
            ok=False,
        )
        self.assertEqual(r.returncode, 2)
        self.assertIn("must include 'web'", r.stderr)


if __name__ == "__main__":
    unittest.main()
