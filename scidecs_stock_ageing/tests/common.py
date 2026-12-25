# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, new_test_user

from odoo.addons.scidecs_stock_ageing.models.compat import STORABLE_VALUES


class AgeingCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, no_reset_password=True))
        cls.company = cls.env["res.company"].create({"name": "Ageing Test Co"})
        cls.env.user.write({"company_ids": [(4, cls.company.id)], "company_id": cls.company.id})
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=[cls.company.id]))
        cls.warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.stock = cls.warehouse.lot_stock_id
        cls.warehouse_2 = cls.env["stock.warehouse"].create({
            "name": "Second", "code": "SEC", "company_id": cls.company.id})
        cls.shop = cls.warehouse_2.lot_stock_id
        cls.vendor = cls.env.ref("stock.stock_location_suppliers")
        cls.customer = cls.env.ref("stock.stock_location_customers")
        Location = cls.env["stock.location"]
        cls.loss = Location.search([("usage", "=", "inventory"), ("company_id", "=", cls.company.id)], limit=1)
        cls.production = Location.search([("usage", "=", "production"), ("company_id", "=", cls.company.id)], limit=1)
        cls.categ = cls.env["product.category"].create({"name": "Ageing goods"})
        cls.categ.with_company(cls.company).property_cost_method = "average"
        cls.setup_record = cls.env["stock.ageing.setup"]._for_company(cls.company)

    @classmethod
    def product(cls, name, cost=10.0, **values):
        return cls.env["product.product"].create(dict({
            "name": name, "categ_id": cls.categ.id, "standard_price": cost, **STORABLE_VALUES}, **values))

    @classmethod
    def lot(cls, product, name):
        return cls.env["stock.lot"].create({"name": name, "product_id": product.id, "company_id": cls.company.id})

    @classmethod
    def go(cls, product, quantity, source, dest, days=0, lot=None, owner=None, origin=None, company=None, price=None):
        """A done move ``days`` ago."""
        Move = cls.env["stock.move"]
        company = company or cls.company
        uom_field = "uom_id" if "uom_id" in Move._fields and "product_uom" not in Move._fields else "product_uom"
        values = {
            "product_id": product.id, uom_field: product.uom_id.id, "product_uom_qty": quantity,
            "location_id": source.id, "location_dest_id": dest.id, "company_id": company.id,
            "origin_returned_move_id": origin.id if origin else False}
        if "name" in Move._fields:
            values["name"] = product.name
        if price is not None and "price_unit" in Move._fields:
            values["price_unit"] = price
        move = Move.create(values)
        move._action_confirm(merge=False)
        move.move_line_ids.unlink()
        Line = cls.env["stock.move.line"]
        line_uom = "product_uom_id" if "product_uom_id" in Line._fields else "uom_id"
        Line.create({
            "move_id": move.id, "product_id": product.id, line_uom: product.uom_id.id, "quantity": quantity,
            "location_id": source.id, "location_dest_id": dest.id, "company_id": company.id,
            "lot_id": lot.id if lot else False, "owner_id": owner.id if owner else False})
        move.picked = True
        move._action_done()
        assert move.state == "done", move.state
        if days:
            move.date = fields.Datetime.now() - timedelta(days=days)
        return move

    def refresh(self):
        self.env["stock.ageing.setup"]._refresh(self.company, force=True)

    def lines(self, product, **domain):
        return self.env["stock.ageing.line"].search(
            [("product_id", "=", product.id)] + [(k, "=", v) for k, v in domain.items()], order="age_days desc, id")

    def ages(self, product, **domain):
        return [(line.age_days, line.quantity) for line in self.lines(product, **domain)]

    def summary(self, product):
        return self.env["stock.ageing.product"].search([("product_id", "=", product.id)])

    @classmethod
    def user(cls, login, groups):
        return new_test_user(cls.env, login=login, groups=groups, company_id=cls.company.id,
                             company_ids=[(6, 0, cls.company.ids)], email="%s@example.com" % login)
