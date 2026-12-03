---
name: erpforall-external-addons
description: Develop, build, inherit and override custom ERPForAll addons in a separate standalone Git repository outside the main ERPForAll repo - data-only external repos, WebAssembly (.erpaddon) external repos, custom native distributions, full model inherit/extend, method overrides with super, view xpath inheritance, menu/action/security overrides, client patches, and the erpforall-build-external CLI. Use when creating or maintaining custom modules in their own repository or extending core models, methods and views.
---

# Custom addons in a standalone repository (and complete inherit/override guide)

Before proposing a new surface or addon, use `erpforall-development-patterns` to check whether the existing workflow can be reused or extended.

You do **not** need to fork or edit the main ERPForAll repository to build custom addons. Keep your custom addons in their own Git repository and combine them with an ERPForAll checkout or deployment using `addons_path` or `.erpaddon` WebAssembly packages.

## 1. Choose the external addon kind

| Kind | Lives in your repo | How it reaches the server | Best for |
|---|---|---|---|
| **Data-only** | `addons/<name>/` (`manifest.toml`, `models/*.toml`, XML/CSV) | Add your folder to `addons_path = ["/srv/erp/addons", "/srv/my-repo/addons"]`, then `erp module install`. | Custom models, extra fields (`extend`), related fields, view/menu/action/report overrides, access rules, default/demo data. Zero compilation. |
| **WebAssembly (`.erpaddon`)** | `addons/<name>/` with `Cargo.toml`, `src/lib.rs`, `[wasm] sdk_version = "1.0"` | Build with `erp addon build --target wasm` + `erp addon package`, install with `erp addon install` without rebuilding `erp`. | Custom Rust business logic, `#[extend]`, `#[method(override)]` with `super`, `#[method(wire, rpc)]`, `#[compute]`, `#[constrains]`, `create`/`write`/`unlink` hooks — fully outside the core repo. |
| **Custom native distribution** | Separate workspace linking your crate alongside `erp-cli` | Build a custom `erp` binary (and client assets via `build-human-ui.mjs` if shipping Elang widgets). | Native-only capabilities: `#[onchange]`, SQL/`#[migration]` scripts, `selection_add`, `#[rpc(...)]`, binary/company-dependent fields, or custom Elang widgets/themes. |

Start with **data-only** or **WASM (`.erpaddon`)** so you can upgrade the upstream `erp` binary independently.

## 2. Standalone repository layout

```text
my-erp-addons/
  README.md
  .gitignore
  scripts/
    build.sh                  # thin wrapper calling erpforall-build-external
  addons/
    my_custom_addon/
      manifest.toml
      models/10_models.toml   # data-only models/extensions (optional for WASM/native)
      security/ir.access.csv
      views/my_custom_addon_views.xml
      # For a WebAssembly (.erpaddon) external addon, also add:
      Cargo.toml
      src/lib.rs
```

### Scaffolding and building with `erpforall-build-external`

This kit ships `tools/build-external.py` (installed as `erpforall-build-external`):

```sh
# 1. Scaffold a standalone repository (data-only or wasm)
erpforall-build-external init ./my-erp-addons my_custom_addon --kind data-only --framework-root /path/to/ERPForAll
# or with Rust WASM business logic:
erpforall-build-external init ./my-erp-addons my_custom_addon --kind wasm --framework-root /path/to/ERPForAll

# 2. Explore core + your models before writing code
erpforall-addon-graph --framework-root /path/to/ERPForAll --addons-path ./my-erp-addons/addons context "extend res.partner"

# 3. Static lint against core addons
erpforall-build-external lint ./my-erp-addons/addons/my_custom_addon --framework-root /path/to/ERPForAll

# 4. Build / package (data-only verifies clean symlink-free bundle; wasm runs erp addon build + package)
erpforall-build-external build ./my-erp-addons/addons/my_custom_addon \
  --framework-root /path/to/ERPForAll --out-dir ./my-erp-addons/dist

# 5. Fast client assets-only build (when customizing web UI assets in a framework checkout)
erpforall-build-external build-assets --framework-root /path/to/ERPForAll --addons auto --out-dir ./dist/assets
```

### Standalone `Cargo.toml` for an external WASM addon

Cargo applies `[patch.crates-io]` only at the top-level workspace root. Until `erp-sdk` is published to a crate registry, point `erp-sdk` at your ERPForAll checkout and mirror its three `[patch.crates-io]` entries in your standalone repository's root `Cargo.toml` (or the addon's `Cargo.toml` if it is its own workspace):

```toml
[package]
name = "erp-addon-my_custom_addon"
version = "1.0.0"
edition = "2024"
license = "MIT OR Apache-2.0"
publish = false

[workspace]

[dependencies]
erp-sdk = { path = "/path/to/ERPForAll/crates/erp-sdk" }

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
hyper = { path = "/path/to/ERPForAll/vendor/hyper" }
tokio-postgres = { path = "/path/to/ERPForAll/vendor/tokio-postgres" }
html5ever = { path = "/path/to/ERPForAll/vendor/html5ever-bounded" }
```

And in `addons/my_custom_addon/manifest.toml`:

```toml
name = "My Custom Addon"
summary = "Standalone custom addon"
version = "1.0.0"
license = "MIT OR Apache-2.0"
author = "Addon Author"
category = "Custom"
depends = ["base"]
data = [
    "security/ir.access.csv",
    "views/my_custom_addon_views.xml",
]

[wasm]
sdk_version = "1.0"
```

Keep the WASM addon's source folder **outside** the server's `addons_path`; install the built `.erpaddon` archive with `erp addon install my_custom_addon-1.0.0.erpaddon -d <db> --config server.toml --approve none` (see `erpforall-wasm-addons`).

## 3. Complete inherit and override guide

Never edit files in the main ERPForAll addons. Put all customizations in your own addon and list every addon whose models, views or external IDs you touch in `depends` (both `manifest.toml` and `erp_sdk::addon!`).

### A. Model inheritance (`inherit` mixins & prototype inheritance)

Use `inherit` when defining a **new** model that reuses fields and behavior from one or more parent/mixin models (such as `mail.thread` or `mail.activity.mixin`).

Data-only (`models/10_ticket.toml`):

```toml
[[model]]
name = "my_custom_addon.ticket"
description = "Support Ticket"
inherit = ["mail.thread", "mail.activity.mixin"]

[[model.field]]
name = "name"
type = "char"
string = "Subject"
required = true
```

Native or WASM Rust using `model_ref!` (no Rust crate dependency on the parent addon required):

```rust
use erp_sdk::prelude::*;

erp_sdk::model_ref!(pub MailThread = "mail.thread");
erp_sdk::model_ref!(pub MailActivity = "mail.activity.mixin");

#[model(name = "my_custom_addon.ticket", inherit = [MailThread, MailActivity])]
pub struct Ticket {
    #[field(char, required = true, string = "Subject")]
    pub name: Arc<str>,
}
```

### B. Extending an existing model (`extend` / `#[extend]`)

Use `extend` to add fields or methods to an existing model **in place** without creating a new table.

Data-only (`models/20_partner.toml`):

```toml
[[model]]
extend = "res.partner"

[[model.field]]
name = "customer_tier"
type = "selection"
string = "Customer Tier"
selection = [["standard", "Standard"], ["vip", "VIP"]]
default = "standard"

[[model.field]]
name = "account_manager_id"
type = "many2one"
comodel = "res.users"
ondelete = "set null"

[[model.field]]
name = "account_manager_name"
type = "char"
related = "account_manager_id.name"
```

Rust (works in **both** native crates and WASM `.erpaddon` packages using `model_ref!`):

```rust
use erp_sdk::prelude::*;

erp_sdk::addon!(name = "my_custom_addon", depends = ["base"]);

#[cfg(feature = "component")]
erp_sdk::export_component!();

erp_sdk::model_ref!(pub Partner = "res.partner" {
    name: Option<Arc<str>>,
    email: Option<Arc<str>>,
});

#[extend(Partner, addon = "my_custom_addon")]
pub struct PartnerTier {
    #[field(char, string = "External Code")]
    pub external_code: Option<Arc<str>>,
}
```

Rules for model extensions:

- **Model kind preserved**: `extend` keeps the parent model's kind (regular, abstract, transient). Do not change kind.
- **Required fields on existing tables**: adding a `required = true` stored field to a table that already holds rows requires a `default` (otherwise schema sync refuses).
- **Single-attribute re-declaration (native)**: re-declaring an existing field with one attribute (for example `tracking = true` in a chatter bridge) merges only that attribute.
- **Adding selection values (`selection_add`, native & TOML)**:
  - Native: `#[field(selection, selection_add = [("archived", "Archived")], ondelete = [("archived", "set default")])]`. Policies: `"set null"`, `"cascade"`, `"set default"` (requires a default). Required selections must pick a non-null policy. (Not yet supported in WASM packages.)
  - TOML: `selection_add = [["archived", "Archived"]]`, `ondelete = "set default"` (or `"set <val>"`).
- **`owner_only_stored_fields`**: models marked `owner_only_stored_fields` accept new DB columns only from their owner and listed co-owners. Your extension may still add non-stored computed/related fields, `one2many`, or `many2many`, or store extra columns in a companion model of your own referencing the parent via `many2one`.

### C. Overriding methods (`#[method(override)]` and `super`)

Override any non-sealed method in `#[methods(Model)]` with `#[method(override)]` and a `sup: Super` parameter:

```rust
#[methods(Partner, addon = "my_custom_addon")]
impl PartnerTier {
    #[method(override)]
    async fn create(
        this: &RecordSet<Partner>,
        tx: &mut Transaction,
        sup: Super,
        mut vals: Vec<Vals<Partner>>,
    ) -> Result<RecordSet<Partner>> {
        for v in &mut vals {
            // Inspect or adjust values before delegating to super
            if v.get(PartnerTier::EXTERNAL_CODE)?.is_none() {
                v.set(PartnerTier::EXTERNAL_CODE, Some(Arc::from("EXT-NEW")))?;
            }
        }
        sup.call(tx, this.as_records(), vals).await
    }

    #[method(wire, rpc)]
    async fn action_sync_code(this: &RecordSet<Partner>, tx: &mut Transaction) -> Result<bool> {
        let partner = this.ensure_one()?;
        let name = partner.get(tx, Partner::NAME).await?.unwrap_or_default();
        partner.set(tx, PartnerTier::EXTERNAL_CODE, Some(Arc::from(format!("CODE-{name}")))).await?;
        Ok(true)
    }
}
```

Method override rules:

- **Execution order**: overrides run **newest first** in load order (dependency depth, then addon name). Multiple independent addons can override the same method and chain through `sup.call(...)`.
- **Cross-boundary `super`**: native and WebAssembly overrides join the same chain; `super` crosses between them in both directions.
- **CRUD hooks (`create`, `write`, `unlink`)**: use the native signatures without `wire`. A `create` override in WASM must return the exact records created by `super`; skipping `super` skips the base method too.
- **`rpc` exposure**: never allowed on `#[method(override)]` or `_`-prefixed names. Add `#[method(wire, rpc)]` only on new public methods (for button calls with no arguments, accept `Option<T>`).
- **Sealed methods**: `#[method(sealed)]`, constraints, onchanges, and record methods on security/config models (`res.users`, `res.groups`, `ir.access`, `res.users.apikeys`, `ir.config_parameter`) refuse overrides at registry build.

### D. View inheritance (`inherit_id`, `<xpath>`, and shorthand selectors)

Extend another addon's view by creating an `ir.ui.view` record with `inherit_id` pointing to the parent view's external ID (`module.xml_id`):

```xml
<?xml version="1.0" encoding="utf-8"?>
<erp>
    <record id="partner_form_tier" model="ir.ui.view">
        <field name="name">res.partner.form.tier</field>
        <field name="model">res.partner</field>
        <field name="inherit_id" ref="base.partner_form"/>
        <field name="priority" eval="20"/>
        <field name="arch" type="xml">
            <!-- Insert after a field (xpath or shorthand <field name="phone" position="after">) -->
            <xpath expr="//field[@name='phone']" position="after">
                <field name="external_code"/>
            </xpath>

            <!-- Append inside a container (default position is "inside") -->
            <xpath expr="//sheet" position="inside">
                <group string="Custom">
                    <field name="customer_tier"/>
                </group>
            </xpath>

            <!-- Modify attributes (or merge list/expression attributes with add/remove/separator) -->
            <xpath expr="//field[@name='email']" position="attributes">
                <attribute name="required">1</attribute>
                <attribute name="class" add="o_highlight" separator=" "/>
            </xpath>

            <!-- Replace a node (outer default, $0 clones original; empty body removes node; mode="inner" replaces children only) -->
            <!-- <xpath expr="//field[@name='website']" position="replace"/> -->

            <!-- Move an existing node into another container -->
            <!-- <xpath expr="//sheet" position="inside"><xpath expr="//field[@name='vat']" position="move"/></xpath> -->
        </field>
    </record>
</erp>
```

View inheritance rules:

- **Supported `position` values**: `inside` (default), `after`, `before`, `replace` (`mode="outer"` with optional `$0` clone or `mode="inner"`), `attributes`, and `move`.
- **Attribute merging**: for `class`, use `add="..."` / `remove="..."` with `separator=" "`; for Python expressions (`invisible`, `readonly`, `required`, `column_invisible`, `decoration-*`), use `add="..."` with `separator="and"` (default) or `separator="or"`.
- **Selector grammar**: location steps (`/`, `//`, child), 1-based sibling index `[n]`, `[@name='...']`, `[@attr]`, `[text() = '...']`, `hasclass('c1', 'c2')`, `not(...)`, `and`/`or`. Prefer short anchored expressions like `//field[@name='phone']`.
- **Translated Attribute Gate**: selecting by translated attributes (`string`, `help`, `placeholder`, `confirm`, `title` or `t-attf-*`) is strictly rejected (`ViewError::TranslatedAttributeSelector`). Always select by `@name` or CSS class.
- **Ordering**: extensions apply in `(priority, id)` order; `inherit_id` cycles and unknown fields fail the install immediately.

### E. Menu, action, security and data overrides

- **Add a submenu under another app**: use a standalone `<menuitem id="my_sub" name="Custom" parent="sale.menu_sale_root" action="my_action" sequence="90"/>`.
- **Override a child menu icon**: `web_icon` on nested `<menuitem>` is root-only; to set or override `web_icon` on a child menu, update the `ir.ui.menu` record directly:
  ```xml
  <record id="other_addon.some_menu" model="ir.ui.menu">
      <field name="web_icon">lucide:sparkles</field>
  </record>
  ```
- **Update non-`noupdate` records**: reference the target's fully qualified `id="other_addon.record_id"` in your XML data file to overwrite specific fields (for example an `ir.actions.act_window`'s `view_mode` or `context`).
- **Update `noupdate="1"` records**: never rely on plain XML reloads after initial install; ship a migration in a native addon (skill `erpforall-migrations`).
- **Security**: extending fields on someone else's model needs no extra `ir.access.csv` row unless you guard fields with `groups`. Any new model you add requires rows in `security/ir.access.csv` (and `company_access` / record rules if multi-company; see `erpforall-security`).

### F. Client UI extensions, patches and themes (native addons)

When building a custom native distribution with web client extensions (skill `erpforall-client-extensions`):

- Prefer additive registries (`registerFieldWidget`, `registerListHeaderExtension`, `registerControlPanelExtension`, `registerCogMenuItem`, `registerSystrayItem`, `registerCommandProvider`).
- To patch an existing Elang class method, register inside an exported synchronous `register(ctx)` callback with `ctx.patch(Class, sup => ({ method() { return sup.method.call(this); } }))` and verify no silent conflict with `node web/scripts/lint-patches.mjs tsconfig.json patches.json`.
- For branding or themes without editing `web`, ship a database appearance addon (`<addon>.appearance` + `static/src/theme.css` targeting `[data-office-theme="<name>"]`) or a single brand addon (`static/brand/icon.svg`, `logo.svg`, `logo-dark.svg`).

## Not covered here

Packaging a third-party native addon into a custom `erp-cli` binary fork (`crates/erp-cli/Cargo.toml` and `crates/erp-cli/src/linked_addons.rs`), database-local runtime `x_` fields (`Overlay`), and signing/distributing `.erpaddon` archives across registries: see `modules.md`, `cross-addon-extension.md`, `wasm-addons.md` and `erpaddon-package.md`.

## Sources

- docs/addon-guide/cross-addon-extension.md
- docs/addon-guide/data-only-addon.md
- docs/addon-guide/views.md
- docs/addon-guide/modules.md
- docs/addon-guide/wasm-addons.md
- docs/addon-guide/erpaddon-package.md
- docs/addon-guide/client-extensions.md
- docs/addon-guide/human-client-extensions.md
- docs/deployment.md
- Cargo.toml
- examples/wasm/sample_library_wasm/Cargo.toml
- examples/wasm/sample_library_wasm/manifest.toml
- examples/wasm/sample_library_wasm/src/lib.rs
- addons/crm/src/qualification.rs
- addons/crm/src/lead.rs
- addons/theme_office_blue/src/lib.rs
- crates/erp-cli/src/args.rs
- web/scripts/build-human-ui.mjs
