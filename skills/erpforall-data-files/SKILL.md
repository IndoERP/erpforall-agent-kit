---
name: erpforall-data-files
description: Write ERPForAll data files - XML records, external ids, ref/eval/search values, noupdate, CSV files, default data every model must ship, and demo data. Use when adding seed or default records, demo records, or when a data file fails to load.
---

# Data files, default data, demo data

Data files are `.xml` or `.csv`, listed in the manifest `data` (always loaded) or `demo` (only on a demo database; see "Demo data"). Every rule below is enforced when the file is read, before anything reaches the database, and errors name the file and line.

## XML

Root is `<erp>` (legacy `<odoo>`, `<openerp>`, `<data>` still read). Inside: `record`, `template`, `asset`, `menuitem`, `delete`, `function`. Containers nest and take `noupdate`, `auto_sequence`, `uid`, `context`.

```xml
<erp noupdate="1">
    <record id="tag_vip" model="res.partner.category">
        <field name="name">VIP</field>
        <field name="parent_id" ref="base.res_partner_category_0"/>
        <field name="color" type="int">3</field>
        <field name="category_id" eval="[(6, 0, [ref('tag_demo_customer')])]"/>
    </record>
</erp>
```

- A typo (`<feild>`, `modle=`) stops the file: only the documented elements and attributes are allowed. `<record>` takes `id`, `model`, `forcecreate`, `protect` (below), `uid`, `context`.
- One value source per field: `ref="x"`, `eval="..."`, `search="[domain]"` (with `model=` / `use=`), or text with an optional `type` (`int`, `float`, `xml`, `html`, `list`, `tuple`, `bytes` with `file=`, `file`). Put view architectures in `type="xml"` and HTML in `type="html"`; markup in an untyped field is refused.
- External ids: `name` or `module.name`, at most one dot. `ref="x"` must already be defined (an earlier record or file, or a dependency's id); an unresolved ref fails the load.
- Booleans (`noupdate`, `active` on menus): `1/0`, `true/false`, `yes/no`, `on/off`; anything else fails. On `<template>`/`<asset>`, `active` must be exactly `True` or `False`.
- One2many children: `<field name="line_ids"><record ...>` creates the parent first, then each child with the inverse set.
- Comments inside plain text values, DOCTYPE and custom entities are refused.
- `<function model="..." name="..."/>` calls a method; see `data-functions.md`.
- Forms the shipped demo data uses: `eval="[Command.set([ref('a'), ref('b')])]"` for a many2many; `ref()` inside a `search` domain (`search="[('product_tmpl_id', '=', ref('product.product_demo_rak'))]"`); and, to close a circular reference after both records exist, a write call with `<value>` arguments:

```xml
<function model="hr.department" name="write">
    <value eval="[ref('hr_demo_dept_management')]"/>
    <value eval="{'manager_id': ref('hr_demo_emp_nadia')}"/>
</function>
```
- `<menuitem>` and view records need the `ir.ui.menu` and `ir.ui.view` models of `base`: a module that does not depend on `base` fails loading with an error naming the missing model.

## noupdate and upgrades

Install writes every record. An upgrade leaves `noupdate` records alone (a record the user deleted is created again unless `forcecreate="0"`). At the end of an upgrade, records of the module whose external ids the data no longer names are deleted. Mark default data `<erp noupdate="1">` (or `# noupdate: 1` as the first CSV line) so tenants' edits survive upgrades.

## Protected records (`protect`)

`protect="1"` on a `<record>` keeps that record and its external id from being deleted or rebound while your addon is installed. `mail` protects the generic message subtypes every thread uses:

```xml
<erp noupdate="1">
    <record id="mt_comment" model="mail.message.subtype" protect="1">
        <field name="name">Messages</field>
        <field name="sequence" eval="0"/>
        <field name="track_recipients" eval="True"/>
    </record>
</erp>
```

- Deleting the record, or a record whose deletion would cascade to it, fails for every user, the superuser included: `An addon protects this record from deletion or external ID changes.` So does deleting its `ir_model_data` row or changing that row's `noupdate`. Edits to its fields are not blocked (`mail` keeps a `write` override for the subtype fields other apps rely on).
- The record needs an `id` your addon owns (`Addon 'x' can only change protection on external IDs it owns.`) and a regular model (not abstract or transient) stored in an ordinary, non-partitioned table (`Model 'x' does not support addon record protection.`). CSV rows cannot set it.
- An upgrade applies `protect` even inside a `noupdate` block, where the values stay as they are. `protect="0"` releases it; a record dropped from your data is released before the end-of-upgrade cleanup deletes it; uninstalling your addon releases its records. An uninstall that would delete a record another installed addon protects is refused.
- When `protect` replaces an `unlink` override that refused the delete, keep that check for databases that have not loaded the declaration yet, as `mail` does with `erp_sdk::load_state::protection_declarations_loaded(tx, "mail", "mail.message.subtype")` (`addons/mail/src/subtype.rs`).

## CSV

The file name gives the model (`ir.access.csv`, `res.partner-extra.csv` is `res.partner`). The first line holds field paths for `load()` (`id`, `name`, `group_id/id`, `model_id/id`). A different cell count per row, an empty/repeated header or an invalid id stops the file. On upgrade a file without an `id` column is skipped.

## Default data for every model

The framework's own base addons ship default records for every model they define (in `data/*.xml` or `*.csv`, `noupdate`), with an install test that checks they exist. Follow the same practice in your addon: default records in `data/`, marked `noupdate`, and a test that they exist after install.

## Demo data

- Declare `demo = ["demo/book_demo.xml"]` next to `data`; files load after all `data` files, in order, as if wrapped in `<erp noupdate="1">`.
- The demo choice belongs to the database: `erp db init` stores it (`--with-demo`; the default is `--without-demo`) as the `demo` flag of `base` in `ir_module_module`, and refuses to change it later. It can be switched on, never off: `erp module install --with-demo` on a database without demo data first loads the demo data of every installed addon (irreversible), and `--without-demo` on a demo database is refused (`demo data cannot be switched off`). Only `erp db init` and `erp module install` take these flags; `erp module upgrade` and `uninstall` refuse both (`only the install command takes a demo data choice`).
- A module gets demo data only when every module it depends on has it, so on a demo database an addon installed later loads its demo files with no flag. All demo files of one module load in one savepoint: a mistake in them (a bad `ref`, an unknown field) rolls back only the demo files, the module installs without demo data (and modules that depend on it get none), and the operation's `data_notices` get a `DemoFailed` notice that `erp module install` does not print; skill `erpforall-addon-tests`, section 2, shows how to catch it. An upgrade loads demo files only for a module that has demo data, so it does not retry failed ones.
- Invent the content: fictional names, `example.com` addresses, fictional phone numbers. Give every record an external id (`partner_demo_...`). A company partner is a root partner with `vat`; people are children via `parent_id`.

## Not covered here

`<delete>`, `<function>` and `#[data_callable]` details, translations in data files, `keys`/upsert, migrations (`migrations/` needs a native addon): see `data-functions.md`, `keys-upsert-versions.md`, `migrations.md`.

## Sources

- docs/addon-guide/data-files.md
- docs/addon-guide/demo-data.md
- docs/addon-guide/data-only-addon.md
- docs/addon-guide/cli.md
- addons/contacts/demo/contacts_demo.xml
- addons/sample_library/demo/sample_library_demo.xml
- addons/uom/data/uom_data.xml
- addons/hr/demo/hr_demo.xml
- addons/purchase/demo/purchase_demo.xml
- crates/erp-data/src/xml/convert.rs
- crates/erp-data/src/csv.rs
- crates/erp-data/src/load/record.rs
- crates/erp-data/src/load/batch.rs
- crates/erp-data/src/model_data.rs
- crates/erp-data/src/protection.rs
- crates/erp-data/src/load/process_end.rs
- crates/erp-data/src/load/purge.rs
- crates/erp-registry/src/spec.rs
- crates/erp-orm/src/dberror.rs
- crates/erp-modules/tests/data_protection_specs.rs
- crates/erp-sdk/src/native.rs
- addons/mail/data/mail_message_subtype_data.xml
- addons/mail/src/subtype.rs
- crates/erp-cli/src/args.rs
- crates/erp-cli/src/module.rs
- crates/erp-cli/src/live.rs
- crates/erp-cli/src/human.rs
- crates/erp-cli/tests/db_lifecycle.rs
- crates/erp-modules/src/system.rs
- crates/erp-modules/src/lifecycle.rs
- crates/erp-data/src/load/error.rs
- crates/erp-suite-hr/tests/hr_install.rs
