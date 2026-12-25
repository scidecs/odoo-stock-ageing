# -*- coding: utf-8 -*-
import io
import zipfile
from datetime import timedelta
from unittest.mock import patch

from lxml import etree

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import AgeingCommon

SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def read_excel(content):
    """``{sheet name: rows of non-empty cells}``. Not every Odoo version installs a library that reads xlsx."""
    with zipfile.ZipFile(io.BytesIO(content)) as book:
        texts = ["".join(t.text or "" for t in item.iter(SHEET + "t")) for item in etree.fromstring(book.read("xl/sharedStrings.xml"))]
        sheets = {}
        for number, sheet in enumerate(etree.fromstring(book.read("xl/workbook.xml")).iter(SHEET + "sheet"), 1):
            rows = sheets[sheet.get("name")] = []
            for row in etree.fromstring(book.read("xl/worksheets/sheet%s.xml" % number)).iter(SHEET + "row"):
                rows.append([
                    texts[int(cell.findtext(SHEET + "v"))] if cell.get("t") == "s" else
                    "formula " + cell.findtext(SHEET + "f") if cell.find(SHEET + "f") is not None else float(cell.findtext(SHEET + "v"))
                    for cell in row if len(cell)])
    return sheets


@tagged("post_install", "-at_install")
class TestAgeing(AgeingCommon):

    def assertMatchesOdoo(self):
        """Quantity equals the quants, value equals the value Odoo shows on the quants."""
        quants = self.env["stock.quant"].search([
            ("company_id", "=", self.company.id), ("location_id.usage", "in", ("internal", "transit"))])
        lines = self.env["stock.ageing.line"].search([("company_id", "=", self.company.id)])
        self.assertAlmostEqual(sum(lines.mapped("quantity")), sum(quants.mapped("quantity")), 3)
        self.assertAlmostEqual(sum(lines.mapped("value")), sum(quants.mapped("value")), 1)
        products = self.env["stock.ageing.product"].search([("company_id", "=", self.company.id)])
        self.assertAlmostEqual(sum(products.mapped("quantity")), sum(quants.mapped("quantity")), 3)
        self.assertAlmostEqual(sum(products.mapped("value")), sum(quants.mapped("value")), 1)
        self.assertAlmostEqual(self.setup_record.report_quantity, self.setup_record.onhand_quantity, 3)

    def test_main_flow(self):
        product = self.product("Main")
        self.go(product, 10, self.vendor, self.stock, 400)
        self.go(product, 10, self.vendor, self.stock, 100)
        self.go(product, 10, self.vendor, self.stock, 10)
        self.go(product, 14, self.stock, self.customer, 30)
        self.go(product, 4, self.stock, self.shop, 2)
        self.refresh()
        self.assertEqual(self.ages(product, warehouse_id=self.warehouse.id), [(100, 2), (10, 10)])
        self.assertEqual(self.ages(product, warehouse_id=self.warehouse_2.id), [(100, 4)])
        self.assertEqual(self.lines(product).mapped("bucket_id.name"), ["91-180 days", "0-30 days"])
        record = self.summary(product)
        self.assertEqual((record.quantity, record.oldest_age, record.days_idle, record.status), (16, 100, 30, "moving"))
        self.assertEqual(record.average_age, round((100 * 6 + 10 * 10) / 16))
        self.assertEqual(record.demand, 14)
        self.assertAlmostEqual(record.days_cover, 16 / (14 / 90), 3)
        self.assertMatchesOdoo()
        self.assertFalse(self.setup_record.value_difference)
        self.assertFalse(self.setup_record.estimated_quantity)

    def test_status(self):
        never, slow, fresh, restocked, used = (self.product(n) for n in ("Never", "Slow", "Fresh", "Restocked", "Used"))
        self.go(never, 5, self.vendor, self.stock, 181)
        self.go(slow, 5, self.vendor, self.stock, 300)
        self.go(slow, 1, self.stock, self.customer, 90)
        self.go(fresh, 5, self.vendor, self.stock, 3)
        self.go(restocked, 5, self.vendor, self.stock, 400)
        self.go(restocked, 5, self.stock, self.customer, 390)
        self.go(restocked, 5, self.vendor, self.stock, 5)
        self.go(used, 5, self.vendor, self.stock, 400)
        self.go(used, 1, self.stock, self.production, 8)
        self.refresh()
        self.assertEqual([self.summary(p).status for p in (never, slow, fresh, restocked, used)],
                         ["dead", "slow", "moving", "moving", "moving"])
        self.assertEqual(self.summary(never).days_idle, 181)
        self.assertFalse(self.summary(never).has_cover)
        self.assertFalse(self.summary(never).last_out_date)
        self.assertEqual(self.lines(never).status, "dead")
        self.setup_record.write({"slow_days": 3, "dead_days": 8})
        self.env["stock.ageing.setup"]._refresh(self.company)       # a changed setting is enough
        self.assertEqual(self.summary(used).status, "dead")
        self.assertEqual(self.summary(fresh).status, "slow")

    def test_scrap_and_loss(self):
        product = self.product("Scrapped")
        self.go(product, 10, self.vendor, self.stock, 200)
        self.go(product, 3, self.stock, self.loss, 1)
        found = self.go(product, 2, self.loss, self.stock, 1)
        self.assertTrue(found)
        self.refresh()
        self.assertEqual(self.ages(product), [(200, 7), (1, 2)])
        self.assertEqual(self.summary(product).status, "dead")
        self.assertMatchesOdoo()

    def test_returns(self):
        product = self.product("Returned")
        self.go(product, 10, self.vendor, self.stock, 200)
        sale = self.go(product, 6, self.stock, self.customer, 50)
        self.go(product, 6, self.customer, self.stock, 5, origin=sale)
        receipt = self.go(product, 8, self.vendor, self.stock, 20)
        self.go(product, 8, self.stock, self.vendor, 4, origin=receipt)
        self.refresh()
        self.assertEqual(self.ages(product), [(200, 10)])
        self.assertFalse(self.summary(product).demand)
        self.assertMatchesOdoo()

    def test_negative_stock(self):
        product = self.product("Negative")
        self.go(product, 4, self.stock, self.customer, 5)
        self.go(product, 10, self.vendor, self.shop, 15)
        self.refresh()
        negative = self.lines(product).filtered(lambda line: line.quantity < 0)
        self.assertEqual((negative.quantity, negative.bucket_id.kind, bool(negative.date)), (-4, "negative", False))
        self.assertEqual(self.setup_record.negative_count, 1)
        self.assertEqual(self.summary(product).quantity, 6)
        self.assertMatchesOdoo()
        only = self.product("Only negative")
        self.go(only, 4, self.stock, self.customer, 5)
        self.refresh()
        self.assertEqual(self.summary(only).status, "negative")

    def test_lots(self):
        product = self.product("Lots", tracking="lot")
        old, new = self.lot(product, "OLD"), self.lot(product, "NEW")
        self.go(product, 5, self.vendor, self.stock, 150, lot=old)
        self.go(product, 5, self.vendor, self.stock, 20, lot=new)
        self.go(product, 2, self.stock, self.customer, 3, lot=new)
        self.refresh()
        self.assertEqual(self.ages(product, lot_id=old.id), [(150, 5)])
        self.assertEqual(self.ages(product, lot_id=new.id), [(20, 3)])
        self.assertMatchesOdoo()

    def test_lot_valuation(self):
        per_lot = "lot_valuated" in self.env["product.product"]._fields
        product = self.product("Lot cost", tracking="lot", **({"lot_valuated": True} if per_lot else {}))
        a, b = self.lot(product, "A"), self.lot(product, "B")
        if per_lot:
            self.go(product, 5, self.vendor, self.stock, 150, lot=a)
            self.go(product, 5, self.vendor, self.stock, 20, lot=b)
            b.with_company(self.company).standard_price = 30
            expected = (50, 150)
        else:       # Odoo 17 has no cost per lot: every lot has the average of the product
            self.go(product, 5, self.vendor, self.stock, 150, lot=a, price=10)
            self.go(product, 5, self.vendor, self.stock, 20, lot=b, price=30)
            expected = (100, 100)
        self.refresh()
        self.assertAlmostEqual(self.lines(product, lot_id=a.id).value, expected[0], 2)
        self.assertAlmostEqual(self.lines(product, lot_id=b.id).value, expected[1], 2)
        self.assertMatchesOdoo()

    def test_costing_methods(self):
        for method in ("standard", "average", "fifo"):
            categ = self.env["product.category"].create({"name": method})
            categ.with_company(self.company).property_cost_method = method
            product = self.product("Cost %s" % method, cost=10, categ_id=categ.id)
            self.go(product, 10, self.vendor, self.stock, 60, price=10)
            self.go(product, 10, self.vendor, self.stock, 30, price=20)
            self.go(product, 5, self.stock, self.customer, 10)
        self.refresh()
        self.assertMatchesOdoo()
        self.assertGreater(self.setup_record.report_value, 0)
        self.assertFalse(self.setup_record.value_difference)

    def test_consignment_has_no_value(self):
        product = self.product("Consigned")
        owner = self.env["res.partner"].create({"name": "Someone else"})
        self.go(product, 10, self.vendor, self.stock, 60, owner=owner)
        self.go(product, 5, self.vendor, self.stock, 20)
        self.refresh()
        line = self.lines(product, owner_id=owner.id)
        self.assertEqual((line.quantity, line.value, line.age_days), (10, 0, 60))
        self.assertMatchesOdoo()

    def test_stock_without_moves_is_estimated(self):
        product = self.product("Imported")
        self.env["stock.quant"].sudo().create({
            "product_id": product.id, "location_id": self.stock.id, "quantity": 7,
            "in_date": fields.Datetime.now() - timedelta(days=70)})
        self.refresh()
        line = self.lines(product)
        self.assertEqual((line.quantity, line.age_days, line.is_estimated), (7, 70, True))
        self.assertEqual(self.setup_record.estimated_quantity, 7)

    def test_other_units_and_services(self):
        dozen = self.env.ref("uom.product_uom_dozen")
        product = self.product("Dozens")
        move = self.go(product, 24, self.vendor, self.stock, 10)
        self.assertTrue(dozen and move)
        self.env["product.product"].create({"name": "Not stored", "type": "consu"})
        self.refresh()
        self.assertEqual(self.ages(product), [(10, 24)])

    def test_only_worked_out_when_needed(self):
        Setup = self.env["stock.ageing.setup"]
        product = self.product("Cached")
        self.go(product, 10, self.vendor, self.stock, 10)
        self.assertTrue(Setup._refresh(self.company))
        self.assertFalse(Setup._refresh(self.company))
        self.go(product, 1, self.stock, self.customer)
        self.assertTrue(Setup._refresh(self.company))
        self.assertEqual(self.summary(product).quantity, 9)
        self.setup_record.computed_at = fields.Datetime.now() - timedelta(hours=2)
        self.assertTrue(Setup._refresh(self.company))

    def test_periods(self):
        Bucket = self.env["stock.ageing.bucket"]
        names = lambda: Bucket.search([]).mapped("name")
        self.assertEqual(names(), ["0-30 days", "31-60 days", "61-90 days", "91-180 days", "181-365 days", "365+ days", "Negative stock"])
        Bucket.search([("days_to", "=", 60)]).unlink()
        Bucket.create({"days_to": 730})
        self.assertEqual(names(), ["0-30 days", "31-90 days", "91-180 days", "181-365 days", "366-730 days", "730+ days", "Negative stock"])
        find = Bucket._finder()
        name = lambda age: Bucket.browse(find(age)).name
        self.assertEqual([name(a) for a in (0, 30, 31, 730, 731, None)],
                         ["0-30 days", "0-30 days", "31-90 days", "366-730 days", "730+ days", "Negative stock"])
        for bad in ({"days_to": 0}, {"days_to": -5}, {"days_to": 90}):
            with self.assertRaises(ValidationError), self.env.cr.savepoint():
                Bucket.create(bad)
        with self.assertRaises(UserError), self.env.cr.savepoint():
            Bucket.search([("kind", "=", "open")]).unlink()

    def test_bad_settings(self):
        for bad in ({"slow_days": 0}, {"slow_days": 200}, {"dead_days": 90}, {"cover_days": 0},
                    {"summary_mode": "email"}):
            with self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.setup_record.write(bad)

    def test_empty_company(self):
        self.refresh()
        self.assertEqual(self.setup_record.product_count, 0)
        self.assertEqual(self.env["stock.ageing.line"].action_open()["res_model"], "stock.ageing.line")
        self.assertEqual(self.env["stock.ageing.product"].action_open()["res_model"], "stock.ageing.product")
        self.assertEqual(self.env["stock.ageing.setup"].action_open()["res_id"], self.setup_record.id)
        with self.assertRaises(UserError):
            self.env["stock.ageing.report"].create({}).action_pdf()

    def test_companies_are_separate(self):
        other = self.env["res.company"].create({"name": "Other Ageing Co"})
        self.env.user.company_ids = [(4, other.id)]
        product = self.product("Shared")
        self.go(product, 10, self.vendor, self.stock, 100)
        other_env = self.env(context=dict(self.env.context, allowed_company_ids=[other.id, self.company.id]))
        other_stock = other_env["stock.warehouse"].search([("company_id", "=", other.id)], limit=1).lot_stock_id
        product.with_company(other).standard_price = 99
        original = type(self).env
        type(self).env = other_env
        try:
            self.go(product.with_env(other_env), 3, self.vendor, other_stock, 10, company=other)
        finally:
            type(self).env = original
        self.env["stock.ageing.setup"]._refresh(self.company | other, force=True)
        Line = self.env["stock.ageing.line"].sudo()
        mine = Line.search([("product_id", "=", product.id), ("company_id", "=", self.company.id)])
        theirs = Line.search([("product_id", "=", product.id), ("company_id", "=", other.id)])
        self.assertEqual((mine.age_days, mine.quantity, mine.value), (100, 10, 100))
        self.assertEqual((theirs.age_days, theirs.quantity, theirs.value), (10, 3, 297))

    # ------------------------------------------------------------------ reports
    def _some_stock(self):
        product = self.product("=1+1 Bolt", cost=2.5)
        self.go(product, 10, self.vendor, self.stock, 200)
        self.go(product, 10, self.vendor, self.shop, 20)
        tracked = self.product("Tracked", tracking="lot")
        self.go(tracked, 4, self.vendor, self.stock, 45, lot=self.lot(tracked, "L-1"))
        self.refresh()
        return product

    def test_excel(self):
        self._some_stock()
        for group_by in ("product_id", "categ_id", "warehouse_id", "location_id", "lot_id"):
            wizard = self.env["stock.ageing.report"].create({"group_by": group_by})
            action = wizard.action_excel()
            self.assertIn("/web/content", action["url"])
            book = read_excel(wizard._build_excel())
            self.assertEqual(list(book), ["Value", "Quantity", "Movement", "Notes"])
            self.assertAlmostEqual(book["Quantity"][-1][-1], 24, 3)
            self.assertAlmostEqual(book["Value"][-1][-1], self.setup_record.report_value, 2)
        cells = [cell for row in book["Movement"] for cell in row if "Bolt" in str(cell)]
        self.assertEqual(cells, ["=1+1 Bolt"])        # text, not a formula

    def test_report_filters(self):
        product = self._some_stock()
        wizard = self.env["stock.ageing.report"].create({"warehouse_ids": [(6, 0, self.warehouse_2.ids)]})
        self.assertEqual(wizard._figures()["total"]["total_quantity"], 10)
        wizard = self.env["stock.ageing.report"].create({"categ_ids": [(6, 0, self.categ.ids)]})
        self.assertEqual(wizard._figures()["total"]["total_quantity"], 24)
        wizard = self.env["stock.ageing.report"].create({"status": "dead"})
        self.assertEqual(wizard._figures()["total"]["total_quantity"], self.summary(product).quantity)

    def test_pdf(self):
        self._some_stock()
        for group_by in ("product_id", "lot_id"):
            wizard = self.env["stock.ageing.report"].create({"group_by": group_by})
            self.assertEqual(wizard.action_pdf()["type"], "ir.actions.report")
            html = self.env["ir.actions.report"]._render_qweb_html(
                "scidecs_stock_ageing.report_ageing_document", wizard.ids)[0].decode()
            self.assertIn("181-365 days", html)
            self.assertIn("24.00", html)

    # ------------------------------------------------------------------ weekly summary
    def test_summary_is_off_by_default(self):
        self.assertEqual(self.setup_record.summary_mode, "off")
        with patch.object(type(self.setup_record), "_send_summary") as send:
            self.env["stock.ageing.setup"]._cron_weekly_summary()
        send.assert_not_called()

    def test_summary_todo(self):
        self.product("<b>Bold</b>")
        self._some_stock()
        manager = self.user("age_mgr", "stock.group_stock_manager")
        clerk = self.user("age_clerk", "stock.group_stock_user")
        self.setup_record.write({
            "summary_mode": "todo", "summary_user_ids": [(6, 0, (manager | clerk).ids)],
            "summary_weekday": str(self.setup_record._today().weekday())})
        Setup = self.env["stock.ageing.setup"]
        Setup._cron_weekly_summary()
        Setup._cron_weekly_summary()                       # once a day at most
        self.setup_record._send_summary()                  # replaces the open one
        find = lambda user: self.env["mail.activity"].sudo().search([
            ("res_model", "=", "stock.ageing.setup"), ("user_id", "=", user.id)])
        self.assertEqual((len(find(manager)), len(find(clerk))), (1, 1))
        self.assertIn("50.00", str(find(manager).note))
        self.assertIn("Bolt", str(find(clerk).note))
        self.assertNotIn(self.company.currency_id.symbol, str(find(clerk).note))

    def test_summary_email(self):
        product = self._some_stock()
        product.name = "<script>x</script>"
        manager = self.user("age_mail", "stock.group_stock_manager")
        self.setup_record.write({"summary_mode": "email", "summary_user_ids": [(6, 0, manager.ids)]})
        self.setup_record.action_send_summary()
        mail = self.env["mail.mail"].sudo().search([("subject", "ilike", "Weekly stock ageing")], limit=1, order="id desc")
        self.assertIn("age_mail@example.com", mail.email_to)
        self.assertNotIn("<script>", str(mail.body_html))
        self.assertIn("&lt;script&gt;", self.setup_record._summary_html(True))

    def test_summary_not_on_other_days(self):
        manager = self.user("age_day", "stock.group_stock_manager")
        self.setup_record.write({
            "summary_mode": "todo", "summary_user_ids": [(6, 0, manager.ids)],
            "summary_weekday": str((self.setup_record._today().weekday() + 1) % 7)})
        self.env["stock.ageing.setup"]._cron_weekly_summary()
        self.assertFalse(self.setup_record.summary_last_date)

    def test_usage_counts(self):
        self._some_stock()
        stats = self.env["stock.ageing.usage"]._stats()
        self.assertGreaterEqual(stats["products_in_report"], 2)
        self.assertNotIn("Bolt", str(stats))
