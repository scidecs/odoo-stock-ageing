# -*- coding: utf-8 -*-
from odoo import api, fields, models

from .compat import QUANTITY_DIGITS, check_access

STATUS = [
    ("moving", "Moving"),
    ("slow", "Slow moving"),
    ("dead", "Dead stock"),
    ("negative", "Negative stock"),
]


class StockAgeingLine(models.Model):
    """One received date of one product, lot and location. Written only by ``stock.ageing.setup._refresh``."""
    _name = "stock.ageing.line"
    _description = "Stock Ageing"
    _order = "date, id"
    _rec_name = "product_id"
    _log_access = False

    company_id = fields.Many2one("res.company", string="Company", required=True, readonly=True, index=True, ondelete="cascade")
    currency_id = fields.Many2one(related="company_id.currency_id")
    product_id = fields.Many2one("product.product", string="Product", required=True, readonly=True, index=True, ondelete="cascade")
    categ_id = fields.Many2one("product.category", string="Product Category", readonly=True, ondelete="set null")
    uom_id = fields.Many2one("uom.uom", string="Unit", readonly=True, ondelete="cascade")
    warehouse_id = fields.Many2one("stock.warehouse", string="Warehouse", readonly=True, ondelete="cascade",
                                   help="Empty for goods in transit between two of your warehouses.")
    location_id = fields.Many2one("stock.location", string="Location", readonly=True, ondelete="cascade")
    lot_id = fields.Many2one("stock.lot", string="Lot/Serial Number", readonly=True, ondelete="cascade")
    owner_id = fields.Many2one("res.partner", string="Owner", readonly=True, ondelete="cascade",
                               help="Goods kept for someone else. They count in the quantity and have no value for you.")
    date = fields.Date(string="Received On", readonly=True,
                       help="Date the goods first came into the company. Internal transfers do not change it.")
    age_days = fields.Integer(string="Age (days)", readonly=True, aggregator="max")
    bucket_id = fields.Many2one("stock.ageing.bucket", string="Age Period", readonly=True, ondelete="set null")
    quantity = fields.Float(string="Quantity", digits=QUANTITY_DIGITS, readonly=True)
    value = fields.Monetary(string="Value", readonly=True, groups="stock.group_stock_manager",
                            help="Quantity x the average unit value Odoo holds for this product (or lot) today.")
    is_estimated = fields.Boolean(string="Date Estimated", readonly=True,
                                  help="The stock moves do not explain this quantity, so the age is the best date Odoo knows.")
    status = fields.Selection(STATUS, string="Status", readonly=True)

    @api.model
    def action_open(self):
        check_access(self, "read")
        self.env["stock.ageing.setup"]._refresh(self.env.companies)
        return self.env["ir.actions.act_window"]._for_xml_id("scidecs_stock_ageing.action_stock_ageing_line")

    def action_recalculate(self):
        return self.env["stock.ageing.setup"]._recalculate_and_reload()


class StockAgeingExport(models.AbstractModel):
    _name = "stock.ageing.export"
    _description = "Stock Ageing: figures for the Excel and PDF reports"

    GROUPS = ("product_id", "categ_id", "warehouse_id", "location_id", "lot_id")

    @api.model
    def _figures(self, company, group_by, status=False, warehouses=None, categories=None):
        """Ageing of one company as plain data. Reads with the rights of the current user."""
        assert group_by in self.GROUPS
        Line = self.env["stock.ageing.line"]
        with_value = self.env.user.has_group("stock.group_stock_manager")
        domain = [("company_id", "=", company.id)]
        if status == "idle":
            domain.append(("status", "in", ("slow", "dead")))
        elif status:
            domain.append(("status", "=", status))
        if warehouses:
            domain.append(("warehouse_id", "in", warehouses.ids))
        if categories:
            domain.append(("categ_id", "child_of", categories.ids))
        buckets = self.env["stock.ageing.bucket"].search([])
        aggregates = ["quantity:sum"] + (["value:sum"] if with_value else [])
        rows, extra = {}, ["product_id"] if group_by == "lot_id" else []
        for group in Line._read_group(domain, [group_by] + extra + ["bucket_id"], aggregates):
            record, bucket = group[0], group[1 + len(extra)]
            product = group[1] if extra else (record if group_by == "product_id" else None)
            sums = group[2 + len(extra):]
            key = (record.id, product.id if product else 0)
            row = rows.get(key)
            if row is None:
                name = record.display_name if record else (
                    self.env._("In transit") if group_by == "warehouse_id" else self.env._("No lot") if group_by == "lot_id" else self.env._("None"))
                row = rows[key] = {
                    "name": name, "product": product.display_name if extra else "",
                    "unit": product.uom_id.display_name if product else "",
                    "quantity": dict.fromkeys(buckets.ids, 0.0), "value": dict.fromkeys(buckets.ids, 0.0)}
            if bucket.id in row["quantity"]:
                row["quantity"][bucket.id] += sums[0]
                row["value"][bucket.id] += sums[1] if with_value else 0.0
        rows = list(rows.values())
        for row in rows:
            row["total_quantity"] = sum(row["quantity"].values())
            row["total_value"] = sum(row["value"].values())
        rows.sort(key=lambda r: (-r["total_value"], r["product"], r["name"]) if with_value else (0, r["product"], r["name"]))
        if not any(row["quantity"][b.id] for row in rows for b in buckets.filtered(lambda b: b.kind == "negative")):
            buckets = buckets.filtered(lambda b: b.kind != "negative")
        total = {
            "quantity": {b.id: sum(r["quantity"][b.id] for r in rows) for b in buckets},
            "value": {b.id: sum(r["value"][b.id] for r in rows) for b in buckets},
            "total_quantity": sum(r["total_quantity"] for r in rows),
            "total_value": sum(r["total_value"] for r in rows),
        }
        return {"buckets": buckets, "rows": rows, "total": total, "with_value": with_value, "domain": domain}
