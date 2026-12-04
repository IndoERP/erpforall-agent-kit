#!/usr/bin/env python3
"""Static checks for an ERPForAll addon directory. Python 3.10+, standard library only (a subset TOML reader replaces tomllib on 3.10).

It catches mistakes an AI coding agent (or a person) commonly makes before the addon is
installed. It does not replace installing the addon: the framework's loader is the authority.

Checks (E = error, W = warning):
  manifest   manifest.toml parses; unknown keys (E); data/demo entries exist, are inside the addon,
             are .xml/.csv, are not listed twice (W); shipped files in data/ security/ views/ demo/ that
             the manifest does not list (E; W for a .csv whose header has no id column and whose name is
             not a model); depends lacks "base" (W); in an addon without Cargo.toml: files the data-only
             allowlist refuses and native hooks (W).
  models     models/*.toml keys and types as documented for data-only addons (E).
  access     security/ir.access.csv header, column count per row, operation letters (E),
             duplicate ids (E), model references that the addon does not define (E).
  xml        well-formed, no DOCTYPE, root element <erp> (legacy <odoo>/<openerp>/<data> W), only the
             documented elements and <record> attributes (E).
  ids        ref="..." / ref('...') / menu action= used before the record is defined in this addon (E);
             an id reused for another model (E); an id defined twice for the same model (W), except an
             update: a <record> after a <menuitem> or a CSV row, or a demo file after a data file;
             references to modules outside depends and their dependencies (W).
  views      view `model` / action `res_model` not defined by the addon or (when the dependencies can
             be found with --addons-path) by its dependencies (E, or W when unverifiable); view root
             types and the addon that publishes each one (E, or W when dependencies are not found);
             translated attributes used as inheritance
             selectors (E); fields used by a view of a locally declared model that the model does not
             declare (W).
  native     for an addon with Cargo.toml: erp-* crates other than erp-sdk and erp-addon-* in any
             dependency table, target-specific ones included (E; erp-testkit is allowed in
             [dev-dependencies]), as scripts/check-layers.py rule 1 with its scoped exceptions;
             erp_sdk::addon!(name, depends) matches the directory and the manifest (W).

Usage: addon-lint.py [--addons-path DIR]... [--strict] <addon-dir>
Exit status: 0 no errors, 1 errors (or warnings with --strict), 2 usage error.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
import xml.etree.ElementTree as ET
from xml.parsers import expat
from dataclasses import dataclass
from pathlib import Path

# ----------------------------------------------------------------------------------------------- toml
# tomllib exists from Python 3.11; build hosts may run 3.10. `toml_loads` uses tomllib when importable and
# otherwise `_mini_toml`, a reader for the subset the repository's Cargo.toml, manifest.toml and models/*.toml
# use: tables, arrays of tables, dotted keys, strings (basic, literal, multi-line), integers, floats, booleans,
# arrays and inline tables. Anything else (dates, hex, bare syntax it does not know) raises TomlError.

try:
    import tomllib as _tomllib
except ImportError:  # Python 3.10
    _tomllib = None


class TomlError(ValueError):
    pass


_ESC = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", '"': '"', "\\": "\\"}
_KEY = re.compile(r'\s*(?:([A-Za-z0-9_-]+)|"((?:\\.|[^"\\])*)"|\'([^\']*)\')\s*')
_NUM = re.compile(r"[+-]?(?:0|[1-9](?:_?\d)*)(?:\.\d(?:_?\d)*)?(?:[eE][+-]?\d(?:_?\d)*)?(?![\w.:-])")


class _Reader:
    def __init__(self, text: str) -> None:
        self.s, self.i = text, 0

    def err(self, msg: str) -> TomlError:
        return TomlError(f"{msg} (line {self.s.count(chr(10), 0, self.i) + 1})")

    def ws(self, newlines: bool = False) -> None:
        while self.i < len(self.s):
            c = self.s[self.i]
            if c in " \t" or (newlines and c in "\r\n"):
                self.i += 1
            elif c == "#" and (newlines or True):
                while self.i < len(self.s) and self.s[self.i] != "\n":
                    self.i += 1
            else:
                break

    def key(self) -> list[str]:
        parts = []
        while True:
            m = _KEY.match(self.s, self.i)
            if not m:
                raise self.err("unsupported key")
            if m.group(1) is not None:
                parts.append(m.group(1))
            elif m.group(2) is not None:
                parts.append(self.unescape(m.group(2)))
            else:
                parts.append(m.group(3))
            self.i = m.end()
            if self.s.startswith(".", self.i):
                self.i += 1
                continue
            return parts

    def unescape(self, raw: str) -> str:
        out, i = [], 0
        while i < len(raw):
            c = raw[i]
            if c != "\\":
                out.append(c); i += 1
                continue
            n = raw[i + 1:i + 2]
            if n in _ESC:
                out.append(_ESC[n]); i += 2
            elif n in ("u", "U"):
                w = 4 if n == "u" else 8
                out.append(chr(int(raw[i + 2:i + 2 + w], 16))); i += 2 + w
            else:
                raise self.err(f"unsupported escape \\{n}")
        return "".join(out)

    def value(self):
        s, i = self.s, self.i
        if s.startswith('"""', i):
            j = s.find('"""', i + 3)
            while j >= 0 and s[j - 1] == "\\":
                j = s.find('"""', j + 1)
            if j < 0:
                raise self.err("unterminated string")
            body = s[i + 3:j]
            self.i = j + 3
            if body.startswith("\r\n"):
                body = body[2:]
            elif body.startswith("\n"):
                body = body[1:]
            if re.search(r"\\\s*\n", body):
                body = re.sub(r"\\[ \t]*\r?\n\s*", "", body)
            return self.unescape(body)
        if s.startswith("'''", i):
            j = s.find("'''", i + 3)
            if j < 0:
                raise self.err("unterminated string")
            body = s[i + 3:j]
            self.i = j + 3
            return body[1:] if body.startswith("\n") else body
        if s.startswith('"', i):
            m = re.compile(r'"((?:\\.|[^"\\\n])*)"').match(s, i)
            if not m:
                raise self.err("unterminated string")
            self.i = m.end()
            return self.unescape(m.group(1))
        if s.startswith("'", i):
            m = re.compile(r"'([^'\n]*)'").match(s, i)
            if not m:
                raise self.err("unterminated string")
            self.i = m.end()
            return m.group(1)
        if s.startswith("[", i):
            self.i += 1
            out: list = []
            while True:
                self.ws(True)
                if s.startswith("]", self.i):
                    self.i += 1
                    return out
                out.append(self.value())
                self.ws(True)
                if s.startswith(",", self.i):
                    self.i += 1
                elif not s.startswith("]", self.i):
                    raise self.err("expected , or ] in array")
        if s.startswith("{", i):
            self.i += 1
            tbl: dict = {}
            while True:
                self.ws()
                if s.startswith("}", self.i):
                    self.i += 1
                    return tbl
                k = self.key()
                self.ws()
                if not s.startswith("=", self.i):
                    raise self.err("expected = in inline table")
                self.i += 1
                self.ws()
                _set(tbl, k, self.value(), self)
                self.ws()
                if s.startswith(",", self.i):
                    self.i += 1
                elif not s.startswith("}", self.i):
                    raise self.err("expected , or } in inline table")
        for word, val in (("true", True), ("false", False)):
            if s.startswith(word, i) and not re.match(r"[\w-]", s[i + len(word):i + len(word) + 1] or " "):
                self.i += len(word)
                return val
        m = _NUM.match(s, i)
        if m and not re.match(r"\d{4}-\d\d", s[i:i + 7]):
            self.i = m.end()
            t = m.group().replace("_", "")
            return float(t) if re.search(r"[.eE]", t) else int(t)
        raise self.err(f"unsupported value `{s[i:i + 20].splitlines()[0] if s[i:i + 20] else ''}`")


def _set(tbl: dict, key: list[str], value, rd: _Reader) -> None:
    for k in key[:-1]:
        tbl = tbl.setdefault(k, {})
        if not isinstance(tbl, dict):
            raise rd.err("key path crosses a non-table")
    if key[-1] in tbl:
        raise rd.err(f"duplicate key {key[-1]}")
    tbl[key[-1]] = value


def _mini_toml(text: str) -> dict:
    rd = _Reader(text)
    root: dict = {}
    cur = root
    while True:
        rd.ws(True)
        if rd.i >= len(text):
            return root
        if text.startswith("[[", rd.i):
            rd.i += 2
            k = rd.key()
            if not text.startswith("]]", rd.i):
                raise rd.err("expected ]]")
            rd.i += 2
            tbl = root
            for p in k[:-1]:
                tbl = tbl.setdefault(p, {})
                if isinstance(tbl, list):
                    tbl = tbl[-1]
            arr = tbl.setdefault(k[-1], [])
            if not isinstance(arr, list):
                raise rd.err("array of tables clashes with a table")
            cur = {}
            arr.append(cur)
        elif text.startswith("[", rd.i):
            rd.i += 1
            k = rd.key()
            if not text.startswith("]", rd.i):
                raise rd.err("expected ]")
            rd.i += 1
            tbl = root
            for p in k:
                tbl = tbl.setdefault(p, {})
                if isinstance(tbl, list):
                    tbl = tbl[-1]
                if not isinstance(tbl, dict):
                    raise rd.err("table clashes with a value")
            cur = tbl
        else:
            k = rd.key()
            rd.ws()
            if not text.startswith("=", rd.i):
                raise rd.err("expected =")
            rd.i += 1
            rd.ws()
            _set(cur, k, rd.value(), rd)
        rd.ws()
        if rd.i < len(text) and text[rd.i] not in "\r\n":
            raise rd.err("unexpected text after a value")


def toml_loads(text: str) -> dict:
    """tomllib when available, else the subset reader; both raise TomlError on bad or unsupported input."""
    if _tomllib is not None:
        try:
            return _tomllib.loads(text)
        except _tomllib.TOMLDecodeError as e:
            raise TomlError(str(e)) from e
    try:
        return _mini_toml(text)
    except (IndexError, KeyError, ValueError) as e:
        raise TomlError(str(e)) from e


# crates/erp-modules/src/manifest.rs RawManifest (deny_unknown_fields). post_load is read there but refused
# ("post_load is not supported"), so it stays unknown here.
MANIFEST_KEYS = {
    "name", "technical_name", "summary", "description", "version", "license", "author", "website",
    "category", "sequence", "application", "depends", "data", "demo", "required_migrations",
    "auto_install", "countries", "excludes", "installable", "icon", "pre_init_hook", "post_init_hook",
    "uninstall_hook", "exact_only", "external_dependencies", "wasm", "extra",
}
MODEL_KEYS = {"name", "extend", "inherit", "description", "order", "rec_name", "table", "transient",
              "abstract", "field", "key", "company_access", "audit_reads", "transient_max_age_seconds",
              "transient_max_count"}  # company_access: seen in sample_library
FIELD_TYPES = {"boolean", "integer", "bigint", "float", "monetary", "char", "text", "html", "selection",
               "date", "datetime", "date_range", "datetime_range", "json", "many2one", "one2many", "many2many"}
FIELD_KEYS = {"name", "type", "string", "help", "required", "readonly", "store", "copy", "groups",
              "index", "default", "related", "size", "digits", "currency_field", "selection",
              "selection_add", "comodel", "inverse", "relation", "column1", "column2", "ondelete",
              "domain", "context", "check_company", "collation", "bounds"}
RELATIONAL = {"many2one", "one2many", "many2many"}
ROOTS_OK = {"erp"}
ROOTS_LEGACY = {"odoo", "openerp", "data"}
CONTAINERS = {"erp", "odoo", "openerp", "data"}
TOP_ELEMENTS = {"record", "template", "asset", "menuitem", "delete", "function"}
RECORD_ATTRS = ("id", "model", "forcecreate", "protect", "uid", "context")  # crates/erp-data/src/xml/convert.rs
# View types admitted for module data (addons/base/src/ir_ui_view/type_admission.rs,
# crates/erp-views/src/view_type_publication.rs require_key_for): list, form and search always, any other
# only when its owner addon is a dependency. Owners: crates/erp-views/src/registry.rs; published by
# addons/web/src/lib.rs view_type_contributions and addons/web_map/src/lib.rs.
CORE_VIEW_ROOTS = {"list", "form", "search"}
VIEW_TYPE_OWNERS = {"kanban": "web", "graph": "web", "pivot": "web", "calendar": "web",
                    "hierarchy": "web", "activity": "web", "map": "web_map"}
# Addons every registry links without a folder: base_data declares ir.model.data
# (crates/erp-data/src/model_data.rs ADDON, added by compose in crates/erp-modules/src/system.rs).
CODE_DECLARED_ADDONS = {"base_data"}
# Scoped exceptions of rule 1 in the framework's scripts/check-layers.py:
# (addon directory, Cargo package, dependency, section).
LAYER_EXCEPTIONS = {("uom", "erp-addon-uom", "erp-modules", "dependencies")}
DATA_ONLY_HOOKS = ("pre_init_hook", "post_init_hook", "uninstall_hook")  # system.rs data_only_refusal
README_SUFFIXES = {"", ".md", ".rst", ".txt"}  # system.rs check_addon_dir: README files, top level only
TRANSLATED_ATTRS = ("string", "help", "placeholder", "confirm", "title")
POSITIONS = {"inside", "after", "before", "replace", "attributes", "move"}
BUILTIN_FIELDS = {"id", "display_name", "create_uid", "create_date", "write_uid", "write_date"}
REF_CALL = re.compile(r"""\bref\(\s*['"]([^'"]+)['"]\s*\)""")
MODEL_ATTR = re.compile(r"#\[\s*model\((.*?)\)\s*\]", re.S)
NAME_IN_ATTR = re.compile(r"""\bname\s*=\s*"([^"]+)\"""")
EXTEND_ATTR = re.compile(r"#\[\s*extend\(\s*([A-Za-z_][A-Za-z0-9_:]*)")
ADDON_MACRO = re.compile(r"erp_sdk::addon!\s*\((.*?)\)\s*;", re.S)


@dataclass
class Finding:
    level: str  # "E" or "W"
    path: str
    line: int | None
    msg: str

    def __str__(self) -> str:
        loc = self.path + (f":{self.line}" if self.line else "")
        return f"{loc}: {self.level}: {self.msg}"


class _El:
    """Minimal element with the line it starts on (ElementTree does not keep lines)."""

    def __init__(self, tag: str, attrib: dict, lineno: int):
        self.tag, self.attrib, self.lineno = tag, attrib, lineno
        self.children: list[_El] = []
        self.text = ""

    def get(self, key: str, default=None):
        return self.attrib.get(key, default)

    def __iter__(self):
        return iter(self.children)

    def __len__(self):
        return len(self.children)

    def __getitem__(self, i):
        return self.children[i]

    def iter(self):
        yield self
        for c in self.children:
            yield from c.iter()


def parse_xml(path: Path) -> _El:
    text = path.read_text(encoding="utf-8")
    if re.search(r"<!DOCTYPE", text):
        raise ET.ParseError("DOCTYPE is not allowed in data files")
    stack: list[_El] = []
    root: list[_El] = []
    parser = expat.ParserCreate()

    def start(tag, attrs):
        el = _El(tag, dict(attrs), parser.CurrentLineNumber)
        (stack[-1].children if stack else root).append(el)
        stack.append(el)

    parser.StartElementHandler = start
    parser.EndElementHandler = lambda tag: stack.pop()
    parser.CharacterDataHandler = lambda data: stack[-1].__setattr__("text", stack[-1].text + data) if stack else None
    try:
        parser.Parse(text.encode("utf-8"), True)
    except expat.ExpatError as e:
        err = ET.ParseError(str(e))
        err.position = (e.lineno, e.offset)
        raise err from e
    return root[0]


def tech(model: str) -> str:
    return model.replace(".", "_")


@dataclass
class Definition:
    """One definition of a local id: element kind, the model the loader binds, manifest list, file, line."""
    kind: str  # record, menuitem, template, asset or csv
    model: str
    part: str  # data or demo
    file: str  # path relative to the addon
    line: int | None


def csv_model(filename: str) -> str:
    """Model of a CSV data file: the name without extension, up to the first '-' (crates/erp-data/src/csv.rs)."""
    return Path(filename).stem.split("-", 1)[0]


def csv_header_lacks_id(path: Path) -> bool:
    """True when the header (first line that is not blank or a '#' directive) is readable and has no id column."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    for line in text.lstrip("\ufeff").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            return "id" not in next(csv.reader([line]))
    return False


def is_readme(f: Path) -> bool:
    return f.name.startswith("README") and f.suffix in README_SUFFIXES


class Linter:
    def __init__(self, addon: Path, addons_paths: list[Path]):
        self.dir = addon.resolve()
        self.name = self.dir.name
        self.paths = addons_paths
        self.findings: list[Finding] = []
        self.manifest: dict = {}
        self.local_models: dict[str, dict] = {}  # model -> {"fields": set|None, "toml": bool, "extend": bool}
        self.defined: dict[str, tuple[str, int | None]] = {}  # local id -> (file, line)
        self.defined_order: list[str] = []
        self.model_refs: list[tuple[str, str, int | None]] = []  # (model, file, line)
        self.ext_modules_used: dict[str, tuple[Path, int | None]] = {}
        self.definitions: dict[str, list[Definition]] = {}
        self.part = "data"  # manifest list of the file being read
        self._closure_cache: tuple[set[str], list[str]] | None = None
        self.unlisted_csv: list[tuple[Path, str, str]] = []  # (file, rel, manifest list): header has no id

    # -- helpers --------------------------------------------------------------------------
    def add(self, level: str, path: Path | str, line: int | None, msg: str) -> None:
        rel = str(path)
        if isinstance(path, Path):
            try:
                rel = str(path.relative_to(self.dir.parent))
            except ValueError:
                rel = str(path)
        self.findings.append(Finding(level, rel, line, msg))

    @property
    def native(self) -> bool:
        return (self.dir / "Cargo.toml").is_file()

    # -- manifest -------------------------------------------------------------------------
    def check_manifest(self) -> None:
        mpath = self.dir / "manifest.toml"
        if not mpath.is_file():
            self.add("E", mpath, None, "manifest.toml is missing")
            return
        try:
            self.manifest = toml_loads(mpath.read_text(encoding="utf-8"))
        except (TomlError, UnicodeDecodeError) as e:
            self.add("E", mpath, None, f"manifest.toml does not parse: {e}")
            return
        for key in self.manifest:
            if key not in MANIFEST_KEYS:
                self.add("E", mpath, None, f"unknown manifest key {key!r} (unknown keys are refused unless under [extra])")
        for key in ("data", "demo", "depends"):
            val = self.manifest.get(key, [])
            if not isinstance(val, list) or not all(isinstance(v, str) for v in val):
                self.add("E", mpath, None, f"{key} must be a list of strings")
                self.manifest[key] = []
        if "name" not in self.manifest:
            self.add("W", mpath, None, "no name key")
        depends = self.manifest.get("depends", [])
        if self.name != "base" and "base" not in depends:
            self.add("W", mpath, None, 'depends does not list "base"')
        for key in ("data", "demo"):
            seen: set[str] = set()
            for rel in self.manifest.get(key, []):
                p = (self.dir / rel).resolve()
                if rel in seen:
                    self.add("W", mpath, None, f"{key} lists {rel} twice (it would load twice)")
                seen.add(rel)
                if self.dir not in p.parents:
                    self.add("E", mpath, None, f"{key} path {rel} is outside the addon")
                elif not p.is_file():
                    self.add("E", mpath, None, f"{key} lists {rel}, which does not exist")
                elif p.suffix.lower() not in (".xml", ".csv") and not self.native:
                    self.add("E", mpath, None, f"{key} file {rel} is not .xml or .csv (data-only addons allow only those)")
        listed = set(self.manifest.get("data", [])) | set(self.manifest.get("demo", []))
        for folder, key in (("data", "data"), ("security", "data"), ("views", "data"), ("demo", "demo")):
            d = self.dir / folder
            if not d.is_dir():
                continue
            for f in sorted(d.rglob("*")):
                if f.is_file() and f.suffix.lower() in (".xml", ".csv"):
                    rel = f.relative_to(self.dir).as_posix()
                    if rel in listed:
                        continue
                    if f.suffix.lower() == ".csv" and csv_header_lacks_id(f):
                        self.unlisted_csv.append((f, rel, key))  # graded once the models are known
                    else:
                        self.add("E", f, None, f"{rel} is not listed in manifest {key} (it would never load)")
        if not self.native:
            for hook in DATA_ONLY_HOOKS:
                if hook in self.manifest:
                    self.add("W", mpath, None, f"manifest.toml declares {hook}: a hook needs native code, "
                                               "so the addon would not be offered as a data-only addon")
            allowed_dirs = {"models", "views", "data", "demo", "security"}
            for f in sorted(self.dir.rglob("*")):
                rel = f.relative_to(self.dir)
                if f.is_symlink():
                    self.add("W", f, None, "symlink: the addon would not be offered as a data-only addon")
                elif f.is_file() and len(rel.parts) > 1 and rel.parts[0] in allowed_dirs:
                    ok = f.suffix.lower() in (".xml", ".csv") or (rel.parts[0] == "models" and f.suffix == ".toml")
                    if not ok:
                        self.add("W", f, None, "file kind not allowed in a data-only addon")
                elif f.is_file() and len(rel.parts) == 1 and f.name != "manifest.toml" and not is_readme(f):
                    self.add("W", f, None, "file kind not allowed in a data-only addon")
                elif f.is_file() and len(rel.parts) > 1 and rel.parts[0] not in allowed_dirs:
                    self.add("W", f, None, f"{rel.parts[0]}/ is not a data-only addon folder (static/, migrations/, ... need a native addon)")

    def check_unlisted_csv(self) -> None:
        """An unlisted CSV without id column: a data file when its name is a model (the loader reads it on first
        install and skips it only on upgrade, crates/erp-data/src/csv.rs), otherwise possibly not a data file."""
        if not self.unlisted_csv:
            return
        models = {m for m in self.local_models if not m.startswith("?")} | self._dependency_models()[0]
        for f, rel, key in self.unlisted_csv:
            model = csv_model(f.name)
            if "." in model or model in models:
                self.add("E", f, None, f"{rel} is not listed in manifest {key} (it would never load)")
            else:
                self.add("W", f, None, f"{rel} is not listed in manifest {key}, so it is never loaded; its header has no "
                                       f"'id' column and its name is not a known model, so it may not be a data file "
                                       f"(ignore this when code reads it, for example a file the binary embeds)")

    # -- models ---------------------------------------------------------------------------
    def check_models(self) -> None:
        mdir = self.dir / "models"
        if mdir.is_dir():
            for f in sorted(mdir.iterdir()):
                if f.suffix != ".toml" or not f.is_file():
                    if f.name.upper().startswith("README"):
                        continue
                    self.add("W", f, None, "only regular *.toml files may sit in models/")
                    continue
                self._check_model_file(f)
        for f in sorted((self.dir / "src").rglob("*.rs")) if (self.dir / "src").is_dir() else []:
            text = f.read_text(encoding="utf-8", errors="replace")
            for m in MODEL_ATTR.finditer(text):
                nm = NAME_IN_ATTR.search(m.group(1))
                if nm:
                    self.local_models.setdefault(nm.group(1), {"fields": None, "toml": False, "extend": False})
            for m in EXTEND_ATTR.finditer(text):
                self.local_models.setdefault("?" + m.group(1), {"fields": None, "toml": False, "extend": True})

    def _check_model_file(self, f: Path) -> None:
        try:
            doc = toml_loads(f.read_text(encoding="utf-8"))
        except (TomlError, UnicodeDecodeError) as e:
            self.add("E", f, None, f"does not parse: {e}")
            return
        for key in doc:
            if key != "model":
                self.add("E", f, None, f"unknown top-level key {key!r} (use [[model]] tables)")
        for model in doc.get("model", []):
            for key in model:
                if key not in MODEL_KEYS:
                    self.add("E", f, None, f"unknown model key {key!r}")
            n, e = model.get("name"), model.get("extend")
            if (n is None) == (e is None):
                self.add("E", f, None, "a [[model]] needs exactly one of name / extend")
                continue
            mname = n or e
            fields = {fd.get("name") for fd in model.get("field", []) if isinstance(fd, dict)}
            info = self.local_models.setdefault(mname, {"fields": set(), "toml": True, "extend": e is not None})
            if info["fields"] is None:
                info["fields"] = set()
            info["fields"] |= fields
            info["toml"] = True
            if e is not None or model.get("inherit") or model.get("abstract") or model.get("transient"):
                info["partial"] = True  # fields may come from elsewhere: do not check view fields
            for fd in model.get("field", []):
                self._check_field(f, mname, fd)
            keys = model.get("key", [])
            if not isinstance(keys, list):
                self.add("E", f, None, f"{mname}: use [[model.key]] tables")
            else:
                for key in keys:
                    self._check_key(f, mname, key)

    def _check_key(self, f: Path, mname: str, key) -> None:
        if not isinstance(key, dict):
            self.add("E", f, None, f"{mname}: use [[model.key]] tables")
            return
        for item in key.keys() - {"name", "fields", "message", "nulls_distinct", "without_overlaps"}:
            self.add("E", f, None, f"{mname}: unknown business key option {item!r}")
        for prop in ("name", "message"):
            if not isinstance(key.get(prop), str) or not key[prop].strip():
                self.add("E", f, None, f"{mname}: a key needs a nonempty {prop}")
        temporal = "without_overlaps" in key
        fields = key.get("fields", [])
        if not isinstance(fields, list) or any(not isinstance(v, str) or not v for v in fields):
            self.add("E", f, None, f"{mname}: key fields must be an array of field names")
        elif not fields and not temporal:
            self.add("E", f, None, f"{mname}: an ordinary key needs fields")
        if temporal and (not isinstance(key["without_overlaps"], str) or not key["without_overlaps"]):
            self.add("E", f, None, f"{mname}: without_overlaps needs a period field name")
        if "nulls_distinct" in key and (temporal or not isinstance(key["nulls_distinct"], bool)):
            self.add("E", f, None, f"{mname}: nulls_distinct must be a boolean on an ordinary key")

    def _check_field(self, f: Path, mname: str, fd: dict) -> None:
        fname = fd.get("name", "?")
        where = f"{mname}.{fname}"
        for key in fd:
            if key in ("compute", "depends"):
                self.add("E", f, None, f"{where}: {key} is refused in model files (use related, or a native addon)")
            elif key not in FIELD_KEYS:
                self.add("E", f, None, f"{where}: unknown field key {key!r}")
        t = fd.get("type")
        if t not in FIELD_TYPES:
            self.add("E", f, None, f"{where}: type {t!r} is not one of {sorted(FIELD_TYPES)}")
            return
        if t in ("date_range", "datetime_range"):
            if fd.get("bounds") not in ("[)", "[]"):
                self.add("E", f, None, f"{where}: range bounds must be '[)' or '[]'")
        elif "bounds" in fd:
            self.add("E", f, None, f"{where}: bounds only applies to range fields")
        if t in RELATIONAL and "comodel" not in fd:
            self.add("E", f, None, f"{where}: {t} needs comodel")
        if t == "one2many" and "inverse" not in fd:
            self.add("E", f, None, f"{where}: one2many needs inverse")
        if t != "one2many" and "inverse" in fd:
            self.add("E", f, None, f"{where}: inverse only applies to one2many")
        rel = [k for k in ("relation", "column1", "column2") if k in fd]
        if rel and (t != "many2many" or len(rel) != 3):
            self.add("E", f, None, f"{where}: relation, column1 and column2 go together and only on many2many")
        if t != "selection" and ("selection" in fd or "selection_add" in fd):
            self.add("E", f, None, f"{where}: selection keys only apply to selection fields")
        if t == "selection" and "selection" not in fd and "selection_add" not in fd:
            self.add("W", f, None, f"{where}: selection field without selection")
        if t != "char" and "size" in fd:
            self.add("E", f, None, f"{where}: size only applies to char")
        if t != "float" and "digits" in fd:
            self.add("E", f, None, f"{where}: digits only applies to float")
        if (t in RELATIONAL or t == "json") and "default" in fd:
            self.add("E", f, None, f"{where}: relational and json fields take no default")

    # -- access csv -----------------------------------------------------------------------
    def _check_csv(self, p: Path) -> None:
        text = p.read_text(encoding="utf-8")
        lines = text.splitlines()
        while lines and lines[0].lstrip().startswith("#"):
            lines.pop(0)  # "# noupdate: 1" first line
        if not lines:
            self.add("E", p, None, "empty CSV file")
            return
        rows = list(csv.reader(lines))
        header = rows[0]
        if len(set(header)) != len(header) or any(not h.strip() for h in header):
            self.add("E", p, 1, "empty or repeated header cell")
            return
        is_access = "ir.access" in p.name or "ir.model.access" in p.name
        model_col = next((i for i, h in enumerate(header) if re.fullmatch(r"model_id([/:]id)?", h)), None)
        op_col = header.index("operation") if "operation" in header else None
        id_col = header.index("id") if "id" in header else None
        if is_access:
            for need in ("id", "operation"):
                if need not in header:
                    self.add("E", p, 1, f"access CSV header lacks {need!r}")
            if model_col is None:
                self.add("E", p, 1, "access CSV header lacks model_id/id")
            if not any(re.fullmatch(r"group_id([/:]id)?", h) for h in header):
                self.add("W", p, 1, "access CSV header lacks group_id/id")
        seen: set[str] = set()
        for n, row in enumerate(rows[1:], start=2):
            if not any(c.strip() for c in row):
                continue
            if len(row) != len(header):
                self.add("E", p, n, f"{len(row)} cells but the header has {len(header)}")
                continue
            if id_col is not None and row[id_col]:
                rid = row[id_col]
                if rid in seen:
                    self.add("E", p, n, f"duplicate id {rid!r}")
                seen.add(rid)
                self._define(rid, p, n, "csv", csv_model(p.name))
            if is_access and op_col is not None:
                op = row[op_col]
                if not re.fullmatch(r"c?r?u?d?", op) or not op:
                    hint = " ('w' is not accepted: write is 'u')" if "w" in op else ""
                    self.add("E", p, n, f"operation {op!r} must be a non-empty subset of 'crud' in that order{hint}")
            if is_access and model_col is not None and row[model_col]:
                self._check_model_xmlid(row[model_col], p, n)

    def _check_model_xmlid(self, ref: str, p: Path, n: int) -> None:
        mod, _, rest = ref.rpartition(".")
        if not rest.startswith("model_"):
            self.add("E", p, n, f"model reference {ref!r} should look like <addon>.model_<model_name_with_underscores>")
            return
        if mod in ("", self.name):
            want = rest[len("model_"):]
            local = {tech(m) for m, i in self.local_models.items() if not m.startswith("?")}
            if self.local_models and want not in local and not self.native:
                self.add("E", p, n, f"{ref!r}: this addon defines no model whose table name is {want!r}")
        else:
            self._external_module(mod, p, n)

    # -- xml ------------------------------------------------------------------------------
    def check_xml_file(self, rel: str) -> None:
        p = self.dir / rel
        try:
            root = parse_xml(p)
        except (ET.ParseError, UnicodeDecodeError) as e:
            self.add("E", p, getattr(e, "position", (None,))[0], f"XML is not well-formed: {e}")
            return
        if root.tag in ROOTS_LEGACY:
            self.add("W", p, root.lineno, f"root <{root.tag}> is a legacy alias; the canonical root is <erp>")
        elif root.tag not in ROOTS_OK:
            self.add("E", p, root.lineno, f"root element <{root.tag}>: use <erp>")
            return
        self._walk(root, p)

    def _define(self, rid: str, p: Path, line: int | None, kind: str, model: str) -> None:
        mod, _, name = rid.rpartition(".")
        if mod and mod != self.name:
            return  # updates another module's record
        # A second definition writes over the first (crates/erp-data/src/load/batch.rs, model_data.rs
        # load_records), unless the id is bound to another model, which the loader refuses.
        here = Definition(kind, model, self.part, p.relative_to(self.dir).as_posix(), line)
        prior = self.definitions.get(name)
        if prior:
            first = prior[0]
            if model and first.model and model != first.model:
                self.add("E", p, line, f"id {name!r} is already used for model {first.model} ({first.file}:{first.line}); "
                                       f"the loader refuses to reuse it for model {model}")
            else:
                # Updates, not redefinitions: a demo file adjusting a data record, and a <record> completing a
                # <menuitem> (a nested menuitem may not carry web_icon, crates/erp-data/src/xml/convert.rs) or a
                # CSV row. A <record> that repeats a whole CSV row is not told apart from one that updates it.
                def updates(d: Definition) -> bool:
                    return (d.part == "data" and self.part == "demo") or (kind == "record" and d.kind in ("menuitem", "csv"))
                again = next((d for d in prior if not updates(d)), None)
                if again:
                    self.add("W", p, line, f"id {name!r} defined again (first in {again.file}:{again.line})")
            prior.append(here)
            return
        self.definitions[name] = [here]
        self.defined[name] = (p.name, line)
        self.defined_order.append(name)

    def _walk(self, parent: _El, p: Path) -> None:
        for el in parent:
            tag = el.tag
            if tag in CONTAINERS and tag != "erp":
                self._walk(el, p)
            elif tag == "record":
                self._record(el, p)
            elif tag == "menuitem":
                self._menuitem(el, p)
            elif tag in ("template", "asset"):
                if el.get("id"):
                    # crates/erp-data/src/load/template.rs (theme_* addons use theme.ir.ui.view), load/dispatch.rs
                    model = "ir.asset" if tag == "asset" else \
                        "theme.ir.ui.view" if self.name.startswith("theme_") else "ir.ui.view"
                    self._define(el.get("id"), p, el.lineno, tag, model)
            elif tag in TOP_ELEMENTS:
                pass
            else:
                self.add("E", p, el.lineno, f"unknown element <{tag}> (allowed: {', '.join(sorted(TOP_ELEMENTS))}, <data>)")

    def _record(self, el: _El, p: Path) -> None:
        for a in el.attrib:
            if a not in RECORD_ATTRS:
                self.add("E", p, el.lineno, f"unknown attribute {a!r} on <record>; allowed: {', '.join(RECORD_ATTRS)}")
        model = el.get("model")
        if not model:
            self.add("E", p, el.lineno, "<record> without model")
            return
        # one value per field, children must be <field>
        for ch in el:
            if ch.tag != "field":
                self.add("E", p, ch.lineno, f"<{ch.tag}> inside <record>: only <field> is allowed")
        # references in field values are resolved before the record itself is created
        fields = {ch.get("name"): ch for ch in el if ch.tag == "field"}
        for ch in el:
            if ch.tag == "field":
                self._field_refs(ch, p)
        if el.get("id"):
            self._define(el.get("id"), p, el.lineno, "record", model)
        if model == "ir.ui.view":
            self._view_record(el, fields, p)
        elif model == "ir.actions.act_window":
            rm = fields.get("res_model")
            if rm is not None and (rm.text or "").strip():
                self.model_refs.append(((rm.text or "").strip(), p.name, rm.lineno))
        elif not model.startswith("ir."):
            self.model_refs.append((model, p.name, el.lineno))

    def _field_refs(self, field: _El, p: Path) -> None:
        refs = []
        if field.get("ref"):
            refs.append(field.get("ref"))
        refs += REF_CALL.findall(field.get("eval") or "")
        for r in refs:
            self._use_ref(r, p, field.lineno, strict=True)
        for ch in field:
            if ch.tag == "record":
                self._record(ch, p)

    def _menuitem(self, el: _El, p: Path) -> None:
        for key in ("action", "parent"):
            if el.get(key):
                self._use_ref(el.get(key), p, el.lineno, strict=False)
        for g in (el.get("groups") or "").split(","):
            g = g.strip().lstrip("-")
            if "." in g:
                self._external_module(g.rpartition(".")[0], p, el.lineno)
        if el.get("id"):
            self._define(el.get("id"), p, el.lineno, "menuitem", "ir.ui.menu")
        for ch in el:
            if ch.tag == "menuitem":
                self._menuitem(ch, p)

    def _use_ref(self, ref: str, p: Path, line: int | None, strict: bool) -> None:
        ref = ref.strip()
        if not ref:
            return
        mod, _, name = ref.rpartition(".")
        if mod and mod != self.name:
            self._external_module(mod, p, line)
            return
        if name.startswith(("model_", "field_")):
            return  # generated by the framework for each model and field
        if name in self.defined:
            return
        self.pending_refs.append((name, p, line, strict))

    def _external_module(self, mod: str, p: Path, line: int | None) -> None:
        deps = set(self.manifest.get("depends", []))
        if mod != self.name and mod not in deps and mod not in self.ext_modules_used:
            self.ext_modules_used[mod] = (p, line)

    # -- views ----------------------------------------------------------------------------
    def _view_record(self, el: _El, fields: dict[str, _El], p: Path) -> None:
        mfield = fields.get("model")
        model = (mfield.text or "").strip() if mfield is not None else ""
        inherit = fields.get("inherit_id")
        if model:
            self.model_refs.append((model, p.name, el.lineno))
        arch = fields.get("arch")
        if arch is None or len(arch) == 0:
            self.add("E", p, el.lineno, "view record without <field name=\"arch\"> content")
            return
        if arch.get("type") != "xml":
            self.add("W", p, arch.lineno, 'arch should be type="xml"')
        for child in arch:
            for node in child.iter():
                if node.tag == "field" and not (inherit is not None and node.get("position")):
                    if any(part.tag in ("list", "tree", "form", "kanban") for part in node):
                        self.add("E", p, node.lineno, "a field cannot contain an inline view; "
                                 "declare the related view separately and set list_view_ref or form_view_ref in context")
        root = arch[0]
        if inherit is None:
            if root.tag == "tree":
                self.add("W", p, root.lineno, "the guide's addons use <list>, not <tree>")
            elif root.tag in VIEW_TYPE_OWNERS:
                owner = VIEW_TYPE_OWNERS[root.tag]
                if owner != self.name and owner not in self._closure()[0]:
                    # refused at install (require_key_for); only a W when dependencies could not be followed
                    self.add("W" if self._closure()[1] else "E", p, root.lineno,
                             f"view root <{root.tag}> is a view type of addon {owner!r}, which is not among this "
                             f"addon's dependencies; the loader refuses the view{self._missing_hint()}")
            elif root.tag not in CORE_VIEW_ROOTS:
                known = ", ".join(sorted(CORE_VIEW_ROOTS | set(VIEW_TYPE_OWNERS)))
                self.add("W", p, root.lineno, f"view root <{root.tag}> is not a view type this lint knows ({known})")
            self._check_view_fields(root, model, p)
        else:
            self._check_inherit(arch, p)

    def _check_inherit(self, arch: _El, p: Path) -> None:
        for el in arch.iter():
            pos = el.get("position")
            if pos is None:
                continue
            if pos not in POSITIONS:
                self.add("E", p, el.lineno, f"position={pos!r} is not one of {sorted(POSITIONS)}")
            if el.tag == "xpath":
                expr = el.get("expr") or ""
                if not expr:
                    self.add("E", p, el.lineno, "<xpath> without expr")
                for a in TRANSLATED_ATTRS:
                    if re.search(rf"@{a}\b", expr):
                        self.add("E", p, el.lineno, f"xpath selects on the translated attribute @{a}: select by @name or position instead")
            else:
                for a in TRANSLATED_ATTRS:
                    if a in el.attrib:
                        self.add("E", p, el.lineno, f"<{el.tag}> locator uses the translated attribute {a!r}: locate by name instead")

    def _check_view_fields(self, root: _El, model: str, p: Path) -> None:
        info = self.local_models.get(model)
        if not info or not info["toml"] or info.get("partial") or info["fields"] is None:
            return
        declared = info["fields"] | BUILTIN_FIELDS

        def visit(node: _El, in_subview: bool) -> None:
            for ch in node:
                if ch.tag == "field":
                    n = ch.get("name")
                    if not in_subview and n and n not in declared:
                        self.add("W", p, ch.lineno, f"view field {n!r} is not declared by model {model}")
                    visit(ch, True)  # a field's children are a sub-view of another model
                else:
                    visit(ch, in_subview)
        visit(root, False)

    # -- dependencies -----------------------------------------------------------------------
    @staticmethod
    def _depends_of(manifest: dict, name: str) -> list[str]:
        """depends as the framework reads it: empty or missing means ["base"], except for base itself."""
        deps = manifest.get("depends") or []
        deps = [d for d in deps if isinstance(d, str)] if isinstance(deps, list) else []
        return deps or ([] if name == "base" else ["base"])

    def _find_addon(self, name: str) -> Path | None:
        return next((q / name for q in self.paths if (q / name / "manifest.toml").is_file()), None)

    def _closure(self) -> tuple[set[str], list[str]]:
        """The addons this addon depends on, directly or through dependencies found in the addons paths, and the
        dependencies that could not be found."""
        if self._closure_cache is None:
            names: set[str] = set()
            missing: list[str] = []
            queue = list(self._depends_of(self.manifest, self.name))
            while queue:
                d = queue.pop()
                if d in names or d == self.name:
                    continue
                names.add(d)
                root = self._find_addon(d)
                if root is None:
                    missing.append(d)
                    continue
                try:
                    queue += self._depends_of(toml_loads((root / "manifest.toml").read_text(encoding="utf-8")), d)
                except (TomlError, UnicodeDecodeError):
                    pass
            self._closure_cache = (names, sorted(missing))
        return self._closure_cache

    def _missing_hint(self) -> str:
        missing = self._closure()[1]
        return f" (dependencies not found in --addons-path: {', '.join(missing)})" if missing else ""

    # -- models used vs defined -----------------------------------------------------------
    def _dependency_models(self) -> tuple[set[str], list[str]]:
        found: set[str] = set()
        names, missing = self._closure()
        for d in sorted(names):
            root = self._find_addon(d)
            if root is None:
                continue
            for f in sorted((root / "models").glob("*.toml")) if (root / "models").is_dir() else []:
                try:
                    for m in toml_loads(f.read_text(encoding="utf-8")).get("model", []):
                        found.add(m.get("name") or m.get("extend") or "")
                except (TomlError, UnicodeDecodeError):
                    pass
            for f in sorted((root / "src").rglob("*.rs")) if (root / "src").is_dir() else []:
                for m in MODEL_ATTR.finditer(f.read_text(encoding="utf-8", errors="replace")):
                    nm = NAME_IN_ATTR.search(m.group(1))
                    if nm:
                        found.add(nm.group(1))
        return found, list(missing)

    def check_models_used(self) -> None:
        local = {m for m in self.local_models if not m.startswith("?")}
        first: dict[str, tuple[str, int | None]] = {}
        for m, f, l in self.model_refs:
            if m not in local:
                first.setdefault(m, (f, l))
        if not first:
            return
        dep_models, missing = self._dependency_models()
        native_ext = any(m.startswith("?") for m in self.local_models)
        unverifiable = []
        for m, (f, l) in sorted(first.items()):
            if m in dep_models:
                continue
            if missing or native_ext:
                unverifiable.append(m)
            else:
                self.add("E", self.dir / f, l, f"model {m!r} is defined neither by this addon nor by its dependencies")
        if unverifiable:
            why = ("dependencies not found in --addons-path: " + ", ".join(sorted(missing))) if missing \
                else "the addon extends models from native code"
            self.add("W", self.dir / "manifest.toml", None,
                     f"cannot verify {len(unverifiable)} model(s) ({why}): {', '.join(unverifiable)}")

    # -- native ---------------------------------------------------------------------------
    def check_native(self) -> None:
        if not self.native:
            return
        cargo_path = self.dir / "Cargo.toml"
        try:
            cargo = toml_loads(cargo_path.read_text(encoding="utf-8"))
        except (TomlError, UnicodeDecodeError) as e:
            self.add("E", cargo_path, None, f"Cargo.toml does not parse: {e}")
            cargo = {}
        package = cargo.get("package") if isinstance(cargo.get("package"), dict) else {}
        pkg = package.get("name")
        # cargo metadata, which check-layers.py reads, lists target-specific dependencies with the others
        tables = [(section, section, cargo.get(section)) for section in ("dependencies", "build-dependencies", "dev-dependencies")]
        targets = cargo.get("target") if isinstance(cargo.get("target"), dict) else {}
        for cfg in sorted(targets):
            if isinstance(targets[cfg], dict):
                tables += [(section, f"target.'{cfg}'.{section}", targets[cfg].get(section))
                           for section in ("dependencies", "build-dependencies", "dev-dependencies")]
        for section, label, tbl in tables:
            if not isinstance(tbl, dict):
                continue
            for key in sorted(tbl):
                val = tbl[key]
                dep = val["package"] if isinstance(val, dict) and isinstance(val.get("package"), str) else key
                shown = f"{dep!r}" + (f" (as {key!r})" if key != dep else "")
                # scripts/check-layers.py rule 1 (ALLOWED_FOR_ADDONS): erp-sdk anywhere, erp-testkit in
                # dev-dependencies, other addon crates; any other erp-* crate is refused in every section
                if not dep.startswith("erp-") or dep == "erp-sdk" or dep.startswith("erp-addon-"):
                    continue
                if section == "dev-dependencies":
                    if dep != "erp-testkit":
                        self.add("E", cargo_path, None,
                                 f"[{label}] depends on {shown}: place full-stack/multi-addon integration tests in an L13 crates/erp-suite-{self.name} crate instead")
                elif (self.name, pkg, dep, section) not in LAYER_EXCEPTIONS:
                    self.add("E", cargo_path, None,
                             f"[{label}] depends on {shown}: native addons may only depend on erp-sdk and other addons (erp-testkit is dev-dependencies only)")
        lib = self.dir / "src" / "lib.rs"
        if not lib.is_file():
            return
        m = ADDON_MACRO.search(lib.read_text(encoding="utf-8", errors="replace"))
        if not m:
            self.add("W", lib, None, "no erp_sdk::addon!(...) declaration found in src/lib.rs")
            return
        body = m.group(1)
        nm = NAME_IN_ATTR.search(body)
        if nm and nm.group(1) != self.name:
            self.add("W", lib, None, f"addon! name {nm.group(1)!r} differs from the directory name {self.name!r}")
        dm = re.search(r"depends\s*=\s*\[(.*?)\]", body, re.S)
        declared = set(re.findall(r'"([^"]+)"', dm.group(1))) if dm else set()
        listed = set(self.manifest.get("depends", []))
        if declared - {"base"} != listed - {"base"}:
            self.add("W", lib, None, f"addon! depends {sorted(declared)} and manifest depends {sorted(listed)} differ")

    # -- driver ---------------------------------------------------------------------------
    def run(self) -> list[Finding]:
        self.pending_refs: list[tuple[str, Path, int | None, bool]] = []
        self.check_manifest()
        if not self.manifest:
            return self.findings
        self.check_models()
        self.check_unlisted_csv()
        # data files are processed in manifest order so that "defined earlier" means "loaded earlier"
        for part in ("data", "demo"):
            for rel in self.manifest.get(part, []):
                self.part = part
                p = self.dir / rel
                if not p.is_file():
                    continue
                if rel.endswith(".csv"):
                    self._check_csv(p)
                elif rel.endswith(".xml"):
                    self.check_xml_file(rel)
        self._resolve_refs()
        self.check_models_used()
        self.check_native()
        closure = self._closure()[0]
        for mod, (f, l) in sorted(self.ext_modules_used.items()):
            if mod in closure or mod in CODE_DECLARED_ADDONS:
                continue
            self.add("W", f, l, f"refers to module {mod!r}, which is not in depends or their dependencies{self._missing_hint()}")
        return self.findings

    def _resolve_refs(self) -> None:
        for name, p, line, strict in self.pending_refs:
            if name in self.defined:
                f, l = self.defined[name]
                # defined, but only after this use (it was not defined when the use was seen)
                msg = f"{name!r} is used before it is defined (defined later in {f}:{l}); order the files or records so it loads first"
                self.add("E" if strict else "W", p, line, msg)
            else:
                msg = f"{name!r} is not defined in this addon (use <module>.<id> for another addon's record)"
                self.add("E" if strict else "W", p, line, msg)


def lint(addon: Path, addons_paths: list[Path] | None = None) -> list[Finding]:
    paths = addons_paths if addons_paths else [addon.resolve().parent]
    return Linter(addon, [p.resolve() for p in paths]).run()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Static checks for an ERPForAll addon directory.")
    ap.add_argument("addon", help="the addon directory (the one holding manifest.toml)")
    ap.add_argument("--addons-path", action="append", default=[], metavar="DIR",
                    help="directory holding dependency addons (repeatable; default: the addon's parent)")
    ap.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    a = ap.parse_args(argv)
    addon = Path(a.addon)
    if not addon.is_dir():
        print(f"error: {addon} is not a directory", file=sys.stderr)
        return 2
    findings = lint(addon, [Path(p) for p in a.addons_path])
    for f in findings:
        print(f)
    errors = sum(f.level == "E" for f in findings)
    warns = len(findings) - errors
    print(f"{addon}: {errors} error(s), {warns} warning(s)")
    return 1 if errors or (a.strict and warns) else 0


if __name__ == "__main__":
    sys.exit(main())
