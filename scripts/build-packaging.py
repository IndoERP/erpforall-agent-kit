#!/usr/bin/env python3
"""Generate the per-agent packaging files from the one source, skills/*/SKILL.md.

Writes:
  .claude-plugin/plugin.json        Claude Code plugin manifest (skills/ at the repo root is the default location)
  .claude-plugin/marketplace.json   Claude Code marketplace catalog listing this one plugin
  templates/AGENTS.md.snippet       skill index for agents without a skills mechanism ({{KIT}} = checkout path)

Codex CLI and Antigravity / Gemini CLI read the same skills/<name>/SKILL.md folders directly, so they need
no generated files: install.sh links or copies the folders into their discovery directories.

Usage: scripts/build-packaging.py [--check]   (--check exits 1 if a generated file is out of date)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check import frontmatter_value, split_frontmatter  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = "erpforall-agent-kit"
DESCRIPTION = "Skills and small tools that help AI coding agents build ERPForAll addons correctly."


def skills() -> list[tuple[str, str]]:
    out = []
    for d in sorted((ROOT / "skills").iterdir()):
        if (d / "SKILL.md").is_file():
            fm, _ = split_frontmatter((d / "SKILL.md").read_text(encoding="utf-8"))
            if fm is None:
                raise SystemExit(f"{d.name}: bad frontmatter (run scripts/check.py)")
            out.append((frontmatter_value(fm["name"])[0], frontmatter_value(fm["description"])[0]))
    return out


def generate() -> dict[str, str]:
    version = (ROOT / "VERSION").read_text().strip()
    plugin = {
        "name": PLUGIN,
        "version": version,
        "description": DESCRIPTION,
        "author": {"name": "ERPForAll contributors"},
        "license": "MIT OR Apache-2.0",
        "keywords": ["erpforall", "addons", "erp", "skills"],
    }
    market = {
        "name": PLUGIN,
        "description": DESCRIPTION,
        "owner": {"name": "ERPForAll contributors"},
        "plugins": [{"name": PLUGIN, "source": "./", "description": DESCRIPTION}],
    }
    lines = [
        "## ERPForAll addon development",
        "",
        "Before writing or changing an ERPForAll addon, read the matching skill file (each starts with a",
        "short procedure and ends with its sources). The skills live in `{{KIT}}/skills/`.",
        "Start with `{{KIT}}/skills/erpforall-development-patterns/SKILL.md` for the reuse-or-extend decision before adding new surfaces.",
        "Use `erpforall-functional-implementation` for rollouts and `erpforall-data-migration` for migrations from another system.",
        "",
    ]
    for name, desc in skills():
        lines.append(f"- `{{{{KIT}}}}/skills/{name}/SKILL.md`: {desc}")
    lines += [
        "",
        "Tools (Python 3.10+): `python3 {{KIT}}/tools/new-addon.py <name> --dest addons` scaffolds a data-only",
        "addon; `python3 {{KIT}}/tools/addon-lint.py addons/<name> --addons-path addons` checks one;",
        "`python3 {{KIT}}/tools/addon-graph.py context \"<task>\"` lists what your addons define before you write against it;",
        "`python3 {{KIT}}/tools/test-levels.py basic|normal|advanced` runs a test level in a checkout of the framework;",
        "`python3 {{KIT}}/tools/build-external.py init|lint|build|build-assets` scaffolds/builds standalone external addons and client assets.",
        "If a skill does not cover something, say so; do not invent APIs, XML attributes or CLI flags.",
        "A guide page a skill names, such as `views.md`, is at",
        "https://indoerp.github.io/ERPForAll/en/next/developer/addon-guide/views/ (page name without `.md`). That site",
        "describes unreleased code; for the revision the kit was checked against, follow the code paths in the",
        "skill's Sources (`docs/addon-guide/` exists only in the internal source tree).",
        "",
    ]
    return {
        ".claude-plugin/plugin.json": json.dumps(plugin, indent=2) + "\n",
        ".claude-plugin/marketplace.json": json.dumps(market, indent=2) + "\n",
        "templates/AGENTS.md.snippet": "\n".join(lines),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    stale = []
    for rel, text in generate().items():
        p = ROOT / rel
        if a.check:
            if not p.is_file() or p.read_text(encoding="utf-8") != text:
                stale.append(rel)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
            print(f"wrote {rel}")
    if stale:
        print("out of date (run scripts/build-packaging.py): " + ", ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
