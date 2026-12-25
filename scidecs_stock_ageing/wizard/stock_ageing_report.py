# -*- coding: utf-8 -*-
import base64
import io

from odoo import fields, models
from odoo.exceptions import UserError


class StockAgeingReport(models.TransientModel):
    _name = "stock.ageing.report"
    _description = "Stock Ageing: Excel and PDF"

    company_id = fields.Many2one("res.company", string="Company", required=True, default=lambda self: self.env.company,
                                 domain="[('id', 'in', allowed_company_ids)]")
    group_by = fields.Selection([
        ("product_id", "Product"), ("categ_id", "Product category"), ("warehouse_id", "Warehouse"),
        ("location_id", "Location"), ("lot_id", "Lot / serial number")], string="One Line Per", default="product_id", required=True)
    status = fields.Selection([
        ("all", "All stock"), ("idle", "Slow moving and dead stock"), ("dead", "Dead stock only")],
        string="Include", default="all", required=True)
    warehouse_ids = fields.Many2many("stock.warehouse", string="Warehouses", domain="[('company_id', '=', company_id)]",
                                     help="Leave empty for all.")
    categ_ids = fields.Many2many("product.category", string="Product Categories", help="Leave empty for all.")
    file_data = fields.Binary(readonly=True, attachment=False)
    file_name = fields.Char(readonly=True)

    def _figures(self):
        self.ensure_one()
        if self.company_id not in self.env.companies:
            raise UserError(self.env._("Switch to %s first.", self.company_id.name))
        self.env["stock.ageing.setup"]._refresh(self.company_id)
        figures = self.env["stock.ageing.export"]._figures(
            self.company_id, self.group_by, status=False if self.status == "all" else self.status,
            warehouses=self.warehouse_ids, categories=self.categ_ids)
        if not figures["rows"]:
            raise UserError(self.env._("There is no stock to show for this choice."))
        return figures

    def _setup(self):
        return self.env["stock.ageing.setup"].search([("company_id", "=", self.company_id.id)], limit=1)

    def _label(self, field):
        return dict(self._fields[field]._description_selection(self.env))[self[field]]

    def _notes(self):
        setup = self._setup()
        return [
            self.env._("Age counts from the day the goods came into the company, first in first out. Internal transfers do not change it; "
              "a customer return gets its old date back."),
            self.env._("Value is the quantity x the average unit value Odoo holds for the product or lot today."),
            self.env._("Slow moving: %(slow)s days without a sale or use in production. Dead stock: %(dead)s days.",
              slow=setup.slow_days, dead=setup.dead_days),
        ]

    def _as_of(self):
        return fields.Datetime.context_timestamp(self, self._setup().computed_at).strftime("%Y-%m-%d %H:%M")

    def action_pdf(self):
        self._figures()
        return self.env.ref("scidecs_stock_ageing.report_stock_ageing").report_action(self, config=False)

    def action_excel(self):
        self.write({
            "file_data": base64.b64encode(self._build_excel()).decode(),      # text: Odoo 20 refuses bytes here
            "file_name": "stock-ageing-%s.xlsx" % self._setup()._today(),
        })
        return {
            "type": "ir.actions.act_url",
            "url": "/web/content?model=%s&id=%s&field=file_data&filename_field=file_name&download=true" % (self._name, self.id),
            "target": "self",
        }

    def _build_excel(self):
        import xlsxwriter
        figures = self._figures()
        stream = io.BytesIO()
        book = xlsxwriter.Workbook(stream, {"in_memory": True})
        title = book.add_format({"bold": True, "font_size": 14})
        head = book.add_format({"bold": True, "bg_color": "#E5E2FF", "border": 1, "text_wrap": True, "valign": "top"})
        number = book.add_format({"num_format": "#,##0.00"})
        total = book.add_format({"num_format": "#,##0.00", "bold": True, "top": 1})
        bold = book.add_format({"bold": True, "top": 1})
        whole = book.add_format({"num_format": "0"})
        day = book.add_format({"num_format": "yyyy-mm-dd"})
        buckets, by_lot = figures["buckets"], self.group_by == "lot_id"

        def matrix(name, kind, heading):
            sheet = book.add_worksheet(name)
            sheet.write_string(0, 0, heading, title)
            sheet.write_string(1, 0, "%s, %s, %s" % (self.company_id.name, self._label("status"), self._as_of()))
            labels = [self._label("group_by")] + ([self.env._("Product")] if by_lot else [])
            if self.group_by in ("product_id", "lot_id"):
                labels.append(self.env._("Unit"))
            first = len(labels)
            for col, label in enumerate(labels + [b.name for b in buckets] + [self.env._("Total")]):
                sheet.write_string(3, col, label, head)
            for r, row in enumerate(figures["rows"], start=4):
                texts = [row["name"]] + ([row["product"]] if by_lot else []) + ([row["unit"]] if first > 1 else [])
                for col, text in enumerate(texts):
                    sheet.write_string(r, col, text or "")      # never as a formula
                for col, bucket in enumerate(buckets, start=first):
                    sheet.write_number(r, col, row[kind][bucket.id], number)
                sheet.write_number(r, first + len(buckets), row["total_" + kind], number)
            last = 4 + len(figures["rows"])
            sheet.write_string(last, 0, self.env._("Total"), bold)
            for col, bucket in enumerate(buckets, start=first):
                sheet.write_number(last, col, figures["total"][kind][bucket.id], total)
            sheet.write_number(last, first + len(buckets), figures["total"]["total_" + kind], total)
            sheet.set_column(0, 0, 42)
            sheet.set_column(1, max(first - 1, 1), 28 if by_lot else 12)
            sheet.set_column(first, first + len(buckets), 14)
            sheet.freeze_panes(4, 1)

        if figures["with_value"]:
            matrix(self.env._("Value"), "value", self.env._("Stock ageing, value in %s", self.company_id.currency_id.name))
        matrix(self.env._("Quantity"), "quantity", self.env._("Stock ageing, quantity"))

        # Movement is a fact of the product in the whole company, so this sheet does not follow the warehouse filter.
        sheet = book.add_worksheet(self.env._("Movement"))
        columns = [self.env._("Product"), self.env._("Unit"), self.env._("Status"), self.env._("On hand")] + ([self.env._("Value")] if figures["with_value"] else []) + [
            self.env._("Oldest stock (days)"), self.env._("Average age (days)"), self.env._("Last sold or used"), self.env._("Days without movement"),
            self.env._("Sold or used"), self.env._("Days of cover")]
        sheet.write_string(0, 0, self.env._("Slow and dead stock, all warehouses"), title)
        for col, label in enumerate(columns):
            sheet.write_string(2, col, label, head)
        domain = [leaf for leaf in figures["domain"] if leaf[0] != "warehouse_id"]
        products = self.env["stock.ageing.product"].search(domain)
        states = dict(products._fields["status"]._description_selection(self.env))
        for r, rec in enumerate(products, start=3):
            cells = [rec.product_id.display_name, rec.uom_id.display_name, states.get(rec.status, "")]
            for col, text in enumerate(cells):
                sheet.write_string(r, col, text or "")
            col = 3
            for amount in [rec.quantity] + ([rec.value] if figures["with_value"] else []):
                sheet.write_number(r, col, amount, number)
                col += 1
            sheet.write_number(r, col, rec.oldest_age, whole)
            sheet.write_number(r, col + 1, rec.average_age, whole)
            if rec.last_out_date:
                sheet.write_datetime(r, col + 2, fields.Datetime.to_datetime(rec.last_out_date), day)
            sheet.write_number(r, col + 3, rec.days_idle, whole)
            sheet.write_number(r, col + 4, rec.demand, number)
            if rec.has_cover:
                sheet.write_number(r, col + 5, rec.days_cover, number)
        sheet.set_column(0, 0, 42)
        sheet.set_column(1, len(columns), 14)
        sheet.freeze_panes(3, 1)

        sheet = book.add_worksheet(self.env._("Notes"))
        sheet.set_column(0, 0, 130)
        for r, note in enumerate(self._notes()):
            sheet.write_string(r, 0, note)
        book.close()
        return stream.getvalue()
