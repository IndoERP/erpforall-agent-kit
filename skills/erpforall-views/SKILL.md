---
name: erpforall-views
description: Write ERPForAll views - list, form and search XML in ir.ui.view records under the <erp> root, header buttons, groups and notebooks, field widgets, one2many line views, list dashboards and column widths, kanban, pivot, graph and calendar views, dashboard cards, and extending another addon's view with xpath/position inheritance. Use when adding or changing a screen, a column, a filter, a form layout or a board.
---

# Views

Before proposing a new surface or addon, use `erpforall-development-patterns` to check whether the existing workflow can be reused or extended.

Views are `<record model="ir.ui.view">` entries in a data file (listed in the manifest `data`). The file root is **`<erp>`** (legacy `<odoo>`, `<openerp>`, `<data>` are still read; write `<erp>`).

## List, form, search

```xml
<?xml version="1.0" encoding="utf-8"?>
<erp>
    <record id="book_list" model="ir.ui.view">
        <field name="name">sample_library.book.list</field>
        <field name="model">sample_library.book</field>
        <field name="arch" type="xml">
            <list string="Books">
                <field name="title"/>
                <field name="author_id"/>
                <field name="rating" widget="priority"/>
            </list>
        </field>
    </record>
    <record id="book_form" model="ir.ui.view">
        <field name="name">sample_library.book.form</field>
        <field name="model">sample_library.book</field>
        <field name="arch" type="xml">
            <form string="Book">
                <sheet>
                    <div class="oe_title"><h1><field name="title"/></h1></div>
                    <group>
                        <group string="Book"><field name="author_id"/><field name="isbn"/></group>
                        <group string="Catalogue"><field name="genre_ids" widget="many2many_tags"/></group>
                    </group>
                    <notebook>
                        <page name="summary" string="Summary"><field name="summary"/></page>
                        <page name="loans" string="Loans" groups="base.group_user"><field name="loan_ids"/></page>
                    </notebook>
                </sheet>
                <aside>
                    <group string="Record information">
                        <field name="create_uid" readonly="1"/><field name="create_date" readonly="1"/>
                        <field name="write_uid" readonly="1"/><field name="write_date" readonly="1"/>
                    </group>
                </aside>
            </form>
        </field>
    </record>
    <record id="book_search" model="ir.ui.view">
        <field name="name">sample_library.book.search</field>
        <field name="model">sample_library.book</field>
        <field name="arch" type="xml">
            <search>
                <field name="title"/>
                <filter name="available" string="Available" domain="[('available', '=', True)]"/>
                <separator/>
                <filter name="excellent" string="Excellent" domain="[('rating', '=', '3')]"/>
            </search>
        </field>
    </record>
</erp>
```

- A form header with a status bar, as in the loan form of `sample_library`: `<header><field name="state" widget="statusbar"/></header>` before `<sheet>`.
- Use `<list>` (the guide's addons do not use `<tree>`). Every `<field name>` must be a field of the view's model; a view that names a missing field fails the install.
- Form layout: `sheet` directly under `form`; `group` takes optional `name`/`string`; a `notebook` holds only `page` elements (a page needs `name` or `string`); at most one `aside` and one `<chatter/>`, directly in the form (see `erpforall-chatter`). Odd track counts, arbitrary HTML and dynamic layout modifiers are refused.
- Modifier attributes seen in the guide: `invisible`, `readonly`, `required` (expressions such as `phase != 'draft'`), and `groups` on pages and fields.
- Widgets used by the real addons (all via `widget="..."`): `email`, `phone`, `url`, `binary`, `image`, `many2many_tags`, `priority`, `badge`, `percentage`, `color`, `color_picker`, `radio`, `statusbar`, `boolean_toggle`, `boolean_favorite`, `CopyClipboardChar`, `CopyClipboardURL`, `CopyClipboardText`, `statinfo`. An unknown widget or an incompatible field kind fails explicitly.
- **Binary fields (`widget="binary"`):** A `binary` field defaults to `widget="binary"` in a form or list (showing the file name, size and Download, plus Upload/Replace and Clear when editable). `filename="document_name"` (or `options="{'filename': 'document_name'}"`, not both) names a `char` field on the same model holding the file's name so Upload updates both; `options="{'accepted_file_extensions': '.pdf,image/*'}"` hints the file chooser (the server stays the authority). Use `widget="image"` for pictures.
- **Read-first forms:** `<form edit_mode="read">` opens a saved record read-first with an Edit button (or the `E` key outside a field); a successful Save or a Discard returns to read mode, a failed save stays editable with its errors, and a new record opens editable. It cannot be combined with `edit="0"` or `record_mode="service"`.
- Header buttons: `<button name="submit" type="object" string="Submit" class="btn-primary" confirm="Submit this record?" invisible="phase != 'draft'"/>`. `name` must be an exposed model method; `invisible`/`groups` only hide the button and do **not** authorize the call, so keep the check in the method.
- **Object button prompts:** Instead of a one-field wizard, an `object` button can ask for one short answer before calling the method:
  ```xml
  <button name="action_refuse" type="object" string="Refuse"
          prompt="text" prompt-label="Reason" prompt-required="1" prompt-max="500"/>
  <button name="action_run" type="object" string="Run" prompt="date" prompt-label="Run for date"/>
  <button name="action_close" type="object" string="Close"
          prompt="selection" prompt-label="Outcome" prompt-options="won:Won,lost:Lost"/>
  ```
  `prompt-label` is required; `prompt-max` (1 to 4096) applies to `text`; `prompt-options` (`value:Label` entries) is required for `selection`; `prompt-required="1"` makes the answer required. A prompt cannot combine with `confirm`. The answer reaches the method as the keyword argument `prompt_value` (`String` when required, `Option<String>` when optional); validate it on the server too.
- Stat buttons live in `<div name="button_box" class="oe_button_box">` as `type="object"` buttons with a `<field widget="statinfo">`.
- `create="0"`, `edit="0"`, `delete="0"` on a `<list>` or `<form>` root hide New, make the form read-only, or remove Delete.
- `options="{'enable_formatting': False}"` on an integer or float field (a year, a sequence number) drops the thousands separator. An `html` field uses `widget="html"` (or no widget).
- **A one2many's lines.** A one2many shows its lines with the comodel's default list (lowest `priority`) and edits a line in the comodel's default form; an inline `<list>` or `<form>` inside the `<field>` is refused ("Field nodes cannot contain children."). When two fields of one form need different line views, name them in a constant `context` with qualified view ids of the comodel (from `account`'s invoice form):
  ```xml
  <field name="invoice_line_ids"
         context="{'list_view_ref': 'account.view_invoice_line_list', 'form_view_ref': 'account.view_invoice_line_form'}"/>
  ```
  A name that does not resolve is refused by the server.
- **Search views (`<search>`), filters and `search_default_*`:**
  - Consecutive `<filter name="..." string="..." domain="[...]"/>` nodes share an OR group; `<separator/>`, `<field>`, or `<group>` starts the next group (groups are AND-ed).
  - `<filter name="..." string="..." context="{'group_by': 'field'}"/>` (boolean, char, integer, selection or many2one, stored and readable; temporal fields also support `field:month`, `day`, `week`, `quarter`, `year`) populates the Group By menu.
  - `<field name="..." filter_domain="[('name', 'ilike', self)]"/>` declares a quick-search field.
  - An action's `context` can preselect search items with `search_default_<name>` (`true`/`1` for a `<filter>` or `group_by` item; a string or integer for a search `<field>`).

## List extras

```xml
<list string="Books">
    <dashboard>
        <count name="available" string="Available books" filter="available" color="success"/>
        <count name="unavailable" string="Unavailable books" domain="[('available', '=', False)]"/>
        <kpi name="pages_added" string="Pages added" field="pages" aggregate="sum" date_field="create_date"/>
    </dashboard>
    <field name="title" width="[200px]"/>
    <field name="pages"/>
</list>
```

- `<dashboard>` (one, directly under the list root, addon depends on `web`): a `count` has exactly one `domain` or `filter` (a filter of the action's search view) and an optional `color` (`info`, `success`, `warning`, `danger`); a `kpi` names a stored integer or float `field`, an `aggregate` (`sum`, `avg`, `min`, `max`) and a stored date or datetime `date_field`. Item names are unique letters, digits and underscores. Unknown attributes are refused; reads use the caller's access rights.
- `width` on a list `<field>`: `"60px"` exact, `"[200px]"` at least, `"[100px,400px]"` between; 1 to 2000 px. Anything else, or `width` outside a list, refuses the view.

## Kanban, pivot, graph, calendar

Each is a view type owned by `web`: the addon's manifest lists `web` in `depends`, and the action lists the type in `view_mode` (`sample_library`'s books use `list,kanban,form,pivot,graph`). No code is needed.

```xml
<kanban string="Books">
    <progressbar field="book_format" colors='{"hardcover": "success", "paperback": "info", "ebook": "warning"}'/>
    <templates>
        <t t-name="card">
            <main><field name="title"/><field name="author_id"/></main>
            <aside><field name="title"/></aside>
            <footer><field name="genre_ids" widget="many2many_tags"/><field name="rating" widget="priority"/></footer>
        </t>
    </templates>
</kanban>
<pivot string="Books" display_quantity="1" default_order="pages desc">
    <field name="author_id" type="row"/>
    <field name="published_on" type="row" interval="year"/>
    <field name="book_format" type="col"/>
    <field name="pages" type="measure"/>
</pivot>
```

- **Kanban:** one card template `<t t-name="card">` inside `<templates>`, holding only `<field>` nodes and at most one each of `<main>` (first field is the title), `<aside>` and `<footer>`. Markup (`<div>`, `<span>`, `<img>`), `t-if`, `t-esc`, `class`, dynamic `invisible` and one2many fields on that card are refused. Root attributes: `string`, `limit` (cards per page, and per load in a column; default 40), `default_group_by`, `group_scope`, `quick_create`, `records_draggable`, `groups_draggable`, `archivable`, `can_open`, `create`, `edit`, `delete`; any other is refused. Grouped columns, drag and drop, quick creation and the progress bar: see "Kanban boards" below.
- **Pivot:** `type="row"` / `type="col"` groupings (up to six per axis; boolean, char, integer, selection, many2one, date or datetime; `interval` `day`, `week`, `month`, `quarter` or `year` on dates) and `type="measure"` (integer, float or monetary). `widget`, `invisible` and `options` on a pivot field are refused. Every pivot gets a Download (xlsx) button.
- **Graph:** `<graph string="Books" type="bar">` (bar, line or pie) with one or two grouping fields and `type="measure"` fields; see `graph-view.md`.
- **Calendar:** `<calendar date_start="loan_date" date_stop="due_date" color="borrower_id" mode="month">` with the fields to show; `date_start` is required; see `calendar-view.md`.

## Kanban boards

With `default_group_by`, a kanban opens as a board: one column per value of that field. A Group By chosen in the search regroups it; with neither, the kanban is a card grid with a pager. A minimal board is `sample_library`'s loans (`<kanban string="Loans" default_group_by="state">` and an ordinary card). The CRM pipeline (`addons/crm/views/leads.xml`) shows the stages of one pipeline at a time:

```xml
<kanban string="Pipeline" default_group_by="stage_id" group_scope="pipeline_id" records_draggable="1" quick_create="0">
    <templates><t t-name="card">
        <main><field name="name"/><field name="partner_id"/><field name="expected_revenue"/><field name="currency_id" invisible="1"/></main>
        <aside><field name="user_id" widget="many2one_avatar"/></aside>
        <footer><field name="next_activity_date"/><field name="date_deadline"/><field name="forecast_category" widget="badge"/></footer>
    </t></templates>
</kanban>
```

- **Columns:** `default_group_by` names one stored boolean, char, integer, selection, many2one, date or datetime field (a date or datetime opens grouped by month). Only values that have records under the current search get a column; only a scoped board, while grouped by `default_group_by`, also shows empty columns. The server opens the first ten columns with their cards; later columns, and the column of records whose many2one is empty, start folded. Folding and opening a column is kept in the page address. Two global settings bound every board: `web.kanban_max_columns` (default 100; a grouping with more columns is refused, not drawn in part) and `web.kanban_max_column_cards` (default 400, the most cards a column shows).
- **Scoped board (`group_scope`):** `group_scope` and `default_group_by` must be two different stored many2one fields, and the column model (the comodel of `default_group_by`) must have a stored many2one of the same name to the same model; in crm, `crm.lead` and `crm.stage` both have `pipeline_id` to `crm.pipeline`. The board opens on the scope field's default for a new record; with no default, on the first scope record the user can read. If the default record is not readable, the board asks for a choice instead. A picker changes the scope. While grouped by `default_group_by` it shows every stage of the chosen scope in the stage model's order, empty stages included, and new records get the scope as their default. The board reads only records of the chosen scope and, while grouped by `default_group_by`, only those whose grouped field is one of its columns: a record with that field empty is on no column, and no attribute adds an "Unassigned" column. Keep the field set to a column of the record's scope, as crm does: `stage_id` is required, a lead created without a stage or moved to another pipeline without one gets that pipeline's first stage, and a stage of another pipeline is refused (`The stage belongs to a different pipeline.`).
- **Drag and drop** (on unless `records_draggable="0"`): dropping a card on another column, or choosing the column in the card's move selector, writes that column's value into the grouped field with an ordinary `write`; a refused write leaves the card where it was. It is offered only with the write right, without `edit="0"`, on two or more columns, and when the grouped field is neither read-only nor a date or datetime. Set `records_draggable="0"` when that field must change only through a method.
- **Quick creation** (on unless `quick_create="0"` or `create="0"`; it needs the create right and a grouped field that is neither read-only nor a date or datetime): "Add card" in a column header asks for a name and calls `name_create` with the column value as the `default_<field>` context key. The base `name_create` writes the name into the model's `rec_name` field (its `name` field unless the model sets `rec_name`) and leaves every other field to its default, so turn quick creation off when a name alone does not make a valid record; a model without a `rec_name` refuses it (`Cannot name_create on <model>`).
- **Progress bar:** at most one `<progressbar>`, directly under `<kanban>`, as in the books kanban above. `field` is a selection or char field; `colors` (required) is a literal dictionary that maps up to 64 values (for a selection, values of that field) to `success`, `warning`, `danger`, `info` or `muted`; `sum_field` (integer, float or monetary) and `help` are optional. On a grouped board each column header shows a count for each listed value, plus "Other" when some records have another value; nothing is drawn without grouping; clicking a count filters the column, `sum_field` adds the column total and `help` is the tooltip.
- **Other flags:** `archivable` (on by default, needs the write right and no `edit="0"`) adds "Archive column records" to each column when the model has a writable boolean `active` field, and asks before archiving. `can_open="0"` keeps cards from opening their record; cards open only when the action also lists a form view. `create="0"` also hides New. `groups_draggable` is accepted; what it changes is not covered here.
- These rules are checked when the view is requested (`get_views`), not when the data file loads. Refusals include `Kanban default_group_by 'model.field' must be a stored boolean, char, integer, selection, many2one, date or datetime field.`, `Kanban group_scope and default_group_by must name distinct stored many2one fields.`, `Kanban group_scope must reference the same relation on records and columns.` and `Kanban limit "0" must be a positive whole number.` A user who may not read the `default_group_by` field gets the kanban ungrouped; a scoped board is refused instead (`The builtin view root references a field the caller cannot read.`).

## Dashboard cards (application overview boards)

A kanban card can be one computed `text` field drawn with `widget="dashboard_card"`: the model computes (not stored) a JSON text with buttons that open window actions by external id, figures with a count, an optional amount and a domain, and a small bar or line chart. The JSON contract (`"v": 1`, every key required, amounts as decimal text) is in `dashboard-cards.md`; a value that departs from it is named on the card instead of drawn. The widget is refused on any other field type and draws only on kanban cards.


## Extend another addon's view (never edit it)

```xml
<record id="partner_form_extra" model="ir.ui.view">
    <field name="name">res.partner.form.extra</field>
    <field name="model">res.partner</field>
    <field name="inherit_id" ref="base.partner_form"/>
    <field name="arch" type="xml">
        <xpath expr="//field[@name='phone']" position="after">
            <field name="nickname"/>  <!-- a field your addon added with extend = "res.partner" -->
        </xpath>
    </field>
</record>
```

- Positions: `inside` (default), `after`, `before`, `replace` (empty body removes the node; `mode="inner"` keeps the tag), `attributes`, `move`.
- Shorthand locator: `<field name="phone" position="after">...</field>`.
- Change attributes: `<field name="name" position="attributes"><attribute name="required">1</attribute></field>`; list attributes take `add=`/`remove=`/`separator=`; expression attributes combine with `separator="or"` or `"and"`.
- xpath subset: `//field[@name='x']`, `/form/sheet`, `[n]`, `[text() = '..']`, `hasclass('c')`, `not(...)`, `and`/`or`. Prefer short anchored expressions.
- **Never select on translated attributes** (`string`, `help`, `placeholder`, `confirm`, `title`): rejected. Select by `@name`.
- Moving the root, or moving a node into itself, is refused. Extensions apply in `(priority, id)` order.
- Reference another addon's view by external id: `ref="base.partner_form"`; that addon must be in `depends`.

- The list root admits only `string`, `limit`, `create`, `edit` and `delete`. A list `<field>` has no `optional`, `decoration-*`, `sum` or `column_invisible`: such attributes refuse the view ("unsupported by the current human UI contract").

## More field and form options

- Badge colour per value: on `widget="badge"` or `label_selection` (selection fields only), `options="{'tone_success': ['paid', 'reconciled'], 'tone_warning': ['draft'], 'tone_danger': ['canceled', 'rejected']}"`; also `tone_info` and `tone_muted`. Every value listed must be one of the field's choices.
- `invisible="..."` works on a `<page>` and on the ribbon: `<widget name="web_ribbon" title="Paid" bg_color="bg-success" invisible="state != 'posted' or payment_state != 'paid'"/>`. Every name in the expression must be a field shown by the view.
- More widgets: `progressbar` (integer or float, 0 to 100) and `many2one_avatar` (many2one with an initials chip), as in `addons/hr/views/hr_config_views.xml`.
- New, Edit and Delete also follow the caller's model rights: the view's `create`/`edit`/`delete` are narrowed to them (`addons/web/src/view_rights.rs`). Record rules are still checked when the command runs.
- A stat button whose method opens one record returns `res_id` with one form view; one that opens a list returns `target` `"current"` with list and form views and a domain (shapes: skill `erpforall-wizards-actions`).

## Search panel

A `<searchpanel>` inside `<search>` adds a sidebar of filter sections to the list, kanban, pivot, graph, hierarchy and activity views it names:

```xml
<searchpanel view_types="kanban,list,hierarchy,activity,graph,pivot">
    <field name="company_id" icon="building" enable_counters="1" expand="1"/>
    <field name="department_id" icon="users" enable_counters="1" hierarchize="1" expand="1"/>
</searchpanel>
```

`<searchpanel>` takes `view_types` (default `list,kanban`) and `invisible`; each `<field>` takes `name`, `string`, `select` (`one` or `multi`), `icon`, `enable_counters`, `expand`, `limit`, `invisible`, `hierarchize`, `domain`, `groupby`. The field must be stored and a many2one, many2many or static selection; `domain` and `groupby` only on relational fields; at most 64 sections.

## Hierarchy and activity views

```xml
<hierarchy parent_field="parent_id" child_field="child_ids" color_field="color" count_field="total_employee" draggable="1" label="sub-departments">
    <field name="name"/>
    <field name="manager_id"/>
</hierarchy>
```

- `<hierarchy>`: `parent_field` (required, a stored many2one to the same model), `child_field` (a one2many to the same model), `avatar_field` (binary), `color_field` and `count_field` (integer), `draggable` (dragging a card changes its parent; default off), `label` (1 to 64 bytes). Only `<field>` children.
- `<activity avatar_field="image_128">` with `<field>` children: one row per record, one column per activity type; takes only `string` and `avatar_field`. The model must carry activities (skill `erpforall-chatter`).
- List the type in the action: `<field name="view_mode">kanban,list,hierarchy,activity,graph,pivot,form</field>`.

## Map view (`web_map`)

The `map` view type belongs to the optional addon `web_map`: it marks records at a stored latitude and longitude on a world map drawn locally in the browser. List `web_map` in `depends`; otherwise a view or action of your addon that uses `map` is refused at install (`View-type key "map" belongs to addon "web_map", which is not in the installed dependency closure of addon "..."`; a view whose arch root is `<map>` gets `Invalid view type: 'map'` instead when `web_map` is not installed). `web_map` itself adds `map_located`, `map_latitude` and `map_longitude` to `res.partner` and ships this view and action:

```xml
<record id="partner_map" model="ir.ui.view">
    <field name="name">res.partner.map</field>
    <field name="model">res.partner</field>
    <field name="arch" type="xml"><map latitude="map_latitude" longitude="map_longitude"/></field>
</record>
<record id="contact_map_action" model="ir.actions.act_window">
    <field name="name">Contact Map</field>
    <field name="res_model">res.partner</field>
    <field name="view_mode">map,form</field>
    <field name="domain">[('map_located', '=', True)]</field>
</record>
```

- `<map>` takes `latitude` and `longitude`, two different stored `float` fields of the view's model, and optionally `string`; no other attribute and no children. These rules are checked when the view is requested (`get_views`), not when the data file loads: `Map requires 'latitude'.`, `Map latitude 'x' must be a stored float field.`, `Latitude and longitude must use distinct fields.`, `Unsupported map attribute 'x'.`, `A map needs one <map> root with no children.`
- Put `map` first in `view_mode` to open the action on the map. With a form view in the action, clicking a marker or a name opens the record.
- The map reads at most 80 records (the action's domain, the search and record rules apply) and says when more match. A marker is drawn only for a latitude between -90 and 90 and a longitude between -180 and 180. Zero is a valid coordinate: `web_map` keeps contacts without coordinates off its map with the `map_located` boolean in the action's `domain`.

## Not covered here

The full attribute and refusal tables of kanban, pivot, graph and calendar views (`kanban-view.md`, `pivot-view.md`, `graph-view.md`, `calendar-view.md`); gantt and other view types; the form's visual layout rules (`views.md`, "Form header band and field presentation"); `get_views` wire format; custom view types; custom kanban card markup through `<restricted_templates>`, which needs a server started with a card compiler; what `groups_draggable` changes on a board.

## Sources

- docs/addon-guide/views.md
- docs/addon-guide/human-form-layout.md
- docs/addon-guide/data-files.md
- docs/addon-guide/two-addon-tutorial.md
- docs/addon-guide/kanban-view.md
- docs/addon-guide/pivot-view.md
- docs/addon-guide/graph-view.md
- docs/addon-guide/calendar-view.md
- docs/addon-guide/dashboard-headers.md
- docs/addon-guide/dashboard-cards.md
- addons/sample_library/manifest.toml
- addons/sample_library/views/sample_library_views.xml
- addons/account/views/account_invoice_views.xml
- addons/acceptance_notes/views/acceptance_notes_views.xml
- addons/contacts/views/contacts_views.xml
- addons/base/data/partner_views.xml
- addons/web/src/h18_lower.rs
- addons/web/static/src/client/binary-field.ts
- addons/web/static/src/client/button-prompt.ts
- addons/web/static/src/client/record-form.ts
- addons/web/static/src/client/search/search-arch.ts
- addons/web/src/h18_hierarchy.rs
- addons/web/src/h18_activity.rs
- addons/web/src/h18_panel.rs
- addons/web/src/view_rights.rs
- addons/web/src/lib.rs
- addons/web/static/src/client/search-panel.ts
- crates/erp-views/src/wire.rs
- addons/hr/views/hr_department_views.xml
- addons/hr/views/hr_employee_views.xml
- addons/hr/views/hr_config_views.xml
- addons/account/views/account_batch_payment_views.xml
- addons/account/views/account_journal_views.xml
- addons/web_map/manifest.toml
- addons/web_map/src/lib.rs
- addons/web_map/views/map.xml
- addons/web/src/metadata.rs
- addons/web/static/src/client/map-view.ts
- addons/web/static/src/client/app.ts
- addons/web/static/src/client/metadata.ts
- crates/erp-views/src/registry.rs
- crates/erp-views/src/view_type_publication.rs
- crates/erp-views/src/record.rs
- addons/base/src/ir_ui_view/type_admission.rs
- addons/base/src/ir_ui_view/mod.rs
- addons/base/src/ir_actions/window.rs
- docs/development.md
- addons/web/src/h18_kanban.rs
- addons/web/src/h18_authorize.rs
- addons/web/src/kanban_settings.rs
- addons/web/src/restricted_card.rs
- addons/web/static/src/client/kanban.ts
- addons/web/static/src/client/kanban-columns.ts
- addons/web/static/src/client/kanban-fold.ts
- addons/web/static/src/client/kanban-scope.ts
- addons/crm/views/leads.xml
- addons/crm/src/lead.rs
- addons/crm/src/pipeline.rs
- crates/erp-orm/src/web/groups.rs
- crates/erp-orm/src/name_create.rs
- crates/erp-registry/src/compose.rs
- crates/erp-cli/src/human.rs
- addons/crm/src/lifecycle.rs
- addons/web/static/src/client/search/search-model.ts
