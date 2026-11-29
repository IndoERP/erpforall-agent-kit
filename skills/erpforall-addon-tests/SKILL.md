---
name: erpforall-addon-tests
description: Test an ERPForAll addon - static lint, install into a database, native Rust tests with erp_testkit::Harness and registry builds, manifest consistency tests, and Elang component tests for client code. Use when asked to verify an addon works, add tests, or debug a failing install.
---

# Testing an addon

Work from the cheapest check to the most expensive one.

## 1. Lint (no database, no compiler)

```bash
erpforall-addon-lint addons/my_addon --addons-path addons
```

(fallback `python3 <kit>/tools/addon-lint.py ...`). Fix every error. Add `--addons-path` pointing at the folder holding the addon's dependencies (including `base`) so model names can be verified. This is a static check; the framework's loader stays the authority.

## 2. Dry-run and real install

```bash
erp module install -d mytestdb my_addon --addons-path ./addons --dry-run   # load order, no database
export DATABASE_URL="postgres://erp@localhost/postgres"
erp module install -d mytestdb my_addon --addons-path ./addons
```

The target database must already be initialized (an empty one fails with `Database <name> not initialized`): `erp db init --config server.toml --admin-login admin --admin-password-file <mode-600 file> --with-demo` makes a demo database. A view that names a field its model does not have, a data file with a bad `ref`, or a schema mistake fails the install; the whole operation rolls back and the error names the module, the step and the cause. A mistake in a demo file does not fail it (see "Demo data"). Run it on a throwaway database, then `erp module upgrade` to prove the upgrade path; once you have changed the addon's files, the upgrade needs the steps of "Changed files" below. To try an upgrade on a copy of a real database, `erp db dump` / `erp db restore` it under another name and run `erp db neutralize` on the copy first (scheduled actions off, jobs held, sessions, API keys and passwords replaced); see `cli.md`, "Database copies".

### Demo data

- The database keeps the demo choice as a `demo` flag per module (`ir_module_module`), set on `base` by `erp db init`. An addon installed later gets demo data when every module it depends on has it, so on a demo database `erp module install` needs no flag.
- All demo files of one addon load in one savepoint. A mistake in them (a bad `ref`, an unknown field) rolls back only the demo files: the addon installs without demo data, the addons that depend on it get none either, and `erp module install` still prints `Install completed:` and exits 0. On a demo database, `SELECT name FROM ir_module_module WHERE state = 'installed' AND NOT demo` lists the addons left without demo data.
- Add `--with-demo` to a test install. After the install commits, the command fails if an installed module has no demo data: `the install committed, but these installed modules of <db> have no demo data (their demo files failed): <names>`. On a database without demo data, `--with-demo` first loads the demo data of every installed addon, which cannot be undone; the same check runs right after that load and stops before the install: `the demo data load committed, but these installed modules of <db> have no demo data (their demo files failed): <names>`. `--without-demo` on a demo database is refused (`demo data cannot be switched off`); `erp module upgrade` and `uninstall` refuse both flags (`only the install command takes a demo data choice`).
- The command never prints the cause. A Rust install test can: the outcome of `button_immediate_install` has `data_notices`, and a failed demo is a `DemoFailed { error }` notice naming the module, the file and the error. Assert that the list is empty and print it on failure, as `hr_demo_loads_cleanly` in `crates/erp-suite-hr/tests/hr_install.rs` does.
- An upgrade does not retry failed demo files: it loads demo files only for a module that already has demo data. Fix the file and install again on a new database.

### Changed files: rebuild, enroll, serve a clean copy

The `erp` commands that read the addons path compare its addon folders with two records and refuse a difference.

- **The `erp` binary** holds a hash of every file of each native addon it links (`crates/erp-cli/build.rs`; the list is `crates/erp-cli/src/native_addons/names.rs`; entries named `node_modules`, `target`, `.git`, `__pycache__` and `.DS_Store` are left out). After you add, change or remove any file of such an addon, views and data files included, rebuild `erp` the way you built it (for example `cargo build --release -p erp-cli --bin erp`), or run `scripts/install.sh --rebuild` (with `--fast` if the instance was installed with it), which also copies `addons/` again and restarts its server. Until then `erp db init`, `erp server` and the `erp module` commands stop with `Addon '<name>' available files do not match linked native content`, for every linked addon whose folder is on the addons path, installed or not. Cargo reruns the build script only when a path it names with `cargo:rerun-if-changed` (each addon file and the addon folder) gets a newer modification time, so after copying files in with their old times kept (`cp -p`, `rsync -a`), run `touch addons/<name>` before the build. A data-only addon is not linked and needs no rebuild.
- **The database** keeps a receipt of each installed addon's files (`installed_addon_identity`), written by the install. Every later `erp module install`, `upgrade` and `uninstall` checks the receipts of all installed addons and refuses while one differs, even under a new manifest version: `Addon '<name>' installed artifact identity does not match available content`, or `Addon '<name>' identity unknown, run identity-enroll first` when it has no receipt. The server still starts: a plain load does not compare receipts. On a development or throwaway database, record the files you reviewed, upgrade, then publish the runtime grants:

  ```bash
  erp module identity-enroll --config server.toml --operator "<your name>" --note "<what changed>" my_addon
  erp module upgrade -d mydb my_addon --config server.toml
  erp db publish-grants --config server.toml
  ```

  `identity-enroll` reads the database and the addons path from `--config` (it has no `-d` or `--addons-path`) and takes 1 to 64 installed addon names. It loads and migrates nothing: it records the current files as the new receipts, writes an audit row (`--operator`, `--note`, the names and hashes) that cannot be changed or deleted, and refuses an addon that is not installed (`Identity enrollment requires installed addon '<name>'`). For a production database `docs/deployment.md` says the procedure is not described yet and to rehearse it on a copy; the release path is under "Not covered here". With `--config`, `erp module upgrade` takes the owner connection and addons path from that file instead of `DATABASE_URL` and `--addons-path`, and its database must be the one of `-d`. `erp db publish-grants` follows every module operation: before it serves, the server checks the runtime role's privileges on the ordinary tables and sequences (a table an upgrade created has none yet) and refuses with `Runtime grants are not published; retry after installation completes` while one lacks them.
- **Symbolic links.** `erp server` refuses an addon folder that holds a symbolic link anywhere, inside `node_modules` too: `addon <name>: <path> is a symbolic link: dev folders may hold regular files only`. `pnpm install` in `web/` leaves such links in the `static/node_modules` of the addons that are workspace packages (`web/pnpm-workspace.yaml`; here `web` and `ai_base`), so serve a copy, as `scripts/install.sh` does: `rsync -a --delete --exclude node_modules --exclude target addons/ /srv/erp/addons/` (without `--delete`, a file removed from `addons/` stays in the copy, which then differs from the hash and the receipt). `erp db init` and `erp module` skip those five excluded names (a link that is itself named like one of them is refused) but refuse a link anywhere else in an addon (`addon <name>: symbolic link in artifact path`) and an addons directory that is itself a link (`Configured addon artifact root is a symbolic link`).

## 3. Native addons: Rust tests

Dev-dependencies the real addons use: `erp-testkit`, `tokio` (features `rt`, `macros`), `toml`, and `erp-addon-base` when the test needs the base registry.

- Registry builds, no database:
  ```rust
  let registry = erp_sdk::RegistryBuilder::new([&erp_addon_base::ADDON, &my_addon::ADDON])
      .build().expect("real linked registry");
  let note = registry.model("acceptance_notes.note").expect("model is linked");
  assert!(note.field("name").expect("declared field").required);
  ```
- Examples in the guide are checked with `erp_testkit::Harness::builder([&ADDON]).check()?` (and `.registry_only()`); `Harness::begin()` gives a transaction in tests that need a database.
- Manifest consistency (pattern from the `product` addon): read `manifest.toml` with the `toml` crate, assert that every listed data file exists, that no file under `data/`, `security/`, `views/` is left unlisted (an unlisted file silently never loads), and that `manifest depends` equals the `addon!` descriptor's `depends`.
- A default-data test: assert the records the data files declare exist after install (the `uom` addon checks ids in `data/uom_data.xml`).

### Placement and targeted execution

- Keep single-addon unit, manifest and registry tests inside `addons/<my_addon>/tests/` using only `erp-sdk`, other addons and `erp-testkit` (dev-dependency).
- Put multi-addon or full-stack integration tests that need core crates (`erp-orm`, `erp-modules`, `erp-security`) in an isolated L13 domain suite crate under `crates/erp-suite-<domain>` instead of adding leaf addons to `crates/erp-test-models` or domain tests to `crates/erp-cli`.
- Run targeted checks instead of `--workspace` while iterating: `erpforall-addon-graph impact <changed-file>...` lists the affected addons and suggested Cargo packages; in a repository checkout run `scripts/check.sh --affected --tests` or `scripts/check.sh -p erp-addon-<name> -p erp-suite-<name> --tests`. `--affected [BASE]` compares with `origin/main` by default, `--committed-only` limits it to `BASE...HEAD`, and `--affected` together with `-p` is refused.

### A domain suite crate (`crates/erp-suite-<domain>`)

Pattern from `crates/erp-suite-hr`:

- `Cargo.toml` has only `[dev-dependencies]`: the addons under test, `erp-orm`, `erp-modules`, `erp-testkit`, `erp-addon-web` and `erp-security` with `features = ["test-support"]`, and `tokio` with `rt`, `rt-multi-thread`, `macros`. `src/lib.rs` is the licence line and one doc comment. No crate may depend on a suite, a suite may not depend on `erp-cli`, and every suite must be a workspace member (`scripts/check-layers.py`, rule 8).
- Install once, clone per test: `TemplateDb::clone_or_init("erp-suite-hr:hr:v2", |pool| async move { ... })` initializes the database and installs the addon inside the closure, then each test gets a clone and calls `system.load()`. Change the key when the schema or seed changes.
- Acting as a user: build a second `Orm` with `erp_security::source::PolicySource` as its policy after the commit that creates the users (`policy_orm` in `crates/erp-suite-sale/tests/support/report_access.rs`); the superuser ORM proves nothing about access.
- Install-heavy tests run on a thread with a 16 MiB stack and a multi-thread runtime (the `run` helper in `hr_actions.rs`).

## 4. Access with more than one user

An access CSV is an input, not the expected answer: write the expected outcome per user independently of the rows, use ordinary users with verified groups in separate companies (not a setup or System environment), send valid payloads (a validation error proves nothing about authorization), and check a success by reading it back and a refusal by the absence of the change. `access-rules.md`, "Multi-user acceptance", lists what else to cover.

## 5. Client code (widgets, panels)

Use `@erpforall/elang-test` from a workspace test: keep each test inside `withTestScope(async scope => { ... })` (it unmounts roots and restores registry and patch changes even when the callback rejects), mount with `scope.mount(ComponentClass, options)`, replace a service with `scope.mockService(CanonicalServiceClass, mockInstance)`, patch with `scope.patch` / `scope.patchStatic`. The package is test infrastructure: never import it from the entry point an addon ships. One scope per test realm at a time: no concurrent tests that share patch or registry state.

## 6. Test levels in a checkout of the framework

When you work inside a checkout of the ERPForAll repository, `erpforall-test <level>` (fallback `python3 <kit>/tools/test-levels.py <level>`) runs the framework's own commands for one of three levels and writes a receipt (revision, each command, its exit code, duration and log, tool versions) under `~/.erpforall/test-runs/<checkout>/`. Pick the level by what you need to know, and say in your report which one ran:

| Level | Time | Needs | What it runs |
|---|---|---|---|
| `basic` | minutes | no database | `scripts/check.sh --affected origin/main` (layer check, `cargo fmt --all --check`, clippy `-D warnings` of the packages your diff affects), the web type check when client files changed, then `scripts/install.sh --rebuild` so the local instance runs your change (`--no-deploy` skips it, `--fast` when the instance was installed with `--fast`) |
| `normal` | tens of minutes | `DATABASE_URL`, `cargo-nextest` | `scripts/check.sh --affected origin/main --tests` (the same checks plus the tests and doctests of the affected packages), the web type check, and the client test files your diff changed |
| `advanced` | an hour or more | `DATABASE_URL`, `cargo-nextest` | `scripts/check.sh --tests` on the whole workspace, `pnpm --dir web install --frozen-lockfile`, the type check and the whole client suite |

- `--dry-run` prints the plan without running anything; `--base REF` compares against another revision; `--deploy` adds the rebuild to `normal` or `advanced`.
- `basic` proves nothing about behaviour: it compiles, lints and lets you try the change by hand. A rebuild upgrades no module, so a changed manifest, view, menu or data file reaches the database only through `erp module upgrade`; the tool lists the addons concerned.
- The tests create and drop their own databases on the server `DATABASE_URL` names; the role must be allowed to create databases. The tool never prints the URL and removes passwords from what it shows and stores.
- A run whose working tree changed while the tests ran is recorded as `invalid`, not as passed or failed: the tests install addons from the tree and refuse one that changes under them ("artifact changed during lifecycle operation"). Do not edit while a level runs, and do not share one working tree between a running level and another writer.
- A PostgreSQL server with a small `max_locks_per_transaction` answers `out of shared memory` when many test databases install at once. The tool reads the setting when `psql` is available and runs the tests two at a time below 256; `--threads N` chooses the number.
- `erpforall-test status --require normal` exits 1 unless a run of that level or a higher one passed on a clean tree at the current revision: use it before you push or ask for a merge. A receipt is evidence for the revision it names and no other.

## Not covered here

Parity or performance test setups, CI configuration of the framework, the typed mock RPC helpers of `component-testing.md`, test levels for a project that only holds addons (use sections 1 to 3 there). The release path for changed addons: `erp module upgrade --identity-previous <release>`, `erp module identity-activate` and `erp module identity-enroll --installed --legacy-release <release>` work on prepared release directories (`REVISION`, `PACKAGE.json` with per-addon receipts), whose preparation `docs/deployment.md` does not describe yet.

## Sources

- docs/addon-guide/cli.md
- docs/addon-guide/data-only-addon.md
- docs/addon-guide/component-testing.md
- docs/addon-guide/models.md
- docs/addon-guide/auth.md
- docs/addon-guide/access-rules.md
- docs/addon-guide/demo-data.md
- addons/acceptance_notes/tests/test_acceptance_notes.rs
- addons/acceptance_notes/Cargo.toml
- addons/product/tests/install.rs
- addons/product/Cargo.toml
- addons/uom/tests/install.rs
- addons/uom/tests/support/guard_fixture.rs
- scripts/check.sh
- scripts/install.sh
- docs/install.md
- docs/development.md
- CONTRIBUTING.md
- addons/mail/Cargo.toml
- crates/erp-suite-hr/Cargo.toml
- crates/erp-suite-hr/src/lib.rs
- crates/erp-suite-hr/tests/hr_actions.rs
- crates/erp-suite-sale/tests/support/report_access.rs
- scripts/check-layers.py
- docs/deployment.md
- crates/erp-cli/src/args.rs
- crates/erp-cli/src/lib.rs
- crates/erp-cli/src/module.rs
- crates/erp-cli/src/live.rs
- crates/erp-cli/src/human.rs
- crates/erp-cli/src/identity.rs
- crates/erp-cli/src/node.rs
- crates/erp-cli/src/server_runtime.rs
- crates/erp-cli/build.rs
- crates/erp-cli/src/native_addons/names.rs
- crates/erp-cli/tests/db_lifecycle.rs
- crates/erp-cli/tests/identity_cli.rs
- crates/erp-modules/src/system.rs
- crates/erp-modules/src/system/installed_identity.rs
- crates/erp-modules/src/artifact_identity.rs
- crates/erp-modules/src/artifact_paths.rs
- crates/erp-modules/src/node_digest.rs
- crates/erp-modules/tests/installed_identity.rs
- crates/erp-orm/src/node/error.rs
- crates/erp-data/src/load/error.rs
- crates/erp-suite-hr/tests/hr_install.rs
- web/pnpm-workspace.yaml
