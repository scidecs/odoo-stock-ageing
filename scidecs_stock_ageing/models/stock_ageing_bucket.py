# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

OPEN_SEQUENCE = 1000000


class StockAgeingBucket(models.Model):
    _name = "stock.ageing.bucket"
    _description = "Stock Ageing Period"
    _order = "sequence, id"

    kind = fields.Selection(
        [("period", "Period"), ("open", "Older"), ("negative", "Negative stock")],
        default="period", required=True, readonly=True)
    days_to = fields.Integer(string="Up to (days)", help="Last day of the period. 30 means stock received up to 30 days ago.")
    days_from = fields.Integer(string="From (days)", readonly=True)
    name = fields.Char(string="Period", readonly=True)
    sequence = fields.Integer(readonly=True)

    @api.constrains("days_to", "kind")
    def _check_days(self):
        for rec in self.filtered(lambda r: r.kind == "period"):
            if not 0 < rec.days_to < OPEN_SEQUENCE:
                raise ValidationError(self.env._("The last day of an age period must be 1 or more."))
            if self.search_count([("kind", "=", "period"), ("days_to", "=", rec.days_to)]) > 1:
                raise ValidationError(self.env._("Two age periods cannot end on the same day (%s).", rec.days_to))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self._renumber()
        return records

    def write(self, vals):
        result = super().write(vals)
        if "days_to" in vals or "kind" in vals:
            self._renumber()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_fixed(self):
        if any(rec.kind != "period" for rec in self):
            raise UserError(self.env._("This period is needed for the oldest stock and for negative stock. Delete one of the others."))

    def unlink(self):
        result = super().unlink()
        self._renumber()
        return result

    @api.model
    def _renumber(self):
        """First day, name and order of every period follow from the last days."""
        start = 0
        for rec in self.search([("kind", "=", "period")], order="days_to"):
            vals = {"days_from": start, "sequence": rec.days_to, "name": "%s-%s days" % (start, rec.days_to)}
            super(StockAgeingBucket, rec).write(vals)
            start = rec.days_to + 1
        for rec in self.search([("kind", "!=", "period")]):
            if rec.kind == "open":
                vals = {"days_from": start, "sequence": OPEN_SEQUENCE, "name": "%s+ days" % max(start - 1, 0)}
            else:
                vals = {"days_from": 0, "sequence": OPEN_SEQUENCE + 1, "name": "Negative stock"}
            super(StockAgeingBucket, rec).write(vals)

    @api.model
    def _finder(self):
        """A function giving the period id for an age in days (``None``: negative stock)."""
        periods = [(rec.days_to, rec.id) for rec in self.search([("kind", "=", "period")])]
        last = self.search([("kind", "=", "open")], limit=1).id or None
        negative = self.search([("kind", "=", "negative")], limit=1).id or None

        def find(age):
            if age is None:
                return negative
            return next((bucket_id for days_to, bucket_id in periods if age <= days_to), last)
        return find
