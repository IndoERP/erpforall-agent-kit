"""addon-graph.py: fixture addons in a temp dir; every command, exit codes, and what is reported as not understood."""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from _load import load

graph = load("addon-graph")

FILES = {
    "ws/addons/shop/manifest.toml": 'name = "Shop"\nsummary = "A tiny shop"\ndepends = ["base"]\ndata = ["views/v.xml", "security/ir.access.csv"]\n',
    "ws/addons/shop/Cargo.toml": '[package]\nname = "erp-addon-shop"\n',
    "ws/addons/shop/src/lib.rs": '''//! a doc line with #[model(name = "fake.model")] that must be ignored
#[model(name = "shop.order", description = "Sale order", inherit = [Thread])]
pub struct Order {
    /// a comment with a } brace
    #[field(char, required, string = "Reference")]
    pub name: Option<Arc<str>>,
    #[field(many2one, comodel = "shop.customer")]
    pub customer_id: Option<RecId>,
    #[field(char)]
    pub r#type: Option<Arc<str>>,
}
#[model(name = "shop.customer", description = "Customer")]
pub struct Customer {
    #[field(char)]
    pub name: Option<Arc<str>>,
}
#[methods(Order)]
impl Order {
    #[rpc(effect = write)]
    async fn confirm(this: &RecordSet<Order>) -> Result<()> { let _x = "{"; Ok(()) }
    #[method]
    fn _helper() {}
}
#[methods(Elsewhere)]
impl Elsewhere {}
''',
    "ws/addons/shop/views/v.xml": '''<erp>
  <record id="order_form" model="ir.ui.view">
    <field name="model">shop.order</field>
    <field name="arch" type="xml"><form><field name="name"/><field name="customer_id"/></form></field>
  </record>
  <record id="order_form_x" model="ir.ui.view">
    <field name="model">shop.order</field>
    <field name="inherit_id" ref="order_form"/>
    <field name="arch" type="xml"><form/></field>
  </record>
  <record id="order_action" model="ir.actions.act_window">
    <field name="name">Orders</field>
    <field name="res_model">shop.order</field>
  </record>
  <menuitem id="order_menu" name="Orders" action="order_action"/>
</erp>
''',
    "ws/addons/shop/security/ir.access.csv": "id,name,model_id/id,group_id/id,operation\naccess_order,Order,shop.model_shop_order,base.group_user,crud\n",
    "ws/addons/loyalty/manifest.toml": 'name = "Loyalty"\ndepends = ["shop"]\n',
    "ws/addons/loyalty/models/10_card.toml": '''[[model]]
name = "loyalty.card"
description = "Card"

[[model.field]]
name = "order_id"
type = "many2one"
comodel = "shop.order"

[[model]]
extend = "shop.order"

[[model.field]]
name = "points"
type = "integer"
''',
}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = Path(tempfile.mkdtemp(prefix="agfix"))
        for p, t in FILES.items():
            f = cls.d / p
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(t)
        cls.ws = cls.d / "ws"

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def run_cli(self, *argv):
        import os
        old = os.getcwd()
        os.chdir(self.ws)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
                code = graph.main(list(argv))
        finally:
            os.chdir(old)
        return code, buf.getvalue()


class BuildTests(Base):
    def test_graph_contents(self):
        import os
        old = os.getcwd(); os.chdir(self.ws)
        try:
            g = graph.build([Path("addons")])
        finally:
            os.chdir(old)
        self.assertEqual(set(g.addons), {"shop", "loyalty"})
        self.assertEqual(g.addons["loyalty"]["depends"], ["shop"])
        self.assertNotIn("fake.model", g.models)
        self.assertEqual(set(g.models), {"shop.order", "shop.customer", "loyalty.card"})
        order = g.models["shop.order"]
        self.assertEqual({"name", "customer_id", "type", "points"}, set(order["fields"]))  # r#type, and a field from an extension
        self.assertEqual(order["fields"]["customer_id"]["comodel"], "shop.customer")
        self.assertEqual(order["fields"]["customer_id"]["line"], 7)
        self.assertTrue(order["methods"]["confirm"]["rpc"])
        self.assertFalse(order["methods"]["_helper"]["rpc"])
        self.assertIn("shop.customer", {c for c in [f["comodel"] for f in order["fields"].values()]})
        self.assertEqual({"shop.order_form", "shop.order_form_x"}, set(g.views))
        self.assertEqual(g.views["shop.order_form_x"]["inherits"], "shop.order_form")
        self.assertEqual(g.views["shop.order_form"]["fields"], ["customer_id", "name"])
        self.assertEqual(g.menus["shop.order_menu"]["action"], "shop.order_action")
        self.assertEqual(g.access[0]["model_tail"], "shop_order")
        self.assertEqual(graph.access_model(g, g.access[0]), "shop.order")
        self.assertTrue(any("`Elsewhere`" in why for _, _, why in g.unparsed))


class CommandTests(Base):
    def test_summary(self):
        code, out = self.run_cli("summary")
        self.assertEqual(code, 0)
        self.assertIn("2 addons", out)
        self.assertIn("not understood", out)

    def test_addon_lookup(self):
        code, raw = self.run_cli("addon", "shop", "--json")
        self.assertEqual(code, 0)
        data = json.loads(raw)
        self.assertEqual(data["at"], "addons/shop/manifest.toml:1")
        self.assertEqual(data["depends"], ["base"])
        self.assertEqual(data["direct_dependents"], [
            {"addon": "loyalty", "at": "addons/loyalty/manifest.toml:1"}])
        self.assertEqual([(d["model"], d["how"]) for d in data["declarations"]],
                         [("shop.customer", "defines"), ("shop.order", "defines")])
        code, out = self.run_cli("addon", "loyalty")
        self.assertEqual(code, 0)
        self.assertIn("extends shop.order (addons/loyalty/models/10_card.toml:", out)

    def test_addon_lookup_miss(self):
        code, raw = self.run_cli("addon", "shopp", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(raw), {"exists": False, "did_you_mean": ["shop"]})

    def test_model(self):
        code, out = self.run_cli("model", "shop.order")
        self.assertEqual(code, 0)
        for want in ("customer_id: many2one -> shop.customer", "confirm [rpc write]", "order_form", "order_action", "order_menu",
                     "access_order", "extends by loyalty"):
            self.assertIn(want, out)
        code, out = self.run_cli("model", "shop.ordr")
        self.assertEqual(code, 1)
        self.assertIn("shop.order", out)
        self.assertEqual(json.loads(self.run_cli("--json", "model", "shop.order")[1])["model"], "shop.order")

    def test_field(self):
        self.assertEqual(self.run_cli("field", "shop.order", "customer_id")[0], 0)
        code, out = self.run_cli("field", "shop.order", "custmer_id")
        self.assertEqual(code, 1)
        self.assertIn("did you mean: customer_id", out)
        self.assertEqual(self.run_cli("field", "shop.order", "write_date")[0], 0)
        self.assertEqual(self.run_cli("field", "res.partner", "name")[0], 1)  # outside these addons: not asserted either way
        self.assertEqual(self.run_cli("field", "shop.order", "points")[0], 0)

    def test_impact(self):
        code, out = self.run_cli("--json", "impact", "addons/shop/src/lib.rs")
        data = json.loads(out)
        self.assertEqual(data["addons"], ["shop"])
        self.assertEqual(data["dependent_addons"], ["loyalty"])
        self.assertIn("shop.order", data["models"])
        self.assertTrue(any("access row access_order" in r for r in data["references"]))
        self.assertTrue(any("loyalty.card.order_id" in r for r in data["references"]))
        self.assertTrue(any(l.endswith("/loyalty") for l in data["lint"]))

    def test_context(self):
        code, out = self.run_cli("context", "add a confirm button to the order")
        self.assertEqual(code, 0)
        self.assertIn("addons/shop/src/lib.rs:2  model shop.order", out)
        self.assertIn("rpc shop.order.confirm", out)
        self.assertLessEqual(len(out.splitlines()), graph.CONTEXT_LINES)
        self.assertEqual(self.run_cli("context", "zzzqqq")[0], 1)
        code, out = self.run_cli("context", "list the items")  # `list` must not match a longer word
        self.assertNotIn("shop.order", out)

    def test_context_miss_names_the_guide_website(self):
        code, out = self.run_cli("context", "zzzqqq")
        self.assertEqual(code, 1)
        self.assertIn("https://indoerp.github.io/ERPForAll/", out)
        code, out = self.run_cli("context", "add a confirm button to the order")
        self.assertEqual(code, 0)
        self.assertNotIn("indoerp.github.io", out)

    def test_macos_resource_fork_files_are_ignored(self):
        bad = self.ws / "addons/shop/security/._ir.access.csv"
        bad.write_bytes(b"\x00\x05\x16\x07")
        try:
            code, out = self.run_cli("summary")
            self.assertEqual(code, 0)
            self.assertIn("1 access_rows", out)
        finally:
            bad.unlink()

    def test_impact_emits_affected_addons_and_suggested_packages(self):
        suite = self.ws / "crates" / "erp-suite-shop" / "Cargo.toml"
        suite.parent.mkdir(parents=True, exist_ok=True)
        suite.write_text('[package]\nname = "erp-suite-shop"\n')
        code, out = self.run_cli("--json", "impact", "addons/shop/src/lib.rs")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertIn("shop", data["affected_addons"])
        self.assertIn("erp-addon-shop", data["suggested_packages"])
        self.assertIn("erp-suite-shop", data["suggested_packages"])

    def test_usage_error_without_addons(self):
        import os
        old = os.getcwd(); os.chdir(self.d)
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(graph.main(["summary"]), 2)
        finally:
            os.chdir(old)


class ResolutionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.addons = self.root / "addons"
        self.put("addons/shop/manifest.toml", 'name = "Shop"')

    def put(self, path, source):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(source)
        return file

    def test_scoped_types_forward_extensions_and_negative_diagnostics(self):
        self.put("addons/acme/manifest.toml", 'depends = ["shop"]')
        self.put("addons/acme/src/early.rs", """
use erp_addon_shop::{Chosen as Imported};
#[ extend ( Imported ) ] struct Extra { #[field(char) ] pub code: String }
#[methods(Imported)] impl Extra { #[rpc(effect = read)] fn lookup() {} }
#[methods(Entry)] impl Unqualified {}
#[methods(NoSuchType)] impl Absent {}
#[methods(erp_addon_shop::nonexistent::Entry)] impl WrongPath {}
#[extend(Missing)] struct Lost;
""")
        self.put("addons/shop/src/hidden.rs", '#[model(name = "fixture.hidden")] struct Hidden;')
        self.put("addons/shop/src/lib.rs", """
#[cfg(test)]
#[path = "hidden.rs"]
mod external_test;
pub use bridge::*;
mod bridge { pub use crate::left::Entry as Chosen; }
mod left {
    #[model(name = "shop.left") ] pub struct Entry;
}
mod right {
    #[model(name = "shop.right")] pub struct Entry;
    #[methods(Entry)] impl Entry { #[method] fn right_only() {} }
}
#[cfg(test)]
mod test_fixture {
    #[model(name = "shop.fake")] struct Fake;
}
""")
        g = graph.build([self.addons])
        self.assertEqual(set(g.models), {"shop.left", "shop.right"})
        self.assertIn("code", g.models["shop.left"]["fields"])
        self.assertEqual(set(g.models["shop.left"]["methods"]), {"lookup"})
        self.assertEqual(set(g.models["shop.right"]["methods"]), {"right_only"})
        self.assertEqual(len(g.unparsed), 4)
        reasons = " ".join(why for _, _, why in g.unparsed)
        for target in ("ambiguous: shop.left, shop.right", "NoSuchType", "Missing", "nonexistent"):
            self.assertIn(target, reasons)

    def test_macro_links_all_calls_and_preserves_implementation_and_invocation(self):
        self.put("addons/shop/src/guards.rs", """macro_rules! guard {
    ($module:ident, $ty:ident) => {
        mod $module {
            #[methods($ty)] impl $ty {
                #[method(override)] async fn write() {}
            }
        }
    };
}
guard!(one, First);
guard!(two, Second);
""")
        self.put("addons/shop/src/models.rs", """
#[model(name = "shop.first")] struct First;
#[model(name = "shop.second")] struct Second;
""")
        g = graph.build([self.addons])
        self.assertEqual(g.unparsed, [])
        edges = graph.export_graph(g)["edges"]
        for name, line in (("shop.first", 10), ("shop.second", 11)):
            source, = g.models[name]["methods"]["write"]["sources"]
            self.assertEqual((source["line"], source["invocation"]), (5, line))
            self.assertEqual({e["line"] for e in edges if e["to"] == f"method:{name}.write"}, {5, line})

    def test_macro_literal_and_optional_balanced_expression(self):
        self.put("addons/shop/src/stock.rs", """macro_rules! gated_master {
    ($mod:ident, $ty:ident, $group:ident, $label:literal $(, $fields:expr)?) => {
        mod $mod {
            #[methods($ty)] impl $ty {
                #[method(override)] fn write() { $(check($fields);)? }
            }
        }
    };
}
gated_master!(lot, Lot, LOTS, "Tracking, by lot");
gated_master!(package, Package, PACKAGES, "Packages", ROUTES);
gated_master!(
    serial, Serial, LOTS, r#"Tracking ), by serial"#,
    &[("field", GROUP, { label("],", 1) }), ("other", GROUP, "Other")]
);
#[model(name = "shop.lot")] struct Lot;
#[model(name = "shop.package")] struct Package;
#[model(name = "shop.serial")] struct Serial;
""")
        g = graph.build([self.addons])
        self.assertEqual(g.unparsed, [])
        for model, invocation in (("shop.lot", 10), ("shop.package", 11), ("shop.serial", 12)):
            source, = g.models[model]["methods"]["write"]["sources"]
            self.assertEqual((source["line"], source["invocation"]), (5, invocation))

    def test_macro_identifier_forwarding_uses_outer_invocation(self):
        self.put("addons/shop/src/mrp.rs", """macro_rules! reject_upsert {
    ($model:ident) => {
        #[methods($model)] impl $model {
            #[method(override)] fn upsert() {}
        }
    }
}
macro_rules! definition_detail {
    ($ty:ident) => {
        #[methods($ty)] impl $ty {
            #[method(override)] fn create() {}
        }
        reject_upsert!($ty);
    };
}
definition_detail!(Line);
reject_upsert!(Bom);
definition_detail!(Routing);
#[model(name = "shop.line")] struct Line;
#[model(name = "shop.bom")] struct Bom;
#[model(name = "shop.routing")] struct Routing;
""")
        g = graph.build([self.addons])
        self.assertEqual(g.unparsed, [])
        edges = graph.export_graph(g)["edges"]
        for model, invocation in (("shop.line", 16), ("shop.bom", 17), ("shop.routing", 18)):
            methods = g.models[model]["methods"]
            self.assertEqual(set(methods), {"upsert"} if model == "shop.bom" else {"create", "upsert"})
            for name, info in methods.items():
                line = 4 if name == "upsert" else 11
                source, = info["sources"]
                self.assertEqual((source["line"], source["invocation"]), (line, invocation))
                self.assertEqual({e["line"] for e in edges if e["to"] == f"method:{model}.{name}"}, {line, invocation})

    def test_unsupported_macro_calls_do_not_hide_good_calls_or_guess_targets(self):
        self.put("addons/shop/src/guards.rs", """macro_rules! guard {
    ($ty:ident, $label:literal $(, $fields:expr)?) => {
        #[methods($ty)] impl $ty { #[method] fn guarded() {} }
    };
}
guard!(Good, "valid");
guard!(Other, FORMAT);
guard!(Other, "too many", A, B);
macro_rules! multi {
    ($ty:ident) => { guard!($ty, "one"); };
    () => {};
}
multi!(Other);
macro_rules! wrapper {
    ($ty:ident) => { guard!($ty, "valid"); };
}
macro_rules! nested {
    ($ty:ident) => { wrapper!($ty); };
}
nested!(Other);
macro_rules! conditional {
    ($ty:ident $(, $expr:expr)?) => {
        $(#[methods($ty)] impl $ty { #[method] fn maybe() { evaluate($expr); } })?
    };
}
conditional!(Other);
#[model(name = "shop.good")] struct Good;
#[model(name = "shop.other")] struct Other;
""")
        g = graph.build([self.addons])
        self.assertEqual(set(g.models["shop.good"]["methods"]), {"guarded"})
        self.assertEqual(g.models["shop.other"]["methods"], {})
        self.assertEqual({line for _, line, _ in g.unparsed}, {7, 8, 10, 18, 23})

    def test_core_fields_exposure_and_impact(self):
        for file in graph.CORE_INPUTS:
            self.put(file, "")
        self.put(graph.CORE_KEYS, """
const ROW_VERSION: &str = "row_version";
const ROW_VERSION_FIELDS: &[FieldDecl] = &[FieldDecl::new(ROW_VERSION, KindDecl::RowVersion)];
""")
        self.put(graph.CORE_MODULES, "static IMPLS: [&MethodImpl; 0] = [];")
        self.put(graph.CORE_REGISTRY, """
const BASE_FIELDS: &[FieldDecl] = &[FieldDecl::new("id", KindDecl::Id)];
const USERS_FIELDS: &[FieldDecl] = &[FieldDecl::char("login")];
const MAGIC_FIELDS: &[FieldDecl] = &[FieldDecl::datetime("write_date")];
static BASE: ModelDecl = ModelDecl::new("base", "base").kind(ModelKind::Abstract).fields(BASE_FIELDS);
static USERS: ModelDecl = ModelDecl::new("base", "res.users").fields(USERS_FIELDS);
""")
        self.put(graph.CORE_ORM + "/records.rs", """
impl Model for ResUsers { const MODEL_NAME: &'static str = "res.users"; }
""")
        self.put(graph.CORE_ORM + "/rpc/core.rs", """
static CORE_RPC: [&RpcImpl; 1] = [&WRITE];
core_rpc!(WRITE, "base", "write", Write, Records, PARAMS, bind_write);
""")
        self.put(graph.CORE_ORM + "/dispatch.rs", "let registered = crate::hooks::BUILTIN_IMPLS.iter();")
        self.put(graph.CORE_ORM + "/hooks.rs", """
static BUILTIN_IMPLS: [&MethodImpl; 1] = [&INIT];
static UNUSED: MethodImpl = MethodImpl { addon: "base", model: "base", method: "unused" };
static INIT: MethodImpl = MethodImpl { addon: "base", model: "base", method: "init" };
#[cfg(test)] mod tests {
    static FAKE: MethodImpl = MethodImpl { addon: "base", model: "base", method: "fake" };
}
""")
        self.put("addons/shop/src/scope.rs", """
#[model(name = "product.barcode.scope", log_access = false, row_version = true) ] struct BarcodeScope;
#[extend(ResUsers)] struct UsersExtra;
#[methods(ResUsers)] impl UsersExtra { #[method(override)] fn write() {} }
#[methods(BarcodeScope)] impl BarcodeScope { #[rpc(hide)] fn write() {} }
""")
        def cli(*args):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = graph.main(["--addons-path", str(self.addons), "--framework-root", str(self.root), "--json", *args])
            return code, json.loads(buf.getvalue())

        self.assertEqual(cli("summary")[1]["not_understood"], [])
        self.assertEqual(cli("field", "res.users", "login")[1]["kind"], "char")
        self.assertTrue(cli("field", "res.users", "id")[1]["at"].endswith("compose.rs:2"))
        self.assertEqual(cli("field", "res.users", "write_date")[0], 0)
        self.assertEqual(cli("field", "product.barcode.scope", "write_date")[0], 1)
        self.assertEqual(cli("field", "product.barcode.scope", "row_version")[1]["kind"], "row_version")
        methods = cli("model", "res.users")[1]["methods"]
        self.assertTrue(methods["write"]["rpc"])
        self.assertEqual(len(methods["write"]["sources"]), 2)
        self.assertFalse(methods["init"]["rpc"])
        self.assertNotIn("fake", methods)
        self.assertNotIn("unused", methods)
        self.assertFalse(cli("model", "product.barcode.scope")[1]["methods"]["write"]["rpc"])
        self.assertIn("base", cli("impact", str(self.root / graph.CORE_ORM / "hooks.rs"))[1]["models"])
        self.assertEqual(cli("context", "res.users.login")[1]["results"][0]["item"], "field res.users.login")


    def test_model_ref_types_resolve_extensions_methods_and_inherit(self):
        self.put("addons/shop/models/10_shop.toml", """[[model]]
name = "shop.order"

[[model.field]]
name = "state"
type = "char"

[[model]]
name = "shop.customer"

[[model]]
name = "shop.tag"
""")
        self.put("addons/acme/manifest.toml", 'depends = ["shop"]')
        self.put("addons/acme/src/lib.rs", """use erp_sdk::prelude::*;
use erp_sdk::model_ref;
erp_sdk::model_ref!(pub Order = "shop.order" { state: Option<Arc<str>> });
erp_sdk::model_ref!(Customer = "shop.customer");
model_ref! {
    /// Tags, declared by the data-only addon `shop`.
    #[allow(dead_code)]
    pub(crate) Tag = "shop.tag" {}
}
mod refs;
mod sales;
pub use refs::Deep;
#[extend(Order)]
pub struct OrderExtra {
    #[field(char, string = "Channel")]
    pub channel: Option<Arc<str>>,
}
#[methods(Order)]
impl OrderExtra {
    #[rpc(effect = write)]
    async fn action_route(this: &RecordSet<Order>) -> Result<()> { Ok(()) }
}
#[model(name = "acme.note", inherit = [Tag])]
pub struct Note {}
""")
        self.put("addons/acme/src/refs.rs", 'erp_sdk::model_ref!(pub Deep = "shop.order");\n')
        self.put("addons/acme/src/sales.rs", """use crate::{Customer, Order as Sold};
#[extend(Customer)]
pub struct CustomerExtra {
    #[field(integer)]
    pub order_total: i32,
}
#[extend(Sold)]
pub struct SoldExtra {
    #[field(boolean)]
    pub routed: bool,
}
""")
        self.put("addons/routing/manifest.toml", 'depends = ["acme"]')
        self.put("addons/routing/src/lib.rs", """use erp_addon_acme::Deep;
#[extend(Deep)]
pub struct Lane {
    #[field(char)]
    pub lane: Option<Arc<str>>,
}
""")
        g = graph.build([self.addons])
        self.assertEqual(g.unparsed, [])
        self.assertEqual(set(g.models), {"shop.order", "shop.customer", "shop.tag", "acme.note"})
        order = g.models["shop.order"]
        self.assertEqual(sorted((a, h, Path(p).name, ln) for a, h, p, ln in order["decls"]),
                         [("acme", "extends", "lib.rs", 13), ("acme", "extends", "sales.rs", 7),
                          ("routing", "extends", "lib.rs", 2), ("shop", "defines", "10_shop.toml", 1)])
        # the reference's field list names shop's `state`; it neither adds nor re-attributes a field
        self.assertEqual({k: (v["addon"], v["line"]) for k, v in order["fields"].items()},
                         {"state": ("shop", 4), "channel": ("acme", 15), "routed": ("acme", 9), "lane": ("routing", 4)})
        source, = order["methods"]["action_route"]["sources"]
        self.assertEqual((source["addon"], Path(source["path"]).name, source["line"], source["rpc"]), ("acme", "lib.rs", 20, True))
        self.assertIn("order_total", g.models["shop.customer"]["fields"])
        self.assertIn("shop.tag", g.models["acme.note"]["inherits"])

    def test_model_ref_scoping_and_negative_diagnostics(self):
        self.put("addons/shop/models/10_shop.toml", '[[model]]\nname = "shop.order"\n\n[[model]]\nname = "shop.customer"\n')
        self.put("addons/acme/manifest.toml", 'depends = ["shop"]')
        self.put("addons/acme/src/lib.rs", """use erp_sdk::prelude::*;
mod left {
    erp_sdk::model_ref!(pub Local = "shop.order");
    #[extend(Local)] pub struct LeftExtra { #[field(char)] pub left_code: Option<Arc<str>> }
}
mod right {
    erp_sdk::model_ref!(pub Local = "shop.customer");
    #[extend(Local)] pub struct RightExtra { #[field(char)] pub right_code: Option<Arc<str>> }
}
mod elsewhere {
    #[extend(Local)] pub struct Guess {}
}
// erp_sdk::model_ref!(Ghost = "ghost.model");
const NOTE: &str = "erp_sdk::model_ref!(Ghost = \\"ghost.model\\")";
#[extend(Ghost)] pub struct Haunted {}
erp_sdk::model_ref!(pub Named = MODEL_NAME);
erp_sdk::model_ref!(pub Partner = "res.partner");
#[extend(Partner)] pub struct Nickname { #[field(char)] pub nickname: Option<Arc<str>> }
#[cfg(test)]
mod tests {
    erp_sdk::model_ref!(Fake = "fake.model");
}
#[extend(Fake)] pub struct Faked {}
""")
        g = graph.build([self.addons])
        self.assertIn("left_code", g.models["shop.order"]["fields"])
        self.assertIn("right_code", g.models["shop.customer"]["fields"])
        self.assertNotIn("right_code", g.models["shop.order"]["fields"])
        # the literal names the model even when no indexed addon declares it
        self.assertEqual([(a, h, ln) for a, h, _, ln in g.models["res.partner"]["decls"]], [("acme", "extends", 18)])
        self.assertNotIn("fake.model", g.models)
        self.assertEqual(sorted((ln, why) for _, ln, why in g.unparsed), [
            (11, "#[extend] target type `Local` is ambiguous: shop.customer, shop.order"),
            (15, "#[extend] target type `Ghost` is unresolved"),
            (16, "model_ref! without a type name and a literal model name"),
            (23, "#[extend] target type `Fake` is unresolved"),
        ])


    def test_model_ref_in_raw_strings_and_block_comments_is_not_a_type(self):
        self.put("addons/acme/manifest.toml", 'depends = ["shop"]')
        self.put("addons/acme/src/lib.rs", """use erp_sdk::prelude::*;
const RAW: &str = r#"erp_sdk::model_ref!(pub Raw = "raw.model");"#;
/* erp_sdk::model_ref!(pub Block = "block.model");
   model_ref! { Nested = "nested.model" } */
#[extend(Raw)] pub struct RawExtra {}
#[extend(Block)] pub struct BlockExtra {}
#[extend(Nested)] pub struct NestedExtra {}
""")
        g = graph.build([self.addons])
        self.assertFalse({"raw.model", "block.model", "nested.model"} & set(g.models))
        self.assertEqual(sorted((ln, why) for _, ln, why in g.unparsed), [
            (5, "#[extend] target type `Raw` is unresolved"),
            (6, "#[extend] target type `Block` is unresolved"),
            (7, "#[extend] target type `Nested` is unresolved"),
        ])

class TomlTests(unittest.TestCase):
    def test_subset_reader_matches_tomllib_and_fails_loudly(self):
        doc = 'a = "x"\nn = [1, 2.5, true]\nt = { k = "v" }\n[[m]]\nname = "one"\n[m.s]\nz = 1\n'
        mini = graph._mini_toml(doc)
        self.assertEqual(mini, {"a": "x", "n": [1, 2.5, True], "t": {"k": "v"}, "m": [{"name": "one", "s": {"z": 1}}]})
        if graph._tomllib is None:
            self.skipTest("tomllib is not available on this Python (3.10): no reference reader to compare with")
        self.assertEqual(mini, graph._tomllib.loads(doc))
        for bad in ("d = 1979-05-27", "x = @", "x = [1"):
            with self.assertRaises(graph.TomlError):
                graph._mini_toml(bad)


class LexerTests(unittest.TestCase):
    def test_comments_and_strings(self):
        text = 'a // c {\nb "x}" /* y { */ c\'{\''
        clean, skel = graph.lex_rust(text)
        self.assertEqual((len(clean), len(skel)), (len(text), len(text)))
        self.assertNotIn("}", skel)
        self.assertIn('"x}"', clean)


if __name__ == "__main__":
    unittest.main()
