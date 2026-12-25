# -*- coding: utf-8 -*-
"""Small shims so one code base installs on Odoo 17, 18, 19 and 20."""
from odoo import models, release
from odoo.tools import float_is_zero

ODOO_MAJOR = int(str(release.version_info[0]).split("~")[-1].split(".")[0])

# Odoo 19+ ignores ``_sql_constraints``; ``models.Constraint`` does not exist on
# Odoo 17 and 18. Both forms yield the same PostgreSQL constraint name.
HAS_CONSTRAINT = hasattr(models, "Constraint")

# ``type='json'`` is a deprecated alias of ``jsonrpc`` since Odoo 19.
JSON_ROUTE = "jsonrpc" if ODOO_MAJOR >= 19 else "json"

# Decimal accuracy of quantities; renamed in Odoo 19.
QUANTITY_DIGITS = "Product Unit" if ODOO_MAJOR >= 19 else "Product Unit of Measure"


# Which products are kept in stock: a product type until Odoo 17, a checkbox since. ``t`` is product_template.
HAS_STORABLE = ODOO_MAJOR >= 18
STORABLE_SQL = "t.is_storable" if HAS_STORABLE else "t.type = 'product'"
STORABLE_VALUES = {"is_storable": True} if HAS_STORABLE else {"detailed_type": "product"}


def check_access(records, operation):
    """Raise AccessError when the user lacks this right on the model or the records."""
    if hasattr(records, "check_access"):
        records.check_access(operation)
    else:       # Odoo 17
        records.check_access_rights(operation)
        records.check_access_rule(operation)


def sql_constraints(namespace, *specs):
    """Declare ``(key, definition, message)`` constraints in a model body."""
    if HAS_CONSTRAINT:
        for key, definition, message in specs:
            namespace["_%s" % key] = models.Constraint(definition, message)
    else:
        namespace["_sql_constraints"] = [tuple(spec) for spec in specs]


def has_field(env, model, field):
    return field in env[model]._fields


# ---------------------------------------------------------------- valuation
# Odoo 17 and 18 keep the stock value in stock.valuation.layer. Odoo 19 removed that model: the value
# comes from the moves and from product.value. These helpers read the same figures Odoo uses for
# the "Value" of a stock.quant, so the report can be compared with Odoo's own screens.
HAS_LAYERS = ODOO_MAJOR < 19


def _per_unit(value, quantity, uom):
    # Odoo 19 added uom.is_zero(), Odoo 20 dropped uom.rounding.
    zero = uom.is_zero(quantity) if hasattr(uom, "is_zero") else float_is_zero(quantity, precision_rounding=uom.rounding)
    return 0.0 if zero else value / quantity


def _batch_values(products):
    """Odoo 19 and 20: total value per product from the costing methods behind ``product.total_value``.

    The field itself searches the stock locations again for every product, which takes most of the time on a
    large catalogue. A product missing from the answer is read from the field.
    """
    names = {
        "standard": ("_run_standard_batch", "_run_standard"),
        "average": ("_run_average_batch", "_run_avco"),
        "fifo": ("_run_fifo_batch", "_run_fifo"),
    }
    batch = 0 if ODOO_MAJOR == 19 else 1
    ids_by_method, values = {}, {}
    for product in products:
        if not product.lot_valuated:
            ids_by_method.setdefault(product.cost_method, []).append(product.id)
    for cost_method, ids in ids_by_method.items():
        run = getattr(products.browse(ids), names.get(cost_method, ("", ""))[batch] or "-", None)
        if run:
            values.update(run()[1])
    return values


def unit_values(env, company, product_ids):
    """``({product_id: unit value}, {lot_id: unit value}, lot-valuated product ids, Odoo's total)``."""
    env = env(context=dict(env.context, allowed_company_ids=[company.id], active_test=False), su=True)
    products = env["product.product"].browse(product_ids).with_company(company)
    by_lot = products.filtered("lot_valuated") if has_field(env, "product.product", "lot_valuated") else products.browse()   # since 18
    by_product, by_lot_id, total = {}, {}, 0.0
    valued = products if HAS_LAYERS else products._with_valuation_context()
    batch_values = {} if HAS_LAYERS else _batch_values(valued)
    for product, in_valuation in zip(products, valued):
        quantity = product.quantity_svl if HAS_LAYERS else in_valuation.qty_available
        if HAS_LAYERS:
            value = product.value_svl
        elif product.id in batch_values:
            value = batch_values[product.id]
        else:
            value = product.total_value
        by_product[product.id] = _per_unit(value, quantity, product.uom_id)
        total += value
    if by_lot:
        lots = env["stock.lot"].with_company(company).search([("product_id", "in", by_lot.ids)])
        for lot in lots:
            if HAS_LAYERS:
                value, quantity = lot.value_svl, lot.quantity_svl
            else:
                value = lot.total_value
                quantity = lot.with_context(owners=[False, company.partner_id.id]).product_qty
            by_lot_id[lot.id] = _per_unit(value, quantity, lot.product_id.uom_id)
    if HAS_LAYERS:
        # Everything Odoo carries in its valuation, also for products with no quantity left.
        env.cr.execute("SELECT COALESCE(SUM(value), 0) FROM stock_valuation_layer WHERE company_id = %s", [company.id])
        total = float(env.cr.fetchone()[0])
    return by_product, by_lot_id, set(by_lot.ids), total


def valuation_marker(env, company):
    """Changes when a cost is changed, so that a stored report is worked out again."""
    table = "stock_valuation_layer" if HAS_LAYERS else "product_value"
    env.cr.execute("SELECT COUNT(*), MAX(id) FROM %s WHERE company_id = %%s" % table, [company.id])
    return env.cr.fetchone()
