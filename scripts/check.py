#!/usr/bin/env python3
"""Validate every skills/*/SKILL.md. Python 3.11+, standard library only.

Checks per skill: frontmatter between '---' lines, one `key: value` per line and each key once, with `name`
and `description`; both must read the same to a YAML parser (unquoted, they may not contain ' #' or ': ' or
start with a YAML syntax character; otherwise wrap them in "..."); name equals the directory name and is
lowercase-hyphen (at most 64 characters); description is 1..1024 characters; a final `## Sources` section
whose list items are repo-relative paths; with --source <checkout> every listed path must exist there, and
every `something.md` page named in backticks must exist in the checkout's docs/addon-guide/. With
--public-source <checkout> (the public repository, which has no docs/addon-guide/) every listed path outside
docs/addon-guide/ must exist there. Without either, the existence checks are skipped (and reported).
A hygiene scan fails on e-mail addresses, *.internal/*.lan/*.local host names, attribution lines, and any
extra pattern given with --forbid.

Usage: scripts/check.py [--source PATH | --public-source PATH] [--skills DIR] [--forbid FILE]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
# Generic hygiene patterns; a maintainer can add private words (host names, team names) with --forbid FILE,
# one regular expression per line, kept outside the repository.
FORBIDDEN = [r"co-authored-by", r"generated with", r"[\w.+-]+@[\w-]+\.[\w.-]+", r"\b[\w-]+\.(?:internal|lan|local)\b"]
PAGE_RE = re.compile(r"`([a-z0-9][a-z0-9_-]*\.md)`")
YAML_SYNTAX = frozenset(",[]{}#&*!|>%@`")  # characters that cannot start an unquoted YAML value


def split_frontmatter(text: str) -> tuple[dict[str, str] | None, str]:
    """Split off the '---' frontmatter. Values are returned as written; read them with frontmatter_value."""
    fm, body, _ = parse_frontmatter(text)
    return fm, body


def parse_frontmatter(text: str) -> tuple[dict[str, str] | None, str, str | None]:
    """Like split_frontmatter, plus why the frontmatter is refused: (fm, body, problem)."""
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return None, text, "missing (must start on line 1 with ---)"
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            fm: dict[str, str] = {}
            for n, ln in enumerate(lines[1:i], start=2):
                if not ln.strip():
                    continue
                m = re.match(r"^([A-Za-z_-]+):(.*)$", ln)
                if not m:
                    problem = "not a `key: value` line (keep each value on one line)"
                elif m.group(1) in fm:  # YAML refuses a repeated key (or keeps only one value)
                    problem = f"duplicate key {m.group(1)!r}"
                elif m.group(2).strip() and not m.group(2).startswith(" "):
                    problem = "needs a space after the colon"
                elif re.search(r"\t[ \t]*\r?$", ln):  # PyYAML refuses the whole frontmatter
                    problem = "ends with a tab, which YAML refuses; remove the trailing whitespace"
                else:
                    fm[m.group(1)] = m.group(2).strip()
                    continue
                return None, text, f"malformed: line {n}: {problem}"
            return fm, "\n".join(lines[i + 1:]), None
    return None, text, "malformed: not closed by a '---' line"


def frontmatter_value(raw: str) -> tuple[str, str | None]:
    """Read a one-line frontmatter value as a YAML parser does: (text, problem).

    problem is None when YAML reads exactly `text`; otherwise it says why YAML reads something else
    (a comment, a nested mapping, syntax, escapes). Only unquoted and "double-quoted" values are understood.
    """
    if raw.startswith('"'):
        inner = raw[1:-1]
        if len(raw) < 2 or not raw.endswith('"') or '"' in inner or "\\" in inner:
            return raw.strip('"'), 'must be one "..." that closes at the end of the line, without \\ or another " inside'
        return inner, None
    if raw.startswith("'"):
        return raw, "is single-quoted; use double quotes"
    if raw[:1] in YAML_SYNTAX or (raw[:1] in ("-", "?", ":") and raw[1:2] in ("", " ", "\t")):
        return raw, f"starts with {raw[0]!r}, which YAML reads as syntax; wrap the value in double quotes"
    if re.search(r"[ \t]#", raw):
        return raw, "contains ' #', which YAML reads as the start of a comment (the rest is dropped); wrap the value in double quotes"
    if re.search(r":(?:[ \t]|$)", raw):
        return raw, "contains ': ' or ends with ':', which YAML reads as a nested mapping; wrap the value in double quotes"
    return raw, None


def sources_of(body: str) -> list[str] | None:
    idx = [m.start() for m in re.finditer(r"^## Sources\s*$", body, re.M)]
    if len(idx) != 1:
        return None
    tail = body[idx[0]:].split("\n")[1:]
    if any(re.match(r"^#{1,6} ", ln) for ln in tail):
        return None  # Sources must be the last section
    return [m.group(1).strip().strip("`") for ln in tail if (m := re.match(r"^- (.+)$", ln))]


def check_skill(
    skill_dir: Path,
    source: Path | None,
    forbidden: re.Pattern[str] | None = None,
    *,
    public_source: Path | None = None,
) -> list[str]:
    errs: list[str] = []
    md = skill_dir / "SKILL.md"
    if not md.is_file():
        return [f"{skill_dir.name}: SKILL.md missing"]
    text = md.read_text(encoding="utf-8")
    fm, body, problem = parse_frontmatter(text)
    tag = skill_dir.name
    if fm is None:
        return [f"{tag}: frontmatter {problem}"]
    values: dict[str, str] = {}
    for key in ("name", "description"):
        values[key], problem = frontmatter_value(fm.get(key, ""))
        if problem:
            errs.append(f"{tag}: {key} {problem}")
    name, desc = values["name"], values["description"]
    if name != skill_dir.name:
        errs.append(f"{tag}: name {name!r} does not match the directory")
    if not NAME_RE.match(name) or len(name) > 64:
        errs.append(f"{tag}: name {name!r} must be lowercase letters, digits and hyphens, at most 64 characters")
    if not desc:
        errs.append(f"{tag}: description missing")
    elif len(desc) > 1024:
        errs.append(f"{tag}: description is {len(desc)} characters (max 1024)")
    elif len(desc) < 40:
        errs.append(f"{tag}: description is too short to say when to use the skill")
    if not body.strip().startswith("# "):
        errs.append(f"{tag}: body should start with a '# Title' heading")
    srcs = sources_of(body)
    if srcs is None:
        errs.append(f"{tag}: needs exactly one '## Sources' section, and it must be the last section")
    elif not srcs:
        errs.append(f"{tag}: Sources list is empty")
    pattern = forbidden or re.compile("|".join(FORBIDDEN), re.I)
    for m in pattern.finditer(text):
        errs.append(f"{tag}: forbidden text {m.group(0)!r}")
    if source is not None:
        for s in srcs or []:
            if s.startswith("/") or ".." in Path(s).parts:
                errs.append(f"{tag}: source {s!r} must be a repo-relative path")
            elif not (source / s).is_file():
                errs.append(f"{tag}: source {s!r} does not exist in {source}")
        guide = source / "docs" / "addon-guide"
        for page in sorted(set(PAGE_RE.findall(body))):
            if not (guide / page).is_file():
                errs.append(f"{tag}: names guide page {page!r}, which does not exist in {guide}")
    if public_source is not None:
        for s in srcs or []:
            if s.startswith("/") or ".." in Path(s).parts:
                errs.append(f"{tag}: source {s!r} must be a repo-relative path")
            elif s.startswith("docs/addon-guide/"):
                continue  # internal guide pages are not exported to the public source tree
            elif not (public_source / s).is_file():
                errs.append(f"{tag}: public source {s!r} does not exist in {public_source}")
    return errs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--source", type=Path, help="checkout of the full ERPForAll source repository")
    ap.add_argument("--public-source", type=Path, help="checkout of the public IndoERP/ERPForAll repository (verifies non-guide source paths)")
    ap.add_argument("--skills", type=Path, default=ROOT / "skills")
    ap.add_argument("--forbid", type=Path, help="file of extra regular expressions (one per line) that must not appear")
    a = ap.parse_args(argv)
    if a.source is not None and not a.source.is_dir():
        print(f"error: --source {a.source} is not a directory", file=sys.stderr)
        return 2
    if a.public_source is not None and not a.public_source.is_dir():
        print(f"error: --public-source {a.public_source} is not a directory", file=sys.stderr)
        return 2
    dirs = sorted(p for p in a.skills.iterdir() if p.is_dir()) if a.skills.is_dir() else []
    if not dirs:
        print(f"error: no skills found in {a.skills}", file=sys.stderr)
        return 2
    extra = [ln.strip() for ln in a.forbid.read_text().splitlines() if ln.strip()] if a.forbid else []
    forbidden = re.compile("|".join(FORBIDDEN + extra), re.I)
    errs: list[str] = []
    for d in dirs:
        errs += check_skill(d, a.source, forbidden, public_source=a.public_source)
    for e in errs:
        print(f"ERROR {e}")
    if a.source:
        note = ""
    elif a.public_source:
        note = " (public code/addon sources verified; internal docs/addon-guide/ skipped)"
    else:
        note = " (source paths NOT verified: pass --source or --public-source)"
    print(f"{len(dirs)} skill(s) checked, {len(errs)} error(s){note}")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
