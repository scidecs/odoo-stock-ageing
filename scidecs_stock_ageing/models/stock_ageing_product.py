# -*- coding: utf-8 -*-
from odoo import _
from odoo import api, fields, models

from .compat import QUANTITY_DIGITS, check_access
from .stock_ageing_line import STATUS


class StockAgeingProduct(models.Model):
    """One product of one company. Written only by ``stock.ageing.setup._refresh``."""
    _name = "stock.ageing.product"
    _description = "Slow and Dead Stock"
    _order = "days_idle desc, id"
    _rec_name = "product_id"
    _log_access = False

    company_id = fields.Many2one("res.company", string="Company", required=True, readonly=True, index=True, ondelete="cascade")
    currency_id = fields.Many2one(related="company_id.currency_id")
    product_id = fields.Many2one("product.product", string="Product", required=True, readonly=True, index=True, ondelete="cascade")
    categ_id = fields.Many2one("product.category", string="Product Category", readonly=True, ondelete="set null")
    uom_id = fields.Many2one("uom.uom", string="Unit", readonly=True, ondelete="cascade")
    status = fields.Selection(STATUS, string="Status", readonly=True)
    quantity = fields.Float(string="On Hand", digits=QUANTITY_DIGITS, readonly=True)
    value = fields.Monetary(string="Value", readonly=True, groups="stock.group_stock_manager")
    oldest_age = fields.Integer(string="Oldest (days)", readonly=True, group_operator="max")
    average_age = fields.Integer(string="Avg. Age (days)", readonly=True, group_operator="avg",
                                 help="Average age of the quantity on hand.")
    last_out_date = fields.Date(string="Last Sale or Use", readonly=True,
                                help="Last delivery to a customer or use in production. Scrap, losses, transfers and vendor returns do not count.")
    days_idle = fields.Integer(string="Days Idle", readonly=True, group_operator="max",
                               help="Days since the last sale or use, but never more than the age of the oldest stock on hand. "
                                    "A product never sold counts from its oldest stock.")
    demand = fields.Float(string="Sold or Used", digits=QUANTITY_DIGITS, readonly=True,
                          help="Quantity delivered to customers or used in production, less returns, in the days set in Settings.")
    has_cover = fields.Boolean(readonly=True)
    days_cover = fields.Float(string="Days of Cover", digits=(16, 1), readonly=True, group_operator=None,
                              help="How long the stock lasts if it keeps leaving at the same pace. Empty when nothing was sold or used.")

    @api.model
    def action_open(self):
        check_access(self, "read")
        self.env["stock.ageing.setup"]._refresh(self.env.companies)
        return self.env["ir.actions.act_window"]._for_xml_id("scidecs_stock_ageing.action_stock_ageing_product")

    def action_recalculate(self):
        return self.env["stock.ageing.setup"]._recalculate_and_reload()

    def action_view_lines(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Age of %s", self.product_id.display_name),
            "res_model": "stock.ageing.line",
            "view_mode": "tree,pivot",
            "domain": [("product_id", "=", self.product_id.id), ("company_id", "=", self.company_id.id)],
        }
