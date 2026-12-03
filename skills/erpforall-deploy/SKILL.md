---
name: erpforall-deploy
description: Build, deploy, upgrade and roll back an ERPForAll server - release binaries, fast client assets-only deploys with build-human-ui.mjs, targeted module upgrades, identity-enroll, .erpaddon WebAssembly package hot-deploys, server.toml, reverse proxy, health checks and PostgreSQL 18 backups. Use when shipping code or client asset changes to a server, upgrading modules, or setting up a deployment pipeline.
---

# Deploy and upgrade ERPForAll

For a new rollout or legacy cutover, use `erpforall-functional-implementation` and `erpforall-data-migration` for the business and data gates. This skill covers the technical release, not business acceptance.

A serving node needs three artifacts from a build machine: the `erp` binary, a clean `addons/` directory with **no symbolic links** (no `node_modules` or `target`), and the compiled client assets directory (`web/dist/human-ui/` containing `manifest.json`, `client.<sha>.js` and `client.<sha>.css`).

Always rehearse database upgrades on a restored copy of the database first.

## 1. Full release build

From a checkout of the framework repository:

```sh
cargo build --release -p erp-cli --bin erp -p erp-ui-compiler-cli --bin erp-ui-compile
eval "$(scripts/web-toolchain.sh env)"
pnpm --dir web install --frozen-lockfile
ERP_UI_COMPILER="$PWD/target/release/erp-ui-compile" node web/scripts/build-human-ui.mjs \
  --addons web,approvals,ai_base,analytic,account,reporting,stock_account,hr,crm,helpdesk,theme_office_blue
rsync -a --delete --exclude node_modules --exclude target addons/ /srv/erp/addons/
install -m 0755 target/release/erp /usr/local/bin/erp
mkdir -p /srv/erp/assets && cp -r web/dist/human-ui/. /srv/erp/assets/
```

Include every installed addon that ships `static/client.json` in `--addons` (always starting with `web`). The kit tool `erpforall-build-external build-assets --framework-root . --addons auto` discovers every addon with `static/client.json` automatically.

Point `server.toml` at the deployed assets manifest:

```toml
addons_path = ["/srv/erp/addons", "/srv/custom-addons"]
assets_manifest = "/srv/erp/assets/manifest.json"
```

## 2. Choose the fastest safe deploy path

| What changed | What to rebuild & copy | Database command | Server restart |
|---|---|---|---|
| **Client UI assets only** (JS/TS/CSS/templates/static images) with **no** DB schema/data/view changes | Rebuild `web/dist/human-ui/` (`build-human-ui.mjs`). If any changed file lives inside a linked native addon directory, also rebuild `erp` (see note below). | **None** — skip `erp module upgrade`. | Restart `erp server` so it reloads `assets_manifest` and serves the new hashed bundle. |
| **Data-only external addon** (`models/*.toml`, XML views/menus/data, CSV access) | Copy the updated folder under `/srv/custom-addons/` (no symlinks). | `erp module identity-enroll` (if already installed) + `erp module upgrade -d <db> <addon> --config server.toml` + `erp db publish-grants --config server.toml` | Restart `erp server`. |
| **External `.erpaddon` WASM package** | `erp addon build` + `erp addon package` | `erp addon upgrade <pkg>.erpaddon -d <db> --config server.toml --approve <caps>` | No restart on an unbound node; drain & restart on a membership-bound server. |
| **Native Rust addon or core framework** (models, methods, XML/CSV data, migrations) | Full release build (`erp`, `addons/`, `assets/`). | Targeted `erp module upgrade -d <db> <changed_modules> --config server.toml` + `erp db publish-grants --config server.toml` | Stop before upgrade; start after `publish-grants`. |

### Fast assets-only deploy (skipping DB module upgrade)

When a change only touches browser client code, stylesheets, templates or static images (and no `models/*.toml`, XML views/actions/menus, security CSVs, or migrations changed):

1. Build the client bundle without touching PostgreSQL:
   ```sh
   eval "$(scripts/web-toolchain.sh env)"
   ERP_UI_COMPILER="$PWD/target/release/erp-ui-compile" \
     ERP_UI_OUTPUT_DIR=/tmp/erp-assets \
     node web/scripts/build-human-ui.mjs --addons web,reporting,account,hr,crm,helpdesk,theme_office_blue
   ```
   (Or run `erpforall-build-external build-assets --framework-root . --addons auto --out-dir /tmp/erp-assets`.)
2. **Native file-hash rule (`crates/erp-cli/build.rs`)**: the `erp` binary embeds a content digest of every file inside each native addon it links. If you edited files inside a linked native addon folder (such as `addons/web/static/...` or `addons/base/static/...`) and sync those files into `/srv/erp/addons/`, you must also rebuild and deploy `target/release/erp` — otherwise `erp server` refuses to start with `Addon '<name>' available files do not match linked native content`. When you only replace `/srv/erp/assets/` from the built bundle (leaving linked native addon files untouched if they are not served directly from `addons/`), or after a fast incremental `cargo build --release -p erp-cli --bin erp`, you still skip `erp module upgrade` and `pg_dump` schema downtime.
3. Atomically swap `/srv/erp/assets/` (keep the previous directory until health passes) and restart `erp server`.
4. Verify `GET /erp/health/ready` returns HTTP 200 and that the browser loads the new hashed `client.<sha>.js` / `client.<sha>.css` from `manifest.json`.

## 3. Targeted module upgrades & identity enrollment

Upgrading `base` upgrades every installed module that depends on `base`. When only specific addons changed, upgrade only those modules (their installed dependents are included automatically):

```sh
# 1. Inspect the upgrade plan without writing to PostgreSQL
erp module upgrade -d erp my_addon --config /srv/erp/private/server.toml --dry-run

# 2. Stop the server, swap binary/addons/assets, then upgrade
erp module upgrade -d erp my_addon --config /srv/erp/private/server.toml

# 3. Publish SQL grants for the runtime role and restart
erp db publish-grants --config /srv/erp/private/server.toml
```

- **Content receipts (`identity-enroll` / `--identity-previous`)**: every install records a content receipt per addon. If an installed addon's files changed on a development or recovery database, enroll the reviewed files before upgrading:
  ```sh
  erp module identity-enroll --config /srv/erp/private/server.toml \
    --operator "<operator>" --note "<reason>" my_addon
  ```
  For a forward release upgrade against a verified previous release directory, pass `--identity-previous <prev-release-dir>` to `erp module upgrade`.
- **Login helper**: if an upgrade changes login selection requirements, run `erp cluster login-selection publish`.
- **Exit codes (`erp module`)**: `0` ok, `1` refused (unknown module, bad dependencies, uninitialized DB), `3` database busy, `4` step failed and rolled back.

## 4. External `.erpaddon` WebAssembly package deploy

Custom addons developed outside the main repository as WebAssembly packages install and upgrade without replacing the `erp` binary (see `erpforall-wasm-addons` and `erpforall-external-addons`):

```sh
erp addon build my_addon --target wasm --addons-path /srv/erp/addons,/srv/custom-addons
erp addon package my_addon --addons-path /srv/erp/addons,/srv/custom-addons -o my_addon-1.0.0.erpaddon
erp addon install my_addon-1.0.0.erpaddon -d erp --config /srv/erp/private/server.toml --approve none
# Later release:
erp addon upgrade my_addon-1.1.0.erpaddon -d erp --config /srv/erp/private/server.toml --approve none
```

- `--approve` is mandatory and must match the exact capabilities requested (`none` when none).
- If the package ships client code under `static/dist/`, pass `--ack-client-digest <sha256>` printed by `erp addon package`.
- Keep package source directories out of the server's `addons_path`.

## 5. Server configuration, proxy and health

Key `server.toml` rules (`docs/deployment.md`):

- Unknown keys are refused. Secret files (`database_url_file`, `owner_database_url_file`, `node_database_url_file`, `proxy_token_file`, `field_key_file`) must be regular mode-600 files, never symlinks.
- Never expose `proxy_mode = "direct"` to a network. Behind TLS termination, set:
  ```toml
  bind = "127.0.0.1:8069"
  public_origin = "https://erp.example.com"
  proxy_mode = "authenticated"
  trusted_proxies = ["127.0.0.1"]
  proxy_token_file = "proxy-token"   # 64 lowercase hex chars (openssl rand -hex 32)
  ```
- The reverse proxy must send `X-Erp-Proxy-Token`, clear `Forwarded` (`Forwarded ""`), and set `X-Forwarded-For` to the single client IP (`$remote_addr`, never appending client-supplied headers).
- Health check: `GET /erp/health/ready` returns HTTP `200` when ready and `503` while settling or unable to renew its lease (does not require the proxy token). Inspect cluster nodes with `erp cluster nodes -d erp`.
- Background jobs: enable with `jobs_run_in_app = true` (optionally narrow with `jobs_in_app_kinds = [...]`).

## 6. Backups and rollback (PostgreSQL 18)

Always use PostgreSQL **18** `pg_dump` / `pg_restore` (older client versions refuse to dump a PG 18 server):

```sh
pg_dump -h db.example.com -U erp_owner -Fc erp -f erp-$(date +%F).dump
pg_restore --list erp-$(date +%F).dump | head
```

To roll back a failed upgrade:

1. Stop `erp server`.
2. Restore the pre-upgrade dump into a fresh database (`createdb` + `pg_restore -d <new_db> <dump>`).
3. Restore the previous `erp` binary, `/srv/erp/addons/` and `/srv/erp/assets/`.
4. Point `server.toml` at the restored database and start `erp server`.

## Not covered here

Multi-node rollout windows (`erp cluster rollout open|close|status`), S3 presigned attachment handoffs, OIDC key rotation, company SMTP relay profiles, and encrypted field key rotation: see `docs/deployment.md` and `docs/install.md`.

## Sources

- docs/deployment.md
- docs/install.md
- docs/addon-guide/cli.md
- docs/addon-guide/modules.md
- docs/addon-guide/wasm-addons.md
- crates/erp-cli/src/args.rs
- crates/erp-cli/build.rs
- web/scripts/build-human-ui.mjs
