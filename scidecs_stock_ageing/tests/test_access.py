# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import AgeingCommon


@tagged("post_install", "-at_install")
class TestAccess(AgeingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.clerk = cls.user("ageing_clerk", "stock.group_stock_user")
        cls.manager = cls.user("ageing_manager", "stock.group_stock_manager")
        cls.outsider = cls.user("ageing_outsider", "base.group_user")
        cls.item = cls.product("Seen by clerks")
        cls.go(cls.item, 10, cls.vendor, cls.stock, 200)

    def as_user(self, user):
        return self.env(user=user, context={"allowed_company_ids": self.company.ids})

    def run_menu(self, user, xmlid):
        action = self.as_user(user)["ir.actions.server"].browse(self.env.ref("scidecs_stock_ageing." + xmlid).id)
        return action.with_env(self.as_user(user)).run()

    def test_clerk_sees_quantity_not_value(self):
        for xmlid, model in (("action_open_ageing", "stock.ageing.line"), ("action_open_product", "stock.ageing.product")):
            self.assertEqual(self.run_menu(self.clerk, xmlid)["res_model"], model)
            records = self.as_user(self.clerk)[model].search([("product_id", "=", self.item.id)])
            self.assertEqual(records.quantity, 10)
            with self.assertRaises(AccessError):
                records.read(["value"])
            self.assertNotIn("value", records.fields_get())
            views = records.get_views([(False, "list"), (False, "search")] + ([(False, "pivot")] if "line" in model else []))
            for view in views["views"].values():
                self.assertNotIn('name="value"', view["arch"])

    def test_clerk_export_has_no_value(self):
        wizard = self.as_user(self.clerk)["stock.ageing.report"].create({})
        wizard.action_excel()
        figures = wizard._figures()
        self.assertFalse(figures["with_value"])
        self.assertEqual(figures["total"]["total_quantity"], 10)
        self.assertFalse(figures["total"]["total_value"])
        html = self.as_user(self.clerk)["ir.actions.report"]._render_qweb_html(
            "scidecs_stock_ageing.report_ageing_document", wizard.ids)[0].decode()
        self.assertNotIn("Value in", html)

    def test_clerk_cannot_change_anything(self):
        env = self.as_user(self.clerk)
        env["stock.ageing.setup"].action_open()
        setup = env["stock.ageing.setup"].browse(self.setup_record.id)
        for call in (lambda: setup.write({"slow_days": 5}), setup.action_send_summary,
                     lambda: env["stock.ageing.bucket"].create({"days_to": 7}),
                     lambda: env["stock.ageing.line"].search([], limit=1).unlink(),
                     lambda: env["stock.ageing.product"].search([], limit=1).write({"quantity": 1})):
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                call()

    def test_manager(self):
        self.run_menu(self.manager, "action_open_setup")
        env = self.as_user(self.manager)
        env["stock.ageing.setup"].browse(self.setup_record.id).write({"dead_days": 200})
        env["stock.ageing.bucket"].create({"days_to": 7})
        self.run_menu(self.manager, "action_open_ageing")
        line = env["stock.ageing.line"].search([("product_id", "=", self.item.id)])
        self.assertEqual((line.value, line.quantity), (100, 10))
        with self.assertRaises(AccessError):
            line.write({"quantity": 1})

    @mute_logger("odoo.addons.base.models.ir_actions", "odoo.addons.base.models.ir_access")
    def test_outsider(self):
        env = self.as_user(self.outsider)
        for model in ("stock.ageing.line", "stock.ageing.product", "stock.ageing.setup"):
            with self.assertRaises(AccessError):
                env[model].action_open()
            with self.assertRaises(AccessError):
                env[model].search([])
        with self.assertRaises(AccessError):
            self.run_menu(self.outsider, "action_open_ageing")

    def test_other_company_is_hidden(self):
        other = self.env["res.company"].create({"name": "Hidden Co"})
        self.env["stock.ageing.setup"]._refresh(self.company, force=True)
        user = self.user("ageing_other", "stock.group_stock_manager")
        user.write({"company_ids": [(6, 0, other.ids)], "company_id": other.id})
        env = self.env(user=user, context={"allowed_company_ids": other.ids})
        self.assertFalse(env["stock.ageing.line"].search([]))
        self.assertFalse(env["stock.ageing.product"].search([]))
        env["stock.ageing.setup"].action_open()
        self.assertEqual(env["stock.ageing.setup"].search([]).company_id, other)
        with self.assertRaises(UserError):      # AccessError is one too
            wizard = env["stock.ageing.report"].create({"company_id": self.company.id})
            wizard._figures()

    def test_summary_recipient_must_have_access(self):
        with self.assertRaises(UserError):
            self.setup_record.write({"summary_mode": "todo", "summary_user_ids": [(6, 0, self.outsider.ids)]})
