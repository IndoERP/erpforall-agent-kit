import contextlib
import io
import tempfile
import textwrap
import unittest
from pathlib import Path

from _load import load

new_addon = load("new-addon")
addon_lint = load("addon-lint")


def write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")
    return p


class LintCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        new_addon.scaffold(self.root, "shop", model="shop.item")
        self.addon = self.root / "shop"

    def tearDown(self):
        self._tmp.cleanup()

    def lint(self, **kw):
        return addon_lint.lint(self.addon, **kw)

    def messages(self, level=None, **kw):
        return [f.msg for f in self.lint(**kw) if level in (None, f.level)]

    def assertHas(self, needle, level="E", **kw):
        msgs = self.messages(level, **kw)
        self.assertTrue(any(needle in m for m in msgs), f"{needle!r} not in {msgs}")

    def depend_on(self, *mods):
        m = self.addon / "manifest.toml"
        deps = ", ".join(f'"{x}"' for x in ("base",) + mods)
        m.write_text(m.read_text().replace('depends = ["base"]', f"depends = [{deps}]"))

    def append_views(self, text):
        p = self.addon / "views/shop_views.xml"
        p.write_text(p.read_text().replace("</erp>", textwrap.dedent(text) + "</erp>"))


class ManifestTest(LintCase):
    def test_clean_scaffold(self):
        self.assertEqual(self.lint(), [])

    def test_listed_file_missing(self):
        (self.addon / "views/shop_views.xml").unlink()
        self.assertHas("does not exist")

    def test_file_present_but_not_listed(self):
        write(self.addon, "views/extra.xml", "<erp/>")
        self.assertHas("views/extra.xml is not listed")

    def test_unknown_key(self):
        m = self.addon / "manifest.toml"
        m.write_text(m.read_text() + 'colour = "red"\n')
        self.assertHas("unknown manifest key 'colour'")

    def test_extra_table_is_allowed(self):
        m = self.addon / "manifest.toml"
        m.write_text(m.read_text() + '[extra]\ncolour = "red"\n')
        self.assertEqual(self.messages(), [])

    def test_new_manifest_and_model_keys_accepted(self):
        m = self.addon / "manifest.toml"
        m.write_text(m.read_text() + 'icon = "lucide:shop"\n')
        write(self.addon, "models/10_item.toml", """
            [[model]]
            name = "shop.item"
            audit_reads = true
            transient = true
            transient_max_age_seconds = 3600
            transient_max_count = 100
            [[model.field]]
            name = "name"
            type = "char"
            collation = "C"
            [[model.field]]
            name = "external_seq"
            type = "bigint"
            """)
        self.assertEqual(self.lint(), [])

    def test_non_xml_data_file_and_duplicates(self):
        m = self.addon / "manifest.toml"
        write(self.addon, "data/x.sql", "select 1;")
        m.write_text(m.read_text().replace('data = [', 'data = [\n    "data/x.sql",\n    "security/ir.access.csv",'))
        self.assertHas("not .xml or .csv")
        self.assertHas("twice", level="W")

    def test_path_escape(self):
        m = self.addon / "manifest.toml"
        m.write_text(m.read_text().replace('data = [', 'data = [\n    "../outside.xml",'))
        self.assertHas("outside the addon")

    def test_missing_base_dependency_warns(self):
        m = self.addon / "manifest.toml"
        m.write_text(m.read_text().replace('depends = ["base"]', 'depends = []'))
        self.assertHas('does not list "base"', level="W")

    def test_broken_toml(self):
        (self.addon / "manifest.toml").write_text("name = ")
        self.assertHas("does not parse")

    def test_foreign_files_warn_for_data_only(self):
        write(self.addon, "static/app.js", "x")
        self.assertHas("static/", level="W")

    def test_all_framework_manifest_keys_accepted(self):
        m = self.addon / "manifest.toml"
        m.write_text('technical_name = "shop"\nwebsite = "https://example.org"\nsequence = 10\n'
                     'required_migrations = ["migrations/1.1/post-backfill.sql"]\n' + m.read_text()
                     + '[external_dependencies]\nbin = []\npython = []\n[wasm]\nsdk_version = "0.1"\n')
        self.assertEqual([x for x in self.messages() if "unknown manifest key" in x], [])

    def test_post_load_is_still_refused(self):
        m = self.addon / "manifest.toml"
        m.write_text('post_load = "x"\n' + m.read_text())
        self.assertHas("unknown manifest key 'post_load'")

    def test_unlisted_csv_without_id_column_is_a_warning(self):
        write(self.addon, "data/import_guide.csv", "field,example\nname,Harbor Paper Company\n")
        self.assertEqual(self.messages("E"), [])
        self.assertHas("data/import_guide.csv is not listed in manifest data, so it is never loaded", level="W")

    def test_unlisted_csv_with_id_column_is_an_error(self):
        write(self.addon, "data/shop.item.csv", "# noupdate: 1\nid,name\nitem_a,A\n")
        self.assertHas("data/shop.item.csv is not listed in manifest data (it would never load)")

    def test_unlisted_csv_named_after_a_model_is_an_error_without_id_column(self):
        # loaded on first install, skipped only on upgrade (crates/erp-data/src/csv.rs)
        write(self.addon, "data/res.partner.csv", "name,email\nA,a@example.org\n")
        self.assertHas("data/res.partner.csv is not listed in manifest data (it would never load)")
        write(self.root, "base/manifest.toml", 'name = "Base"\n')
        write(self.root, "base/models/10_p.toml", '[[model]]\nname = "partner"\n')
        write(self.addon, "data/partner.csv", "name\nA\n")
        self.assertHas("data/partner.csv is not listed in manifest data (it would never load)", addons_paths=[self.root])

    def test_csv_header_lacks_id(self):
        cases = {
            "\ufeffid,name\n": False,
            "\ufeff# noupdate: 1\n\n  \n\"id\",\"name\"\na,A\n": False,
            "\ufeff\n# directive\n\"field\",\"example\"\n": True,
            "# only a directive\n\n": False,
        }
        for i, (text, want) in enumerate(cases.items()):
            f = write(self.root, f"c{i}.csv", "")
            f.write_text(text, encoding="utf-8")
            self.assertEqual(addon_lint.csv_header_lacks_id(f), want, repr(text))

    def test_readme_follows_the_framework_allowlist(self):
        write(self.addon, "README.md", "# Shop\n")
        self.assertEqual(self.messages(), [])
        for rel in ("views/README.md", "readme.txt", "README.html"):
            write(self.addon, rel, "x")
        bad = sorted(f.path for f in self.lint() if f.msg == "file kind not allowed in a data-only addon")
        self.assertEqual(bad, ["shop/README.html", "shop/readme.txt", "shop/views/README.md"])

    def test_hooks_need_native_code(self):
        m = self.addon / "manifest.toml"
        m.write_text('post_init_hook = "setup"\n' + m.read_text())
        self.assertHas("manifest.toml declares post_init_hook: a hook needs native code", level="W")
        write(self.addon, "Cargo.toml", '[package]\nname = "erp-addon-shop"\n')
        self.assertFalse(any("hook" in x for x in self.messages()), self.messages())


class AccessTest(LintCase):
    def csv(self, text):
        write(self.addon, "security/ir.access.csv", text)

    def test_w_is_not_an_operation(self):
        self.csv("id,name,model_id/id,group_id/id,operation,domain\na,A,shop.model_shop_item,base.group_user,rw,\n")
        self.assertHas("'w' is not accepted")

    def test_operation_order(self):
        self.csv("id,name,model_id/id,group_id/id,operation,domain\na,A,shop.model_shop_item,base.group_user,rc,\n")
        self.assertHas("subset of 'crud'")

    def test_column_count(self):
        self.csv("id,name,model_id/id,group_id/id,operation,domain\na,A,shop.model_shop_item,base.group_user,r\n")
        self.assertHas("5 cells but the header has 6")

    def test_duplicate_id(self):
        row = "a,A,shop.model_shop_item,base.group_user,r,\n"
        self.csv("id,name,model_id/id,group_id/id,operation,domain\n" + row + row)
        self.assertHas("duplicate id")

    def test_model_not_defined_by_addon(self):
        self.csv("id,name,model_id/id,group_id/id,operation,domain\na,A,shop.model_shop_ghost,base.group_user,r,\n")
        self.assertHas("defines no model")

    def test_header_without_model_column(self):
        self.csv("id,name,group_id/id,operation,domain\na,A,base.group_user,r,\n")
        self.assertHas("lacks model_id/id")

    def test_noupdate_comment_line_and_colon_header_accepted(self):
        self.csv("# noupdate: 1\nid,name,model_id:id,group_id:id,operation,domain\na,A,shop.model_shop_item,base.group_user,ru,\n")
        self.assertEqual(self.messages(), [])


class XmlTest(LintCase):
    VIEWS = "views/shop_views.xml"

    def views(self, text):
        write(self.addon, self.VIEWS, text)

    def test_not_well_formed(self):
        self.views("<erp><record></erp>")
        self.assertHas("not well-formed")

    def test_root_element(self):
        self.views('<odoo><record id="a" model="ir.actions.act_window"><field name="res_model">shop.item</field></record></odoo>')
        self.assertHas("legacy alias", level="W")
        self.views("<foo/>")
        self.assertHas("use <erp>")

    def test_doctype_refused(self):
        self.views('<!DOCTYPE erp [<!ENTITY x "y">]><erp/>')
        self.assertHas("DOCTYPE")

    def test_typo_in_field_and_attribute(self):
        self.views('<erp><record id="a" modle="x" model="ir.ui.view"><feild name="n"/></record></erp>')
        self.assertHas("unknown attribute 'modle'")
        self.assertHas("only <field> is allowed")

    def test_unknown_top_level_element(self):
        self.views("<erp><rekord/></erp>")
        self.assertHas("unknown element <rekord>")

    def test_ref_used_before_defined(self):
        self.views("""
            <erp>
              <record id="inh" model="ir.ui.view">
                <field name="model">shop.item</field>
                <field name="inherit_id" ref="base_form"/>
                <field name="arch" type="xml"><xpath expr="//field[@name='name']" position="after"><field name="description"/></xpath></field>
              </record>
              <record id="base_form" model="ir.ui.view">
                <field name="model">shop.item</field>
                <field name="arch" type="xml"><form><field name="name"/></form></field>
              </record>
            </erp>""")
        self.assertHas("used before it is defined")

    def test_ref_never_defined(self):
        self.views("""
            <erp><record id="a" model="ir.ui.view">
              <field name="model">shop.item</field>
              <field name="inherit_id" ref="shop.nope"/>
              <field name="arch" type="xml"><xpath expr="//form" position="inside"/></field>
            </record></erp>""")
        self.assertHas("'nope' is not defined in this addon")

    def test_eval_ref_and_external_refs(self):
        self.views("""
            <erp><record id="g" model="res.groups">
              <field name="name">G</field>
              <field name="implied_ids" eval="[Command.link(ref('base.group_user')), Command.link(ref('other.thing'))]"/>
            </record></erp>""")
        self.assertHas("module 'other'", level="W")
        self.assertNotIn("module 'base'", " ".join(self.messages("W")))

    def test_menu_action_defined_later_is_only_a_warning(self):
        self.views("""
            <erp>
              <menuitem id="m" name="M" action="later"/>
              <record id="later" model="ir.actions.act_window"><field name="res_model">shop.item</field></record>
            </erp>""")
        self.assertEqual([m for m in self.messages("E")], [])
        self.assertHas("used before it is defined", level="W")

    def test_translated_attribute_selector(self):
        self.views("""
            <erp>
              <record id="v" model="ir.ui.view"><field name="model">shop.item</field>
                <field name="arch" type="xml"><form><field name="name"/></form></field></record>
              <record id="inh" model="ir.ui.view">
                <field name="model">shop.item</field><field name="inherit_id" ref="v"/>
                <field name="arch" type="xml">
                  <xpath expr="//button[@string='Save']" position="after"><field name="description"/></xpath>
                  <button string="Save" position="after"><field name="description"/></button>
                </field>
              </record>
            </erp>""")
        msgs = self.messages("E")
        self.assertEqual(sum("translated attribute" in m for m in msgs), 2, msgs)

    def test_bad_position(self):
        self.views("""
            <erp>
              <record id="v" model="ir.ui.view"><field name="model">shop.item</field>
                <field name="arch" type="xml"><form><field name="name"/></form></field></record>
              <record id="inh" model="ir.ui.view"><field name="model">shop.item</field><field name="inherit_id" ref="v"/>
                <field name="arch" type="xml"><field name="name" position="below"/></field></record>
            </erp>""")
        self.assertHas("position='below'")

    def test_view_field_not_declared_warns(self):
        self.views("""
            <erp><record id="v" model="ir.ui.view"><field name="model">shop.item</field>
              <field name="arch" type="xml"><form><sheet><field name="name"/><field name="colour"/></sheet></form></field>
            </record></erp>""")
        self.assertHas("'colour' is not declared", level="W")

    def test_tree_root_warns(self):
        self.views("""
            <erp><record id="v" model="ir.ui.view"><field name="model">shop.item</field>
              <field name="arch" type="xml"><tree><field name="name"/></tree></field></record></erp>""")
        self.assertHas("<list>", level="W")

    def test_protect_attribute_accepted(self):
        self.views('<erp><record id="kept" model="shop.item" protect="1"><field name="name">Kept</field></record></erp>')
        self.assertEqual(self.messages(), [])

    def test_unknown_record_attribute_lists_the_framework_attributes(self):
        self.views('<erp><record id="kept" model="shop.item" protected="1"><field name="name">Kept</field></record></erp>')
        self.assertHas("unknown attribute 'protected' on <record>; allowed: id, model, forcecreate, protect, uid, context")


class DuplicateIdTest(LintCase):
    def test_menu_updated_by_a_record_is_not_a_duplicate(self):
        self.append_views('<record id="shop_item_menu" model="ir.ui.menu"><field name="web_icon">lucide:box</field></record>\n')
        self.assertEqual(self.messages(), [])

    def test_demo_record_updating_data_is_not_a_duplicate(self):
        write(self.addon, "data/shop.item.csv", "id,name\nitem_a,A\n")
        write(self.addon, "demo/shop_demo.xml",
              '<erp><record id="item_a" model="shop.item"><field name="name">Demo A</field></record></erp>')
        m = self.addon / "manifest.toml"
        m.write_text(m.read_text().replace('"views/shop_views.xml",', '"views/shop_views.xml",\n    "data/shop.item.csv",')
                     + 'demo = ["demo/shop_demo.xml"]\n')
        self.assertEqual(self.messages(), [])

    def test_same_view_defined_twice_warns(self):
        self.append_views("""
            <record id="shop_item_list" model="ir.ui.view">
                <field name="name">shop.item.list</field>
                <field name="model">shop.item</field>
                <field name="arch" type="xml"><list><field name="name"/></list></field>
            </record>
        """)
        self.assertHas("id 'shop_item_list' defined again (first in views/shop_views.xml:3)", level="W")

    def test_id_reused_for_another_model_is_an_error(self):
        self.append_views("""
            <record id="shop_item_menu" model="ir.ui.view">
                <field name="model">shop.item</field>
                <field name="arch" type="xml"><form><field name="name"/></form></field>
            </record>
        """)
        self.assertHas("id 'shop_item_menu' is already used for model ir.ui.menu (views/shop_views.xml:40)")

    def add_file(self, rel, text, before_views=False):
        write(self.addon, rel, text)
        m = self.addon / "manifest.toml"
        views = '"views/shop_views.xml",'
        m.write_text(m.read_text().replace(views, f'"{rel}",\n    {views}' if before_views else f'{views}\n    "{rel}",'))

    def test_template_redefining_a_view_record_warns(self):
        self.add_file("views/b.xml", '<erp><template id="shop_item_list"><div/></template></erp>')
        self.assertHas("id 'shop_item_list' defined again (first in views/shop_views.xml:3)", level="W")

    def test_same_id_in_two_files_names_the_relative_path(self):
        rec = '<erp><record id="dup" model="shop.item"><field name="name">A</field></record></erp>'
        self.add_file("data/a.xml", rec)
        self.add_file("views/a.xml", rec)
        # each add_file lands right after views/shop_views.xml, so views/a.xml loads first
        self.assertEqual(self.messages(), ["id 'dup' defined again (first in views/a.xml:1)"])

    def test_csv_row_reused_for_another_model_is_an_error(self):
        self.add_file("data/shop.item.csv", "id,name\nitem_a,A\n", before_views=True)
        self.append_views('<record id="item_a" model="ir.actions.act_window"><field name="res_model">shop.item</field></record>\n')
        self.assertHas("id 'item_a' is already used for model shop.item (data/shop.item.csv:2)")

    def test_csv_row_updated_by_a_record_is_not_a_duplicate(self):
        # a record after a CSV row of the same model updates it; full copies are not told apart
        self.add_file("data/shop.item.csv", "id,name\nitem_a,A\n", before_views=True)
        self.append_views('<record id="item_a" model="shop.item"><field name="name">B</field></record>\n')
        self.assertEqual(self.messages(), [])

    def test_theme_template_binds_theme_view_model(self):
        new_addon.scaffold(self.root, "theme_shop", model="theme_shop.item")
        addon = self.root / "theme_shop"
        p = addon / "views/theme_shop_views.xml"
        p.write_text(p.read_text().replace("</erp>", '<template id="tpl"><div/></template>\n'
                                           '<record id="tpl" model="ir.ui.view"><field name="model">theme_shop.item</field>'
                                           '<field name="arch" type="xml"><form/></field></record>\n</erp>'))
        found = [f.msg for f in addon_lint.lint(addon) if f.level == "E"]
        self.assertTrue(any("id 'tpl' is already used for model theme.ir.ui.view" in m for m in found), found)


class DependsTest(LintCase):
    def setUp(self):
        super().setUp()
        write(self.root, "base/manifest.toml", 'name = "Base"\n')
        write(self.root, "deep/manifest.toml", 'name = "Deep"\ndepends = ["base"]\n')
        write(self.root, "mid/manifest.toml", 'name = "Mid"\ndepends = ["base", "deep"]\n')
        write(self.root, "other/manifest.toml", 'name = "Other"\ndepends = ["base"]\n')

    def menu_under(self, module):
        self.append_views(f'<menuitem id="extra_menu" name="Extra" parent="{module}.menu_root" action="shop_item_action"/>\n')

    def test_transitive_dependency_is_accepted(self):
        self.depend_on("mid")
        self.menu_under("deep")
        self.assertEqual(self.messages(addons_paths=[self.root]), [])

    def test_base_data_is_a_framework_addon(self):
        p = self.addon / "security/ir.access.csv"
        p.write_text(p.read_text() + "access_model_data,Read ids,base_data.model_ir_model_data,base.group_user,r,\n")
        self.assertEqual(self.messages(addons_paths=[self.root]), [])

    def test_empty_depends_still_reaches_base(self):
        m = self.addon / "manifest.toml"
        m.write_text(m.read_text().replace('depends = ["base"]', "depends = []"))
        self.menu_under("base")
        self.assertEqual(self.messages(addons_paths=[self.root]), ['depends does not list "base"'])

    def test_module_outside_the_dependency_closure_warns(self):
        self.depend_on("mid")
        self.menu_under("other")
        found = [f for f in self.lint(addons_paths=[self.root]) if "refers to module 'other'" in f.msg]
        self.assertEqual([(f.level, f.path) for f in found], [("W", "shop/views/shop_views.xml")])

    def test_missing_dependencies_are_named(self):
        self.depend_on("ghost")
        self.menu_under("deep")
        self.assertHas("refers to module 'deep', which is not in depends or their dependencies "
                       "(dependencies not found in --addons-path: ghost)", level="W", addons_paths=[self.root])


class ViewRootTest(LintCase):
    def setUp(self):
        super().setUp()
        write(self.root, "base/manifest.toml", 'name = "Base"\n')
        write(self.root, "web/manifest.toml", 'name = "Web"\ndepends = ["base"]\n')
        write(self.root, "contacts/manifest.toml", 'name = "Contacts"\ndepends = ["base", "web"]\n')
        write(self.root, "web_map/manifest.toml", 'name = "Map"\ndepends = ["base", "web", "contacts"]\n')

    def view(self, vid, arch):
        self.append_views(f'<record id="{vid}" model="ir.ui.view"><field name="model">shop.item</field>'
                          f'<field name="arch" type="xml">{arch}</field></record>\n')

    def test_registered_view_types_are_accepted(self):
        self.depend_on("web_map")
        self.view("v_hierarchy", '<hierarchy parent_field="parent_id"/>')
        self.view("v_activity", '<activity string="Items"/>')
        self.view("v_map", '<map latitude="lat" longitude="lng"/>')
        self.view("v_kanban", "<kanban><templates/></kanban>")
        self.assertEqual(self.messages(addons_paths=[self.root]), [])

    def test_view_type_of_an_addon_outside_the_dependencies_is_refused(self):
        self.view("v_map", '<map latitude="lat" longitude="lng"/>')
        self.view("v_kanban", "<kanban><templates/></kanban>")
        self.assertHas("view root <map> is a view type of addon 'web_map', which is not among this addon's dependencies",
                       addons_paths=[self.root])
        self.assertHas("view root <kanban> is a view type of addon 'web'", addons_paths=[self.root])

    def test_view_type_with_an_incomplete_closure_warns(self):
        self.depend_on("ghost")
        self.view("v_map", '<map latitude="lat" longitude="lng"/>')
        self.assertEqual(self.messages("E", addons_paths=[self.root]), [])
        self.assertHas("view root <map> is a view type of addon 'web_map'", level="W", addons_paths=[self.root])
        self.assertHas("(dependencies not found in --addons-path: ghost)", level="W", addons_paths=[self.root])

    def test_inline_relation_view_is_refused_in_base_and_extended_forms(self):
        self.view("base_form_nested", '<form><field name="lines"><list/></field></form>')
        self.append_views('''<record id="inherit_nested" model="ir.ui.view">
            <field name="model">shop.item</field><field name="inherit_id" ref="base_form_nested"/>
            <field name="arch" type="xml"><field name="name" position="after">
            <field name="lines"><form/></field></field></field></record>''')
        self.assertEqual(sum("cannot contain an inline view" in m for m in self.messages("E")), 2)

    def test_separate_relation_view_references_are_allowed(self):
        self.view("form_ref", """<form><field name="lines"
            context="{'list_view_ref': 'shop.line_list'}"/></form>""")
        self.assertFalse(any("inline view" in m for m in self.messages("E")))

    def test_unknown_view_root_warns(self):
        self.view("v_gantt", '<gantt date_start="date"/>')
        self.assertHas("view root <gantt> is not a view type this lint knows", level="W")


class LayerTest(LintCase):
    def native(self, name, package, deps):
        if name != "shop":
            new_addon.scaffold(self.root, name, model=f"{name}.item")
        write(self.root / name, "Cargo.toml", f'[package]\nname = "{package}"\n' + deps)
        return addon_lint.lint(self.root / name, [self.root])

    def test_uom_may_depend_on_erp_modules_as_check_layers_allows(self):
        found = self.native("uom", "erp-addon-uom", '[dependencies]\nerp-sdk = "0.1"\nerp-modules = "0.1"\n')
        self.assertEqual([f.msg for f in found if f.level == "E"], [])

    def test_erp_modules_exception_is_scoped(self):
        shop = self.native("shop", "erp-addon-shop", '[dependencies]\nerp-modules = "0.1"\n')
        self.assertTrue(any("'erp-modules'" in f.msg for f in shop if f.level == "E"))
        uom = self.native("uom", "erp-addon-uom", '[build-dependencies]\nerp-modules = "0.1"\n')
        self.assertTrue(any("[build-dependencies] depends on 'erp-modules'" in f.msg for f in uom if f.level == "E"))

    def test_core_crates_outside_the_allowlist_are_refused(self):
        found = self.native("shop", "erp-addon-shop",
                            '[dependencies]\nerp-sdk = "0.1"\nerp-data = "0.1"\nerp-ui-compiler-host = "0.1"\n'
                            'orm = { package = "erp-orm", version = "0.1" }\nserde = "1"\n'
                            'erp-addon-base = { path = "../base" }\n')
        errs = [f.msg for f in found if f.level == "E"]
        for crate in ("erp-data", "erp-ui-compiler-host", "erp-orm"):
            self.assertTrue(any(f"depends on '{crate}'" in m for m in errs), (crate, errs))
        self.assertTrue(any("depends on 'erp-orm' (as 'orm')" in m for m in errs), errs)
        self.assertEqual(len(errs), 3, errs)

    def test_renamed_erp_modules_dependency_of_uom_is_allowed(self):
        found = self.native("uom", "erp-addon-uom", '[dependencies]\nmods = { package = "erp-modules", version = "0.1" }\n')
        self.assertEqual([f.msg for f in found if f.level == "E"], [])

    def test_target_specific_tables_are_checked(self):
        found = self.native("shop", "erp-addon-shop",
                            "[target.'cfg(unix)'.dependencies]\nerp-orm = \"0.1\"\n"
                            "[target.'cfg(unix)'.build-dependencies]\nerp-data = \"0.1\"\n"
                            "[target.'cfg(unix)'.dev-dependencies]\nerp-testkit = \"0.1\"\nerp-rpc = \"0.1\"\n")
        errs = sorted(f.msg.split(":")[0] for f in found if f.level == "E")
        self.assertEqual(errs, ["[target.'cfg(unix)'.build-dependencies] depends on 'erp-data'",
                                "[target.'cfg(unix)'.dependencies] depends on 'erp-orm'",
                                "[target.'cfg(unix)'.dev-dependencies] depends on 'erp-rpc'"])
        uom = self.native("uom", "erp-addon-uom", "[target.'cfg(unix)'.dependencies]\nerp-modules = \"0.1\"\n")
        self.assertEqual([f.msg for f in uom if f.level == "E"], [])


class ModelsTest(LintCase):
    def models(self, text):
        write(self.addon, "models/10_item.toml", text)

    def test_business_and_temporal_keys(self):
        self.models('''
            [[model]]
            name = "shop.item"
            [[model.field]]
            name = "name"
            type = "char"
            [[model.field]]
            name = "period"
            type = "date_range"
            bounds = "[)"
            [[model.key]]
            name = "_ref"
            fields = ["name"]
            nulls_distinct = true
            message = "Duplicate reference"
            [[model.key]]
            name = "_period"
            without_overlaps = "period"
            message = "Overlapping reservation"
        ''')
        self.assertFalse(any("key" in msg or "range" in msg for msg in self.messages()))

    def test_invalid_key_shape_and_policy(self):
        self.models('''
            [[model]]
            name = "shop.item"
            [[model.key]]
            name = "_a"
            typo = true
            fields = "name"
            [[model.key]]
            name = "_b"
            without_overlaps = "period"
            nulls_distinct = false
            message = "Overlap"
        ''')
        self.assertHas("key needs a nonempty message")
        self.assertHas("unknown business key option 'typo'")
        self.assertHas("key fields must be an array")
        self.assertHas("boolean on an ordinary key")

    def test_unknown_keys_and_types(self):
        self.models("""
            [[model]]
            name = "shop.item"
            colour = 1
            [[model.field]]
            name = "a"
            type = "varchar"
            [[model.field]]
            name = "b"
            type = "char"
            widget = "x"
            """)
        self.assertHas("unknown model key 'colour'")
        self.assertHas("type 'varchar'")
        self.assertHas("unknown field key 'widget'")

    def test_compute_refused_and_relations(self):
        self.models("""
            [[model]]
            name = "shop.item"
            [[model.field]]
            name = "a"
            type = "integer"
            compute = "_c"
            [[model.field]]
            name = "o"
            type = "one2many"
            comodel = "shop.item"
            [[model.field]]
            name = "m"
            type = "many2many"
            comodel = "shop.item"
            relation = "r"
            [[model.field]]
            name = "x"
            type = "many2one"
            """)
        self.assertHas("compute is refused")
        self.assertHas("one2many needs inverse")
        self.assertHas("go together")
        self.assertHas("many2one needs comodel")

    def test_name_xor_extend(self):
        self.models('[[model]]\nname = "shop.item"\nextend = "res.partner"\n')
        self.assertHas("exactly one of name / extend")

    def test_model_used_by_view_but_not_defined(self):
        write(self.root, "base/manifest.toml", 'name = "Base"\nversion = "1.0.0"\n')
        write(self.addon, "models/10_item.toml", '[[model]]\nname = "shop.other"\n')
        self.assertHas("neither by this addon nor by its dependencies", addons_paths=[self.root])

    def test_dependency_models_are_found_with_addons_path(self):
        write(self.root, "base/manifest.toml", 'name = "Base"\nversion = "1.0.0"\n')
        write(self.root, "base/models/10_p.toml", '[[model]]\nname = "res.partner"\n')
        write(self.root, "shop/views/more.xml", """
            <erp><record id="pv" model="ir.ui.view"><field name="model">res.partner</field>
              <field name="arch" type="xml"><form><field name="name"/></form></field></record></erp>""")
        m = self.addon / "manifest.toml"
        m.write_text(m.read_text().replace('"views/shop_views.xml",', '"views/shop_views.xml",\n    "views/more.xml",'))
        self.assertEqual(self.messages(addons_paths=[self.root]), [])

    def test_unverifiable_without_dependencies_is_a_warning(self):
        write(self.addon, "views/more.xml", """
            <erp><record id="pv" model="ir.ui.view"><field name="model">res.partner</field>
              <field name="arch" type="xml"><form><field name="name"/></form></field></record></erp>""")
        m = self.addon / "manifest.toml"
        m.write_text(m.read_text().replace('"views/shop_views.xml",', '"views/shop_views.xml",\n    "views/more.xml",'))
        self.assertEqual(self.messages("E"), [])
        self.assertHas("cannot verify 1 model(s)", level="W")


class NativeTest(LintCase):
    def test_native_macro_mismatch(self):
        write(self.addon, "Cargo.toml", '[package]\nname = "addon-shop"\n')
        write(self.addon, "src/lib.rs", 'erp_sdk::addon!(name = "other", depends = ["base", "mail"]);\n#[model(name = "shop.item", description = "Item")]\npub struct Item {}\n')
        msgs = self.messages("W")
        self.assertTrue(any("differs from the directory name" in m for m in msgs), msgs)
        self.assertTrue(any("depends" in m and "differ" in m for m in msgs), msgs)
        self.assertEqual(self.messages("E"), [])  # native: the model comes from src, no TOML needed


class CliTest(LintCase):
    def setUp(self):
        super().setUp()
        out = contextlib.redirect_stdout(io.StringIO())
        err = contextlib.redirect_stderr(io.StringIO())
        out.__enter__(), err.__enter__()
        self.addCleanup(out.__exit__, None, None, None)
        self.addCleanup(err.__exit__, None, None, None)

    def test_exit_codes(self):
        self.assertEqual(addon_lint.main([str(self.addon)]), 0)
        (self.addon / "views/shop_views.xml").unlink()
        self.assertEqual(addon_lint.main([str(self.addon)]), 1)
        self.assertEqual(addon_lint.main([str(self.root / "nope")]), 2)

    def test_strict_fails_on_warnings(self):
        m = self.addon / "manifest.toml"
        m.write_text(m.read_text().replace('depends = ["base"]', 'depends = []'))
        self.assertEqual(addon_lint.main([str(self.addon)]), 0)
        self.assertEqual(addon_lint.main(["--strict", str(self.addon)]), 1)

    def test_native_cargo_layer_checks(self):
        (self.addon / "src").mkdir(exist_ok=True)
        (self.addon / "src/lib.rs").write_text('erp_sdk::addon!(name = "shop", depends = ["base"]);\n')
        (self.addon / "Cargo.toml").write_text(
            '[package]\nname = "erp-addon-shop"\n'
            '[dependencies]\nerp-sdk = "0.1"\nerp-orm = "0.1"\nerp-testkit = "0.1"\n'
            '[dev-dependencies]\nerp-modules = "0.1"\n'
        )
        findings = addon_lint.lint(self.addon, [self.root])
        errs = [f.msg for f in findings if f.level == "E"]
        warns = [f.msg for f in findings if f.level == "W"]
        self.assertTrue(any("erp-orm" in m for m in errs), errs)
        self.assertTrue(any("erp-testkit" in m for m in errs), errs)
        self.assertTrue(any("erp-modules" in m and "crates/erp-suite-shop" in m for m in errs), errs)
        self.assertEqual(warns, [])


if __name__ == "__main__":
    unittest.main()
