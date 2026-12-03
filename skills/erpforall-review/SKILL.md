---
name: erpforall-review
description: Review an ERPForAll addon before committing or opening a pull request - pre-review checklist for manifest and data files, fail-loudly error handling, access rows and company_access, migrations, views and client code, tests, and optional specialist review lenses (Rust, SQL, security, UI). Use when finishing an addon task or auditing an addon diff.
---

# Pre-review checklist for ERPForAll addons

Run these checks before setting a change ready for review or opening a pull request. Every item below corresponds to a loud-failure rule in the framework.

## 1. Static analysis and addon graph

1. Inspect affected models, views and cross-addon dependencies with `erpforall-addon-graph impact <changed-file>...`.
2. Run `erpforall-addon-lint --strict addons/<my_addon> --addons-path addons` and resolve every error and warning (including `Cargo.toml` layer checks for native addons).
3. Verify test isolation: keep full-stack domain tests in `crates/erp-suite-<domain>` (never adding leaf addons to `crates/erp-test-models` or domain tests to `crates/erp-cli`).
4. Run the tests of what you changed after reading the plan: `python3 -I scripts/affected-packages.py --base origin/main --format json` prints it without building anything, and `scripts/check.sh --affected` prints it before its checks (`== affected plan: ...`). With `mode=affected`, run `scripts/check.sh --affected --tests` (or `-p erp-addon-<name> -p erp-suite-<name> --tests`). With `mode=full` (for example `Cargo.lock changed; running full Rust suite`, which every new native addon causes), `--tests` would build and run the tests of every workspace package: check the free space with `df -h .`, run `scripts/check.sh --affected` without `--tests`, then the `-p` form for your packages, and say in the pull request which packages you tested. `scripts/install.sh --clean-cache` removes old test builds (`target/debug`); see skill `erpforall-addon-tests`, "When the affected plan is `mode=full`".

## 2. Manifest and data files

- **Manifest keys:** only documented keys or `[extra]` are present; `icon` (when set) uses `lucide:<name>`; `depends` in `manifest.toml` matches `erp_sdk::addon!(depends = [...])` in native crates.
- **No unlisted files:** every XML/CSV file in `security/`, `views/`, `data/` is listed under `data`, and every demo XML under `demo`; no file is listed twice.
- **Strict XML & load order:** root tag is `<erp>`; `<list>` is used instead of `<tree>`; every `ref` targets an id defined earlier in load order or in a declared dependency.
- **Default & demo data:** every concrete model ships appropriate reference/default data (listed in `data`) and realistic `demo` data when applicable (`data-files.md`).

## 3. Security and multi-company

- **Access rows:** every concrete model (including transient wizards) has rows in `security/ir.access.csv` using valid `crud` ordering (`u`, never `w`), listed early in `data`.
- **Company rules:** every concrete company-scoped model declares `company_access` (`direct`, `parent`, or `unrestricted(reason = "...")`) (`company-consistency.md`).
- **Server-side authorization:** business permissions are checked inside model and `#[rpc]` methods, never relying on view `invisible`/`groups` attributes or client-side UI hiding (`security.md`, `access.md`).
- **Narrow `sudo(true)` & narrow RPC effects:** every `sudo(true)` comes after the caller's own check and covers only the step the caller may not do (addon code cannot open a scoped elevation block; skill `erpforall-security`), and in the framework repository each `sudo(true)` call site outside `#[cfg(test)]` code needs a row with its count and reason in `SUDO_SITES` (`crates/erp-test-models/tests/access_entry_points.rs`, test `sudo_sites_are_listed`); give every `#[rpc(effect = ...)]` the narrowest honest effect (`read` / `write`); restrict secrets/credentials via `.secret()` or restricted `groups`.
- **Multi-user tests:** test allow and deny cases across separate non-superuser users and companies using valid payloads (`access-rules.md`).

## 4. Models, settings, migrations, and fail-loudly hygiene

- **Fail loudly:** return typed `Error::validation`, `Error::user`, `Error::programming`, etc. on invalid inputs or unsupported states; never swallow errors or fall back to silent defaults.
- **Configurable policy:** use `SettingDecl` or `ParameterDecl` (`settings.md`) instead of hardcoded limits/timeouts, with non-zero floors (>= 1 unless `*_floor_below_one` with explicit reason) and hard bounds.
- **Numbers & sequences:** use `monetary` or `Decimal` (`digits = ...`) rather than binary floats for currency and stock quantities; use `implementation = 'no_gap'` for sequences generated at runtime (`models.md`).
- **Upgrades:** verify schema/data migrations handle existing rows cleanly inside the upgrade transaction, avoid forbidden transaction statements in SQL scripts, and preserve existing customizations (`migrations.md`).

## 5. Views and client extensions

- **Reuse decision:** for a new or changed view, menu, action, dashboard or report, review the candidates and rationale required by `erpforall-development-patterns`. Reject parallel surfaces for the same workflow without a documented gap.
- **XPath selectors:** never match `<xpath>` or locator nodes by translated attributes (`string`, `help`, `placeholder`, `confirm`, `title`); match by `@name`, tag structure, or `hasclass(...)` (`views.md`).
- **Widget & component discipline:** field widgets emit edits via `props.change(value)` (never bypassing form state with direct writes), unregister listeners/timers/overlays inside `dispose()`, and attach cleanly in `static/dist/manifest.json` (`human-client-extensions.md`).
- **Commit hygiene:** signed off (`git commit -s`), no unrelated edits, no generated files edited by hand, tests run for the changed behaviour. `scripts/check-dco.py BASE HEAD` fails on any non-merge commit without `Signed-off-by:`; `git rebase --signoff BASE` adds it to commits already made.
- **Suite crates:** `python3 -I scripts/check-layers.py` passes (rule 8: nothing depends on an `erp-suite-*` crate, a suite does not depend on `erp-cli`, every suite is a workspace member).
- **Reports and secrets:** a report provider reads as the caller through the ORM (skill `erpforall-security`); a stored secret is an `encrypted = true` field (skill `erpforall-models-fields`).

## 6. Optional specialist review lenses

If your coding agent also has external specialist review subagents installed (such as the optional **ECC** companion plugin), run the matching lens on your diff alongside this checklist:
- Native Rust changes -> `rust-reviewer` + `silent-failure-hunter`
- SQL migrations, raw `tx.query` / `tx.execute`, locks -> `database-reviewer`
- Access rules, auth routes, RPC inputs, SVG/static endpoints -> `security-reviewer`
- Web client TypeScript widgets, services, overlays -> `typescript-reviewer`
- New public SDK types or traits -> `type-design-analyzer`

## Not covered here

Host build/CI workflows of the framework repository itself or visual design review rubrics.

## Sources

- docs/addon-guide/security.md
- docs/addon-guide/access.md
- docs/addon-guide/access-rules.md
- docs/addon-guide/company-consistency.md
- docs/addon-guide/models.md
- docs/addon-guide/views.md
- docs/addon-guide/data-files.md
- docs/addon-guide/settings.md
- docs/addon-guide/migrations.md
- docs/addon-guide/human-client-extensions.md
- scripts/check-dco.py
- scripts/check-layers.py
- crates/erp-sdk/src/native.rs
- crates/erp-test-models/tests/access_entry_points.rs
- scripts/check.sh
- scripts/affected-packages.py
- scripts/install.sh
- CONTRIBUTING.md
