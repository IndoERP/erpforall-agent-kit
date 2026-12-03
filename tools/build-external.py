#!/usr/bin/env python3
"""Scaffold, lint, and build custom ERPForAll addons kept outside the main ERPForAll repository.

Supports four workflows from a standalone repository:
  init          Scaffold a standalone external addon repo (data-only or WebAssembly .erpaddon)
                with manifest, views, security CSV, optional Cargo.toml/src/lib.rs, README and scripts/build.sh.
  lint          Run addon-lint.py against an external addon with the ERPForAll framework addons on --addons-path.
  build         Build an external addon:
                  - data-only: lint + verify no symlinks/forbidden dirs + export clean addon folder to --out-dir
                  - wasm:      lint + `erp addon build --target wasm` + `erp addon package` into --out-dir
  build-assets  Fast client assets-only rebuild via web/scripts/build-human-ui.mjs (--addons auto discovers
                every addon in --framework-root that ships static/client.json).

Python 3.10+, standard library only.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

TOOLS_DIR = Path(__file__).resolve().parent
ADDON_LINT_SCRIPT = TOOLS_DIR / "addon-lint.py"
NAME_RE = re.compile(r"^[a-zA-Z0-9_]{1,256}$")
MODEL_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
ADDON_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
FORBIDDEN_BUNDLE_DIRS = frozenset({"node_modules", "target", ".git", "__pycache__"})

_ADDON_LINT_MOD = None


def _load_addon_lint():
    global _ADDON_LINT_MOD
    if _ADDON_LINT_MOD is None:
        spec = importlib.util.spec_from_file_location("erpforall_addon_lint", ADDON_LINT_SCRIPT)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"cannot load {ADDON_LINT_SCRIPT}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        _ADDON_LINT_MOD = mod
    return _ADDON_LINT_MOD


def toml_loads(text: str) -> dict:
    return _load_addon_lint().toml_loads(text)


def toml_str(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _shell_cmd(argv: list[str]) -> str:
    return " ".join(shlex.quote(a) for a in argv)


def _ensure_framework_addons(framework_root: Path) -> Path:
    addons = framework_root / "addons"
    if not addons.is_dir():
        raise ValueError(f"--framework-root {framework_root} has no addons/ directory")
    return addons


def _combined_addons_paths(addon_dir: Path, framework_root: Path, extra_paths: list[Path]) -> list[Path]:
    paths: list[Path] = [_ensure_framework_addons(framework_root).resolve(), addon_dir.resolve().parent]
    for p in extra_paths:
        rp = p.resolve()
        if not rp.is_dir():
            raise ValueError(f"--extra-addons-path {p} is not an existing directory")
        if rp not in paths:
            paths.append(rp)
    # Deduplicate preserving order
    seen: set[Path] = set()
    out: list[Path] = []
    for p in paths:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


# ----------------------------------------------------------------------------------------------- init

def _render_data_only_addon(
    name: str,
    model: str,
    summary: str,
    author: str,
    license_: str,
    icon: str,
) -> dict[str, str]:
    title = name.replace("_", " ").title()
    tech = model.replace(".", "_")
    short = model.rsplit(".", 1)[-1].replace("_", " ").title()
    manifest = f"""name = {toml_str(title)}
summary = {toml_str(summary)}
version = "1.0.0"
license = {toml_str(license_)}
author = {toml_str(author)}
category = "Custom"
application = true
icon = {toml_str(icon)}
depends = ["base"]
data = [
    "security/ir.access.csv",
    "views/{name}_views.xml",
]
"""
    models = f"""# {short} model for {title} (data-only external addon).
[[model]]
name = {toml_str(model)}
description = {toml_str(short)}
order = "name, id"

[[model.field]]
name = "name"
type = "char"
string = "Name"
required = true
index = true

[[model.field]]
name = "partner_id"
type = "many2one"
comodel = "res.partner"
string = "Contact"
ondelete = "set null"

[[model.field]]
name = "notes"
type = "text"
string = "Notes"

# Example: extend an existing core model in place without editing the core repo.
[[model]]
extend = "res.partner"

[[model.field]]
name = "{name}_code"
type = "char"
string = "{title} Code"
"""
    access = (
        "id,name,model_id/id,group_id/id,operation,domain\n"
        f"access_{tech}_user,{short} for internal users,{name}.model_{tech},base.group_user,crud,\n"
    )
    views = f"""<?xml version="1.0" encoding="utf-8"?>
<erp>
    <record id="{tech}_list" model="ir.ui.view">
        <field name="name">{escape(model)}.list</field>
        <field name="model">{escape(model)}</field>
        <field name="arch" type="xml">
            <list string={quoteattr(short)}>
                <field name="name"/>
                <field name="partner_id"/>
            </list>
        </field>
    </record>
    <record id="{tech}_form" model="ir.ui.view">
        <field name="name">{escape(model)}.form</field>
        <field name="model">{escape(model)}</field>
        <field name="arch" type="xml">
            <form string={quoteattr(short)}>
                <sheet>
                    <div class="oe_title"><h1><field name="name"/></h1></div>
                    <group>
                        <field name="partner_id"/>
                        <field name="notes"/>
                    </group>
                </sheet>
            </form>
        </field>
    </record>
    <record id="partner_form_{name}" model="ir.ui.view">
        <field name="name">res.partner.form.{name}</field>
        <field name="model">res.partner</field>
        <field name="inherit_id" ref="base.partner_form"/>
        <field name="arch" type="xml">
            <xpath expr="//field[@name='phone']" position="after">
                <field name="{name}_code"/>
            </xpath>
        </field>
    </record>
    <record id="{tech}_action" model="ir.actions.act_window">
        <field name="name">{escape(short)}</field>
        <field name="res_model">{escape(model)}</field>
        <field name="view_mode">list,form</field>
    </record>
    <menuitem id="{name}_menu" name={quoteattr(title)} groups="base.group_user" sequence="70" web_icon={quoteattr(icon)}>
        <menuitem id="{tech}_menu" name={quoteattr(short)} action="{tech}_action" sequence="10"/>
    </menuitem>
</erp>
"""
    return {
        "manifest.toml": manifest,
        f"models/10_{model.rsplit('.', 1)[-1]}.toml": models,
        "security/ir.access.csv": access,
        f"views/{name}_views.xml": views,
    }


def _render_wasm_addon(
    name: str,
    summary: str,
    author: str,
    license_: str,
    framework_root: Path | None,
) -> dict[str, str]:
    title = name.replace("_", " ").title()
    fw_str = str(framework_root.resolve()) if framework_root is not None else "../ERPForAll"
    field_name = f"{name}_code"
    field_const = field_name.upper()
    manifest = f"""name = {toml_str(title)}
summary = {toml_str(summary)}
version = "1.0.0"
license = {toml_str(license_)}
author = {toml_str(author)}
category = "Custom"
depends = ["base"]
data = [
    "views/{name}_views.xml",
]

[wasm]
sdk_version = "1.0"
"""
    cargo = f"""[package]
name = "erp-addon-{name}"
description = {toml_str(summary)}
version = "1.0.0"
edition = "2024"
license = {toml_str(license_)}
publish = false

[workspace]

[dependencies]
erp-sdk = {{ path = {toml_str(fw_str + '/crates/erp-sdk')} }}

[features]
default = ["component"]
component = []

[lints.rust]
unsafe_code = "deny"

[lints.clippy]
unwrap_used = "deny"
expect_used = "deny"
panic = "deny"
dbg_macro = "deny"
todo = "warn"

[patch.crates-io]
hyper = {{ path = {toml_str(fw_str + '/vendor/hyper')} }}
tokio-postgres = {{ path = {toml_str(fw_str + '/vendor/tokio-postgres')} }}
html5ever = {{ path = {toml_str(fw_str + '/vendor/html5ever-bounded')} }}
"""
    lib_rs = f"""// SPDX-License-Identifier: {license_}
//! Standalone WebAssembly addon extending `res.partner` outside the main ERPForAll repository.

use erp_sdk::prelude::*;

erp_sdk::addon!(name = {toml_str(name)}, depends = ["base"]);

#[cfg(feature = "component")]
erp_sdk::export_component!();

erp_sdk::model_ref!(pub Partner = "res.partner" {{
    name: Option<Arc<str>>,
}});

#[extend(Partner, addon = {toml_str(name)})]
pub struct PartnerExtension {{
    #[field(char, string = {toml_str(title + ' Code')})]
    pub {field_name}: Option<Arc<str>>,
}}

#[methods(Partner, addon = {toml_str(name)})]
impl PartnerExtension {{
    #[method(wire, rpc)]
    async fn action_generate_{name}_code(
        this: &RecordSet<Partner>,
        tx: &mut Transaction,
        prefix: Option<String>,
    ) -> Result<String> {{
        let partner = this.ensure_one()?;
        let label = partner.get(tx, Partner::NAME).await?.unwrap_or_else(|| Arc::from("PARTNER"));
        let tag = prefix.unwrap_or_else(|| "EXT".to_owned());
        let code = format!("{{tag}}-{{label}}");
        partner.set(tx, PartnerExtension::{field_const}, Some(Arc::from(code.as_str()))).await?;
        Ok(code)
    }}
}}
"""
    views = f"""<?xml version="1.0" encoding="utf-8"?>
<erp>
    <record id="partner_form_{name}" model="ir.ui.view">
        <field name="name">res.partner.form.{name}</field>
        <field name="model">res.partner</field>
        <field name="inherit_id" ref="base.partner_form"/>
        <field name="arch" type="xml">
            <xpath expr="//field[@name='phone']" position="after">
                <field name="{field_name}"/>
            </xpath>
        </field>
    </record>
</erp>
"""
    return {
        "manifest.toml": manifest,
        "Cargo.toml": cargo,
        "src/lib.rs": lib_rs,
        f"views/{name}_views.xml": views,
    }


def _render_repo_files(name: str, kind: str, framework_root: Path | None) -> dict[str, str]:
    fw_default = str(framework_root.resolve()) if framework_root is not None else "../ERPForAll"
    gitignore = """/dist/
/target/
**/target/
**/wasm/
node_modules/
.DS_Store
"""
    build_sh = f"""#!/usr/bin/env bash
# Build and lint external ERPForAll addon(s) in this standalone repository.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${{BASH_SOURCE[0]}}")/.." && pwd)"
ERPFORALL_ROOT="${{ERPFORALL_ROOT:-{fw_default}}}"
OUT_DIR="${{OUT_DIR:-$REPO_ROOT/dist}}"
ADDON="${{1:-{name}}}"

if command -v erpforall-build-external >/dev/null 2>&1; then
  TOOL=(erpforall-build-external)
elif [ -n "${{ERPFORALL_KIT:-}}" ] && [ -f "$ERPFORALL_KIT/tools/build-external.py" ]; then
  TOOL=(python3 "$ERPFORALL_KIT/tools/build-external.py")
else
  echo "error: install erpforall-agent-kit (erpforall-build-external) or set ERPFORALL_KIT" >&2
  exit 2
fi

"${{TOOL[@]}}" build "$REPO_ROOT/addons/$ADDON" \\
  --framework-root "$ERPFORALL_ROOT" \\
  --out-dir "$OUT_DIR" \\
  "${{@:2}}"
"""
    if kind == "wasm":
        deploy_block = f"""```sh
# 1. One-time Rust WASM target
rustup target add wasm32-wasip2

# 2. Lint, compile and package into ./dist/{name}-1.0.0.erpaddon
ERPFORALL_ROOT=/path/to/ERPForAll ./scripts/build.sh {name}

# 3. Install into a running database (keep source outside server addons_path)
erp addon install dist/{name}-1.0.0.erpaddon -d mydb --config /srv/erp/private/server.toml --approve none

# 4. Upgrade later
erp addon upgrade dist/{name}-1.1.0.erpaddon -d mydb --config /srv/erp/private/server.toml --approve none
```"""
    else:
        deploy_block = f"""```sh
# 1. Lint and export a clean symlink-free bundle into ./dist/{name}
ERPFORALL_ROOT=/path/to/ERPForAll ./scripts/build.sh {name}

# 2. Add this repo's exported addons directory to server.toml:
#    addons_path = ["/srv/erp/addons", "/srv/custom-addons"]
# 3. Install or upgrade:
erp module install -d mydb {name} --config /srv/erp/private/server.toml
# After edits on an existing database:
erp module identity-enroll --config /srv/erp/private/server.toml --operator "<you>" --note "<change>" {name}
erp module upgrade -d mydb {name} --config /srv/erp/private/server.toml
erp db publish-grants --config /srv/erp/private/server.toml
```"""
    readme = f"""# {name.replace('_', ' ').title()} (External ERPForAll Addon Repository)

Standalone repository for the `{name}` ERPForAll addon (`{kind}`), developed outside the main ERPForAll checkout.

## Build and deploy

{deploy_block}

## Explore core models before editing

```sh
erpforall-addon-graph --framework-root /path/to/ERPForAll --addons-path ./addons context "extend res.partner"
```
"""
    return {
        ".gitignore": gitignore,
        "README.md": readme,
        "scripts/build.sh": build_sh,
    }


def cmd_init(args: argparse.Namespace) -> int:
    name = args.addon
    if not NAME_RE.match(name):
        print(f"error: invalid addon name {name!r}: use letters, digits and underscores (1..256)", file=sys.stderr)
        return 2
    model = args.model or f"{name}.item"
    if not MODEL_RE.match(model):
        print(f"error: invalid model name {model!r}: use lowercase dotted name like 'my_addon.item'", file=sys.stderr)
        return 2

    repo_dir = Path(args.repo_dir)
    addon_dir = repo_dir / "addons" / name
    if addon_dir.is_symlink() or (addon_dir.exists() and (not addon_dir.is_dir() or any(addon_dir.iterdir()))):
        print(f"error: {addon_dir} already exists and is not an empty directory", file=sys.stderr)
        return 2

    fw = Path(args.framework_root) if args.framework_root else None
    summary = args.summary or f"{name.replace('_', ' ').title()} custom addon"

    if args.kind == "data-only":
        addon_files = _render_data_only_addon(name, model, summary, args.author, args.license, args.icon)
    else:
        addon_files = _render_wasm_addon(name, summary, args.author, args.license, fw)

    repo_files = _render_repo_files(name, args.kind, fw)
    written: list[Path] = []

    for rel, content in repo_files.items():
        path = repo_dir / rel
        if path.exists():
            continue  # Preserve existing repo root files when adding a second addon to the same repo
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        if rel == "scripts/build.sh":
            path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        written.append(path)

    for rel, content in addon_files.items():
        path = addon_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        written.append(path)

    print(f"scaffolded {args.kind} external addon '{name}' in {repo_dir} ({len(written)} files):")
    for p in written:
        print(f"  {p}")
    return 0


# ----------------------------------------------------------------------------------------------- lint

def run_lint(
    addon_dir: Path,
    framework_root: Path,
    extra_paths: list[Path],
    strict: bool = False,
) -> int:
    paths = _combined_addons_paths(addon_dir, framework_root, extra_paths)
    argv = [sys.executable, "-I", str(ADDON_LINT_SCRIPT)]
    for p in paths:
        argv += ["--addons-path", str(p)]
    if strict:
        argv.append("--strict")
    argv.append(str(addon_dir))
    res = subprocess.run(argv)
    return res.returncode


def cmd_lint(args: argparse.Namespace) -> int:
    addon_dir = Path(args.addon_dir)
    if not addon_dir.is_dir():
        print(f"error: addon directory {addon_dir} does not exist", file=sys.stderr)
        return 2
    try:
        return run_lint(addon_dir, Path(args.framework_root), [Path(p) for p in args.extra_addons_path], args.strict)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


# ----------------------------------------------------------------------------------------------- build

def _detect_addon_kind(addon_dir: Path) -> tuple[str, dict]:
    mpath = addon_dir / "manifest.toml"
    if not mpath.is_file():
        raise ValueError(f"{addon_dir} has no manifest.toml")
    manifest = toml_loads(mpath.read_text(encoding="utf-8"))
    has_cargo = (addon_dir / "Cargo.toml").is_file()
    has_wasm = isinstance(manifest.get("wasm"), dict)
    if has_wasm:
        if not has_cargo:
            raise ValueError(f"{addon_dir} declares [wasm] in manifest.toml but has no Cargo.toml")
        return "wasm", manifest
    if has_cargo:
        raise ValueError(
            f"{addon_dir} has Cargo.toml without [wasm] in manifest.toml: a non-WASM native crate must be "
            "linked into a custom erp binary workspace, or add [wasm] sdk_version = \"1.0\" and export_component!() "
            "to build it as an external .erpaddon package"
        )
    return "data-only", manifest


def _resolve_erp_bin(explicit: str | None, framework_root: Path, dry_run: bool) -> str:
    if explicit:
        p = Path(explicit)
        if not dry_run and not (p.is_file() and os.access(p, os.X_OK)):
            raise ValueError(f"--erp-bin {p} is not an executable file")
        return str(p)
    for rel in ("target/release/erp", "target/local/erp", "target/debug/erp"):
        cand = framework_root / rel
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    found = shutil.which("erp")
    if found:
        return found
    if dry_run:
        return str(framework_root / "target/release/erp")
    raise ValueError(
        "could not find an `erp` executable: pass --erp-bin PATH, put `erp` on PATH, or build it in "
        f"{framework_root} (`cargo build --release -p erp-cli --bin erp`)"
    )


def _check_clean_data_only_tree(addon_dir: Path) -> list[Path]:
    """Return all regular files to export; fail loudly on any symlink or forbidden directory."""
    files: list[Path] = []
    if addon_dir.is_symlink():
        raise ValueError(f"addon directory {addon_dir} must not be a symbolic link")
    for root, dirs, filenames in os.walk(addon_dir, followlinks=False):
        rpath = Path(root)
        for d in list(dirs):
            dp = rpath / d
            if dp.is_symlink():
                raise ValueError(f"symbolic link is forbidden inside addon bundle: {dp}")
            if d in FORBIDDEN_BUNDLE_DIRS:
                raise ValueError(f"forbidden directory inside data-only addon bundle: {dp}")
        for fn in filenames:
            fp = rpath / fn
            if fp.is_symlink():
                raise ValueError(f"symbolic link is forbidden inside addon bundle: {fp}")
            files.append(fp)
    return sorted(files)


def cmd_build(args: argparse.Namespace) -> int:
    addon_dir = Path(args.addon_dir).resolve()
    framework_root = Path(args.framework_root).resolve()
    extra_paths = [Path(p) for p in args.extra_addons_path]
    out_dir = Path(args.out_dir).resolve()

    if not addon_dir.is_dir():
        print(f"error: addon directory {addon_dir} does not exist", file=sys.stderr)
        return 2

    try:
        kind, manifest = _detect_addon_kind(addon_dir)
        addons_paths = _combined_addons_paths(addon_dir, framework_root, extra_paths)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    if not args.skip_lint:
        rc = run_lint(addon_dir, framework_root, extra_paths, strict=False)
        if rc != 0:
            print("build aborted: addon-lint reported errors", file=sys.stderr)
            return rc

    addon_name = addon_dir.name
    version = str(manifest.get("version", "0.1.0"))

    if kind == "data-only":
        try:
            files = _check_clean_data_only_tree(addon_dir)
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        dest = out_dir / addon_name
        if args.dry_run:
            print(f"[dry-run] kind=data-only files={len(files)} export={dest}")
            return 0
        if dest.exists():
            shutil.rmtree(dest)
        for src in files:
            rel = src.relative_to(addon_dir)
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
        print(f"exported clean data-only addon ({len(files)} files): {dest}")
        return 0

    # WASM (.erpaddon) build + package
    try:
        erp_bin = _resolve_erp_bin(args.erp_bin, framework_root, args.dry_run)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    addons_path_arg = ",".join(str(p) for p in addons_paths)
    pkg_out = out_dir / f"{addon_name}-{version}.erpaddon"

    build_cmd = [erp_bin, "addon", "build", str(addon_dir), "--target", "wasm", "--addons-path", addons_path_arg]
    if args.target_dir:
        build_cmd += ["--target-dir", str(Path(args.target_dir).resolve())]
    pkg_cmd = [erp_bin, "addon", "package", str(addon_dir), "--addons-path", addons_path_arg, "-o", str(pkg_out)]

    if args.dry_run:
        print(f"[dry-run] kind=wasm output={pkg_out}")
        print(f"  {_shell_cmd(build_cmd)}")
        print(f"  {_shell_cmd(pkg_cmd)}")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    for cmd in (build_cmd, pkg_cmd):
        print(f"+ {_shell_cmd(cmd)}")
        res = subprocess.run(cmd)
        if res.returncode != 0:
            return res.returncode
    print(f"packaged WebAssembly addon: {pkg_out}")
    return 0


# ----------------------------------------------------------------------------------------------- build-assets

def _discover_client_addons(framework_root: Path) -> list[str]:
    addons_dir = _ensure_framework_addons(framework_root)
    found: list[str] = []
    for child in sorted(addons_dir.iterdir()):
        if child.is_dir() and (child / "static" / "client.json").is_file() and ADDON_ID_RE.match(child.name):
            found.append(child.name)
    if "web" not in found:
        raise ValueError(f"no web/static/client.json found under {addons_dir}")
    return ["web"] + [a for a in found if a != "web"]


def _resolve_ui_compiler(explicit: str | None, framework_root: Path, dry_run: bool) -> str:
    if explicit:
        p = Path(explicit)
        if not dry_run and not (p.is_file() and os.access(p, os.X_OK)):
            raise ValueError(f"--erp-ui-compile {p} is not an executable file")
        return str(p)
    env_bin = os.environ.get("ERP_UI_COMPILER")
    if env_bin:
        p = Path(env_bin)
        if dry_run or (p.is_file() and os.access(p, os.X_OK)):
            return str(p)
    for rel in ("target/release/erp-ui-compile", "target/local/erp-ui-compile", "target/debug/erp-ui-compile"):
        cand = framework_root / rel
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    if dry_run:
        return str(framework_root / "target/release/erp-ui-compile")
    raise ValueError(
        "could not find `erp-ui-compile`: set ERP_UI_COMPILER, pass --erp-ui-compile PATH, or build it in "
        f"{framework_root} (`cargo build --release -p erp-ui-compiler-cli --bin erp-ui-compile`)"
    )


def cmd_build_assets(args: argparse.Namespace) -> int:
    framework_root = Path(args.framework_root).resolve()
    script = framework_root / "web" / "scripts" / "build-human-ui.mjs"
    if not script.is_file():
        print(f"error: {script} not found under --framework-root {framework_root}", file=sys.stderr)
        return 2

    try:
        if args.addons == "auto":
            addons = _discover_client_addons(framework_root)
        else:
            addons = [a.strip() for a in args.addons.split(",") if a.strip()]
            if "web" not in addons:
                raise ValueError("--addons must include 'web'")
            if len(set(addons)) != len(addons) or any(not ADDON_ID_RE.match(a) for a in addons):
                raise ValueError(f"invalid or duplicate addon list: {args.addons!r}")
        compiler = _resolve_ui_compiler(args.erp_ui_compile, framework_root, args.dry_run)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    cmd = ["node", str(script), "--addons", ",".join(addons)]
    if args.catalogue:
        cmd += ["--catalogue", str(Path(args.catalogue).resolve())]

    env = dict(os.environ)
    env["ERP_UI_COMPILER"] = compiler
    out_dir: Path | None = None
    if args.out_dir:
        out_dir = Path(args.out_dir).resolve()
        env["ERP_UI_OUTPUT_DIR"] = str(out_dir)

    if args.dry_run:
        env_bits = [f"ERP_UI_COMPILER={shlex.quote(compiler)}"]
        if out_dir is not None:
            env_bits.append(f"ERP_UI_OUTPUT_DIR={shlex.quote(str(out_dir))}")
        print(f"[dry-run] addons={','.join(addons)}")
        print(f"  {' '.join(env_bits)} {_shell_cmd(cmd)}")
        return 0

    print(f"+ ERP_UI_COMPILER={compiler} {_shell_cmd(cmd)}")
    res = subprocess.run(cmd, cwd=framework_root, env=env)
    return res.returncode


# ----------------------------------------------------------------------------------------------- cli

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="erpforall-build-external",
        description="Scaffold, lint, and build custom ERPForAll addons outside the main ERPForAll repository.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="scaffold a standalone external addon repository")
    p_init.add_argument("repo_dir", help="standalone repository directory to create or extend")
    p_init.add_argument("addon", help="technical addon name (letters, digits, underscores)")
    p_init.add_argument("--kind", choices=("data-only", "wasm"), default="data-only")
    p_init.add_argument("--framework-root", help="path to local ERPForAll checkout (written into Cargo.toml and scripts/build.sh)")
    p_init.add_argument("--model", help="initial model name for data-only addons (default: <addon>.item)")
    p_init.add_argument("--summary", help="short addon summary")
    p_init.add_argument("--author", default="Addon Author")
    p_init.add_argument("--license", default="MIT OR Apache-2.0")
    p_init.add_argument("--icon", default="lucide:puzzle")
    p_init.set_defaults(func=cmd_init)

    p_lint = sub.add_parser("lint", help="lint an external addon against the framework's core addons")
    p_lint.add_argument("addon_dir", help="path to the external addon folder")
    p_lint.add_argument("--framework-root", required=True, help="path to the ERPForAll checkout")
    p_lint.add_argument("--extra-addons-path", action="append", default=[], help="additional addon parent directory (repeatable)")
    p_lint.add_argument("--strict", action="store_true", help="treat warnings as errors")
    p_lint.set_defaults(func=cmd_lint)

    p_build = sub.add_parser("build", help="lint and build/export an external addon (auto-detects data-only vs wasm)")
    p_build.add_argument("addon_dir", help="path to the external addon folder")
    p_build.add_argument("--framework-root", required=True, help="path to the ERPForAll checkout")
    p_build.add_argument("--extra-addons-path", action="append", default=[], help="additional addon parent directory (repeatable)")
    p_build.add_argument("--erp-bin", help="path to the erp executable (for wasm builds)")
    p_build.add_argument("--out-dir", default="dist", help="output directory for the clean bundle or .erpaddon archive (default: ./dist)")
    p_build.add_argument("--target-dir", help="optional Cargo target directory passed to `erp addon build`")
    p_build.add_argument("--skip-lint", action="store_true", help="skip addon-lint.py before building")
    p_build.add_argument("--dry-run", action="store_true", help="print commands/export plan without building")
    p_build.set_defaults(func=cmd_build)

    p_assets = sub.add_parser("build-assets", help="fast client assets-only rebuild via web/scripts/build-human-ui.mjs")
    p_assets.add_argument("--framework-root", required=True, help="path to the ERPForAll checkout")
    p_assets.add_argument("--addons", default="auto", help="'auto' (discover all static/client.json) or comma-separated list starting with web")
    p_assets.add_argument("--erp-ui-compile", help="path to the erp-ui-compile binary")
    p_assets.add_argument("--out-dir", help="output directory (passed as absolute ERP_UI_OUTPUT_DIR)")
    p_assets.add_argument("--catalogue", help="optional translation catalogue JSON passed to build-human-ui.mjs")
    p_assets.add_argument("--dry-run", action="store_true", help="print environment and command without executing")
    p_assets.set_defaults(func=cmd_build_assets)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
