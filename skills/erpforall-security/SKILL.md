---
name: erpforall-security
description: Set access control for an ERPForAll addon - security/ir.access.csv rows (permissions and restrictions), res.groups records, field-level groups, record domains with user.id and company_ids, company_access declarations, a narrow sudo(true) after the caller's own access check, user-writable preferences. Use when a model needs access rights, per-user or per-company record rules, a custom group, or code that must read or write past the user's rights.
---

# Security: access rows, groups, field access

Without an access row nobody but the superuser can read or write a model. Rows live in `security/ir.access.csv` (listed first in the manifest `data`).

```csv
id,name,model_id/id,group_id/id,operation,domain
note_user,Own notes,acceptance_notes.model_acceptance_notes_note,base.group_user,crud,"[('owner_id', '=', user.id)]"
note_admin,Manage notes,acceptance_notes.model_acceptance_notes_note,base.group_system,crud,
note_company,Allowed companies,acceptance_notes.model_acceptance_notes_note,,crud,"[('company_id', 'in', company_ids)]"
```

| Column | Meaning |
|---|---|
| `id` | External id of the row inside the addon. |
| `name` | Label. |
| `model_id/id` | `<addon>.model_<model name with dots as underscores>`: model `sample_library.book` is `sample_library.model_sample_library_book`. (`model_id:id` is also used; in the same addon the module prefix may be left out, as `uom` does.) |
| `group_id/id` | A `res.groups` external id (`base.group_user` internal users, `base.group_system` administrators). **Empty = applies to everyone** (a restriction). |
| `operation` | A non-empty subset of `crud` **in that order**: `c` create, `r` read, `u` update, `d` delete. `w` and out-of-order strings (`rc`) fail loudly. Examples in use: `r`, `ru`, `u`, `crud`. |
| `domain` | Optional record filter as a list of tuples, `[('field', 'op', value)]`; empty = all records. |

How rows combine:
- A row **with a group** is a *permission*: members may do the listed operations on the records its domain matches. Permissions of all the user's groups are OR-ed.
- A row **without a group** is a *restriction*: it narrows everyone's access and restrictions are AND-ed. A restriction never grants anything alone.
- Access domain = `OR(permissions) AND AND(restrictions)`.

## What a `domain` may contain

Compiled once and bound per statement, so only these forms work: literals; `user.id`; `user.partner_id.id` (paths of stored many2one fields ending in `id` or `ids`); `company_ids`, `company_id`; `company_ids + [False]`; today/now (`context_today()`, `datetime.datetime.now()`); sub-queries `('f', 'in', user.env['m'].search([...]).ids)` with a literal domain; `('f', 'access', 'read')`. Prefix operators `'&'`, `'|'`, `'!'` and dotted paths work. Anything else is refused with a message saying what to write instead.

A search by a user also applies the rules of the related models it goes through (`any` conditions, dotted paths, x2many conditions), and a related model's rule may use `child_of` / `parent_of`.

## Company restriction: `company_access`

A company-scoped model declares once how the user's active companies restrict its records, and the restriction row is generated from it; the registry refuses a concrete company-scoped model without a declaration. Native, on the model:

```rust
#[model(name = "acceptance_notes.note", description = "Note",
        company_access = direct(field = "company_id", branch = "exact", empty = "deny"))]
```

`branch` (`"exact"` or `"ancestor"`) and `empty` (`"deny"` or `"allow"`) have no default. Other forms: `parent(edge = "order_id")` for lines that take their owner's company, `unrestricted(reason = "...")`. In a model file the table is `[model.company_access]` with `direct = { field = "company_id", branch = "exact", empty = "deny" }`, `parent = "..."` or `unrestricted = "..."`. Details and the `escape` modifier: `company-consistency.md`, section 7.

## Groups

Define a group as a record (data file, usually `<erp noupdate="1">`):

```xml
<erp noupdate="1">
  <record id="group_product_manager" model="res.groups">
    <field name="name">Product Administrator</field>
    <field name="implied_ids" eval="[Command.link(ref('base.group_user'))]"/>
    <field name="implied_by_ids" eval="[Command.link(ref('base.group_system'))]"/>
  </record>
</erp>
```

`implied_ids`: membership implies those groups. Reference it from CSV as `<your_addon>.group_product_manager`. List the groups file in `data` before the CSV that uses it (as `uom` and `product` do).

## Field-level access

- Native: `#[field(text, groups = "base.group_system")]`.
- Data-only: `groups = "base.group_system"` in a `[[model.field]]`.
- In a view, `groups="base.group_system"` on a `page` or field hides it for others; it is presentation, not authorization.

## Rules

- Group ids you do not define must come from an addon in `depends`.
- A native model can change its predicate in code with an `#[access_domain]` function (`fn(ctx: &AccessCtx, op: Operation, sup: AccessSuper) -> Result<Domain>`, synchronous, no I/O, no user values: use `PrincipalParam`s such as `PrincipalParam::Uid`). Read `access.md` first.
- Check access from code with `check_access`, `has_access`, `filtered_access`. Keep business authorization in methods, not in view attributes.
- **No scoped elevation in an addon.** `Transaction::elevated(env, reason, scope, body)` opens the framework's scoped, audited elevation block, but `erp_sdk` does not export the `ElevationScope`, `ScopeItem` and `OperationSet` types it takes (only `audit::ElevationReason` and `access::ElevationKind`), and an addon crate may depend on `erp-sdk`, on `erp-testkit` as a dev-dependency and on other addon crates, and on no other `erp-*` crate (`scripts/check-layers.py`, rule 1). Inside such a block, `sudo(true)` returns an environment that refuses every use: `an environment of elevation block <tx>#<n> (reason '<reason>') cannot be widened to superuser mode`.
- **A narrow `sudo(true)`** is the addon tool for a step the caller may not do, such as writing rows that users may at most read (crm's stage history, `ir.cron` triggers). Check the caller's right first, with the caller's environment (`check_access` passes in superuser mode), elevate only that step, and keep the caller's environment for the rest. The `ir.cron` button of `base` checks write access on the scheduled action, then runs `trigger` as superuser so that a user without access to `ir.cron.trigger` can press it:
  ```rust
  this.as_records().check_access(tx, Operation::Write).await?;
  let sudo = this.as_records().sudo(true);
  let created: i64 = sudo
      .call::<(Option<Vec<i64>>, i64), i64>(tx, "trigger", (None, 0))
      .await?;
  ```
  Superuser mode skips model rights, every record rule (the generated company restriction too) and field groups, and drops the context's `default_*` keys. It still refuses companies that are not the user's (`One of the selected companies does not exist or is not one of yours.`) and still runs the company check of company-scoped relations on create and write. `sudo(true)` writes nothing to the audit trail; `tx.audited_unscoped_sudo(&env, "my_addon")?` returns the same superuser environment after recording the elevation (reason `core.sudo.unscoped`), but no shipped addon calls it. In the framework repository, the test `sudo_sites_are_listed` (`crates/erp-test-models/tests/access_entry_points.rs`) scans the module trees of every crate and addon (`src/lib.rs`, `src/main.rs`, `src/bin` and `build.rs`) outside `#[cfg(test)]` code. Each `sudo(true)` call site, counted per function, needs a row in `SUDO_SITES` with its count and a reason. The test fails with `sudo(true) call sites differ from SUDO_SITES (add or update the row with its reason)`.
- `with_user(other)` is admitted only for the `System` principal, for your own user, or with the capability `principal.impersonate`; to ask whether a user is in a group use `tx.user_has_group(&env, user, "module.group")`.

## Read as the caller, not around the rules

`records.check_access(tx, Operation::Read)` on an empty recordset (`env.records("sale.order")?`) checks only the model-level right. Raw SQL after it (`tx.query("SELECT ... FROM sale_order ...")`) then reads every row: record rules (a salesperson limited to their own orders) and field groups (a margin field restricted to a group) do not apply. The Sales, Purchase and aged reports were rewritten for this reason. Read through the ORM as the caller instead, with `search`, `search_count`, `read_rows` and `_read_group`:

```rust
let groups = env.records("sale.order")?
    ._read_group(cx.tx(), ReadGroup::new(domain)
        .groupby(["partner_id"])
        .aggregates(["amount_untaxed:sum", "amount_total:sum"]))
    .await?;
```

When raw SQL is unavoidable (a migration, a framework table), it runs without the caller's rules; say so at the call site. The same rule applies to report providers (skill `erpforall-dynamic-reports`).

## A preference on My Preferences

A field you add to `res.users` is administrator-only unless marked `user_writeable`. To let users set their own value, add the field with `user_writeable` and inherit the dialog `base.users_preferences_form`, placing the field in its named group `other_preferences` (or `calendar_preferences`), as `mail` does for the notification choice:

```xml
<record id="users_preferences_form_inherit_mail" model="ir.ui.view">
    <field name="name">res.users.preferences.form.inherit.mail</field>
    <field name="model">res.users</field>
    <field name="inherit_id" ref="base.users_preferences_form"/>
    <field name="arch" type="xml">
        <xpath expr="//group[@name='other_preferences']" position="inside">
            <field name="notification_type" widget="radio" string="Notifications" options="{'horizontal': True}"/>
        </xpath>
    </field>
</record>
```

Mark only what is the user's own business. Do not make such a field `required` at the column unless every writer sets it (`mail` uses a default plus a `#[constrains]` check).

## Device API keys and session token fields

- Native or non-browser clients exchange a password for an `rpc`-scoped user API key by posting `{ "db", "login", "password", "device_name" }` (`device_name` non-empty trimmed, <= 128 bytes) to `POST /erp/session/api-key` (`auth.md`, `crates/erp-server/src/web/session_api_key.rs`). Accounts requiring MFA or pending a second factor are refused (`403`); the temporary browser session used during issuance is ended before responding with `{ "api_key", "expires_at", "uid" }`, `Cache-Control: no-store`, and no `Set-Cookie`. Cross-origin requests are refused (`403`). Clients revoke their key via `res.users.apikeys/revoke`.
- An addon adding a stored credential factor field on `res.users` (such as a TOTP secret) overrides `res.users._get_session_token_fields`, calls `super`, and appends its field name with `fields.with_field("...")` so changing that field invalidates existing sessions across nodes (`auth.md`, "Adding fields to the session token").

## Not covered here

Capabilities, full authentication and cooldown internals, the `erp access` report command, multi-company link checks beyond the superuser note above (`check_company`, `company_match`), approval policies (`ir.approval.policy`) and multi-user acceptance testing: see `capabilities.md`, `auth.md`, `company-consistency.md`, `field-access.md`, `security.md`, `access-rules.md`.

## Sources

- docs/addon-guide/security.md
- docs/addon-guide/access.md
- docs/addon-guide/access-rules.md
- docs/addon-guide/auth.md
- docs/addon-guide/field-access.md
- docs/addon-guide/odoo-compatibility.md
- docs/addon-guide/company-consistency.md
- addons/acceptance_notes/security/ir.access.csv
- addons/acceptance_notes/src/models.rs
- addons/mail/views/res_users_views.xml
- addons/mail/src/res_users.rs
- crates/erp-modules/src/model_files.rs
- crates/erp-server/src/web/session_api_key.rs
- addons/sample_library/security/ir.access.csv
- addons/uom/security/ir.access.csv
- addons/product/security/product_security.xml
- addons/base/data/bootstrap_groups.xml
- addons/sale/src/report.rs
- addons/account_reporting/src/aged_partner.rs
- crates/erp-sdk/src/native.rs
- scripts/check-layers.py
- crates/erp-orm/src/principal/block.rs
- crates/erp-orm/src/env.rs
- crates/erp-orm/src/access/engine.rs
- crates/erp-orm/src/access/records.rs
- crates/erp-orm/src/field_check.rs
- crates/erp-orm/src/company/context.rs
- crates/erp-orm/src/company/mod.rs
- crates/erp-orm/src/audit/persist.rs
- crates/erp-test-models/tests/access_entry_points.rs
- addons/base/src/ir_cron/mod.rs
- addons/crm/src/history.rs
- addons/crm/security/ir.access.csv
- crates/erp-test-models/tests/entry_points/scan.rs
