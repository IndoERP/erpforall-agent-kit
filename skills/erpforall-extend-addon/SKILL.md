---
name: erpforall-extend-addon
description: Extend an existing ERPForAll addon from a new addon - add fields to someone else's model, add a column or field to their form, add access rows, without editing the original. Use for requests like "add a field to the contact form" or "customize the product addon".
---

# Extend an existing addon (without editing it)

Never edit another addon's files. Make a new addon that depends on it and contributes three things.

## 1. Fields on the existing model

Data-only (`models/10_extra.toml`):

```toml
[[model]]
extend = "res.partner"

[[model.field]]
name = "nickname"
type = "char"
string = "Nickname"
```

Native: `#[extend(Book)] pub struct BookIsbn { #[field(char, size = 13)] pub isbn: Option<Arc<str>>, }` in a crate that depends on the owner's crate; override methods with `#[method(override)]` and `sup: Super`. With `extend`, the model keeps the kind (abstract, transient) of the model it extends (not for a `model_ref!` type, see below). Redefining a field merges attributes.

Native, without the owner's crate: name the model with `erp_sdk::model_ref!`, so your crate can depend on `erp-sdk` alone; the owner stays in `depends` of `manifest.toml` and `addon!`. `crm`, `sale_crm`, `approvals` and `web_map` work this way. The macro names a model another addon declares, natively or in a data-only addon's `models/*.toml`. Condensed from `crm`:

```rust
erp_sdk::model_ref!(pub Partner = "res.partner" { email: Option<Arc<str>>, phone: Option<Arc<str>> });

#[extend(Partner, addon = "crm")]
pub struct PartnerMatching {
    #[field(char, compute = "_compute_crm_match_keys", store = true, index = "btree_not_null", string = "CRM Email Match")]
    pub crm_email_key: Option<Arc<str>>,
    #[field(char, compute = "_compute_crm_match_keys", store = true, index = "btree_not_null", string = "CRM Phone Match")]
    pub crm_phone_key: Option<Arc<str>>,
}

#[methods(Partner, addon = "crm")]
impl PartnerMatching {
    #[compute(depends = ["email","phone"])]
    fn _compute_crm_match_keys(batch: &mut Batch<'_, Partner>) -> Result<()> {
        for i in batch.indices() {
            let email = batch.get(i, Partner::EMAIL)?;
            let phone = batch.get(i, Partner::PHONE)?;
            batch.set(i, Self::CRM_EMAIL_KEY, email_key(email.as_deref()))?; // email_key, phone_key: helpers in the same file
            batch.set(i, Self::CRM_PHONE_KEY, phone_key(phone.as_deref()))?;
        }
        Ok(())
    }
}
```

- `model_ref!(pub Name = "model.name")` alone gives the type. Add `{ field: Type, ... }` only for the owner's fields you read or write; each becomes a handle `Name::FIELD`. The type follows the field kind, for example `Option<Arc<str>>` (char, text, html, selection), `bool`, `i32`, `Decimal` (float, monetary), `Option<Date>`, `Option<RecId>` or `Many2one<C>` (many2one), `X2many<C>` (one2many, many2many); another type, or a field named twice, does not compile. Your own fields go in `#[extend]`.
- Pass the type to `#[extend(...)]` and `#[methods(...)]`. `addon = "<your addon>"` names your addon (the one that owns the extension; default: the crate's `addon!`); the shipped addons write it. The type also works as an `inherit` parent of your own model: `crm.lead` inherits `mail.thread` and `mail.activity.mixin` this way (`addons/crm/src/lead.rs`).
- An `#[extend]` of a model that is not in the registry stops the install: `Model '<name>' does not exist in registry.` The field list is checked only for WebAssembly packages, whenever the registry they run in is built (install, upgrade, server start; skill `erpforall-wasm-addons`); in a native addon a handle naming a field the model lacks fails when it is read: `Invalid field '<name>' on '<model>'`.

Fields added to a model get columns at install and upgrade. A required field needs a default when the table already has rows, or the schema update stops and changes nothing.

- Re-declaring a field with one attribute changes only that attribute (a bridge re-declares a field with `tracking = true` alone; see `erpforall-chatter`).
- New selection values from a native extension: `#[field(selection, selection_add = [("archived", "Archived")], ondelete = [("archived", "set default")])]`; the policies are `set null`, `cascade` and `set default` (which needs a declared default), and a required selection must pick a non-null policy.
- A model declared with `owner_only_stored_fields` accepts new columns only from its owner and the co-owners it names: your extension may add only fields without a column of their own (non-stored computed or related, one2many, a many2many on its own relation table) and is refused with a `Programming` error naming the owner otherwise. Keep extra data in a companion model of your own.
- To give another addon's model a chatter without making that addon depend on `mail`, write a bridge addon with `auto_install = true` (skill `erpforall-chatter`).

## 2. Override methods (`#[method(override)]` and `super`)

Override a non-sealed method in `#[methods(Model)]` with `#[method(override)]` and a `sup: Super` parameter (works in both native crates and WebAssembly `.erpaddon` packages; `super` crosses between them):

```rust
#[methods(Partner, addon = "my_ext")]
impl PartnerMatching {
    #[method(override)]
    async fn create(
        this: &RecordSet<Partner>,
        tx: &mut Transaction,
        sup: Super,
        vals: Vec<Vals<Partner>>,
    ) -> Result<RecordSet<Partner>> {
        sup.call(tx, this.as_records(), vals).await
    }
}
```

Overrides run newest first in load order (dependency depth, then name); several addons can extend the same model and method independently. `rpc` is refused on an `override`. Sealed methods (`#[method(sealed)]`, constraints, onchanges, and security/config models such as `res.users`, `res.groups`, `ir.access`, `res.users.apikeys`, `ir.config_parameter`) refuse overrides at registry build.

## 3. A view that inherits

```xml
<record id="partner_form_nickname" model="ir.ui.view">
    <field name="name">res.partner.form.nickname</field>
    <field name="model">res.partner</field>
    <field name="inherit_id" ref="base.partner_form"/>
    <field name="arch" type="xml">
        <xpath expr="//field[@name='phone']" position="after">
            <field name="nickname"/>
        </xpath>
    </field>
</record>
```

Find the parent view's external id in the owner addon's data files (for contacts, `base.partner_list`, `base.partner_form`, `base.partner_search` live in `addons/base/data/partner_views.xml`). Supported `position` values are `inside` (default), `after`, `before`, `replace` (`mode="outer"` with optional `$0` clone, or `mode="inner"`), `attributes` (`<attribute name="..." add="..." remove="..." separator="..."/>`) and `move`. Select by `@name`, never by a translated attribute (`string`, `help`, `placeholder`, `confirm`, `title`). A view that names a field the model lacks fails the install.

## 4. Manifest, menus and access

```toml
name = "Partner Nickname"
version = "1.0.0"
license = "MIT OR Apache-2.0"
depends = ["base"]
data = ["views/partner_nickname_views.xml"]
```

Extending a model you do not own needs no new access rows for the new fields unless you restrict them (`groups = "..."` on the field). A new model of your own needs rows in `security/ir.access.csv` (see `erpforall-security`). To add a submenu under another addon's app menu, use a standalone `<menuitem parent="other_addon.menu_id" .../>`. `depends` must name every addon whose models, views or ids you use, and an addon that overrides another must depend on it.

For developing custom extension addons in a separate standalone Git repository outside the main ERPForAll checkout (with `addons_path`, `.erpaddon` WASM packages and `erpforall-build-external`), see skill `erpforall-external-addons`.

## Check

`erpforall-addon-lint addons/partner_nickname --addons-path addons` then install on a throwaway database.

## Not covered here

Replacement values and callbacks for selection cleanup (the lower-level registry API of `cross-addon-extension.md`), extending a table that already holds many rows (`models.md`, "Extending a table that already holds many rows"), custom `x_` fields created at runtime for one database (`cross-addon-extension.md`).

Also not covered: extending an abstract or transient model through a `model_ref!` type (the type declares a regular model, `#[extend]` takes that kind by default, and the registry refuses an extension that changes a model's kind: `check_extension` in `crates/erp-registry/src/compose.rs`).

## Sources

- docs/addon-guide/cross-addon-extension.md
- docs/addon-guide/data-only-addon.md
- docs/addon-guide/views.md
- docs/addon-guide/models.md
- docs/addon-guide/two-addon-tutorial.md
- addons/base/data/partner_views.xml
- addons/contacts/views/contacts_views.xml
- crates/erp-macros/src/lib.rs
- crates/erp-macros/src/model_ref.rs
- crates/erp-macros/src/model.rs
- crates/erp-fields/src/cell.rs
- crates/erp-orm/src/typed_rel.rs
- crates/erp-orm/src/read.rs
- crates/erp-registry/src/compose.rs
- crates/erp-modules/src/package_runtime.rs
- crates/erp-modules/src/system.rs
- crates/erp-modules/src/wasm_lifecycle.rs
- addons/crm/src/qualification.rs
- addons/crm/src/lead.rs
- addons/crm/src/lib.rs
- addons/crm/manifest.toml
- addons/crm/Cargo.toml
- addons/web_map/src/lib.rs
- addons/approvals/src/configuration.rs
- crates/erp-sdk/src/native.rs
- addons/sale_crm/src/lib.rs
