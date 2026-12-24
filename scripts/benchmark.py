"""Time the report on generated data. Use a throw-away database only: it writes products and moves.

    odoo-bin shell -c <conf> -d <test database> --no-http < scripts/benchmark.py

10,000 products and 200,000 done moves (receipts, transfers, deliveries) spread over 400 days, copied in SQL from one real
product and one real move so that generating them takes seconds. Nothing is committed.
"""
import time

PRODUCTS, MOVES = 10000, 20
company = env.company
warehouse = env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
stock = warehouse.lot_stock_id
shop = env["stock.location"].create({"name": "Bench shop", "location_id": stock.id, "usage": "internal"})
vendor, customer = env.ref("stock.stock_location_suppliers"), env.ref("stock.stock_location_customers")
product = env["product.product"].create({"name": "Bench", "is_storable": True, "standard_price": 10})
M, L = env["stock.move"], env["stock.move.line"]
uom = lambda model, old: old if old in model._fields else "uom_id"
vals = {"product_id": product.id, uom(M, "product_uom"): product.uom_id.id, "product_uom_qty": 1,
        "location_id": vendor.id, "location_dest_id": stock.id, "company_id": company.id}
if "name" in M._fields:
    vals["name"] = "Bench"
move = M.create(vals)
move._action_confirm(merge=False)
move.move_line_ids.unlink()
line = L.create({"move_id": move.id, "product_id": product.id, uom(L, "product_uom_id"): product.uom_id.id, "quantity": 1,
                 "location_id": vendor.id, "location_dest_id": stock.id, "company_id": company.id})
move.picked = True
move._action_done()
quant = env["stock.quant"].search([("product_id", "=", product.id), ("location_id", "=", stock.id)])
env.flush_all()
cr = env.cr


def copy(table, source_id, series, **override):
    """INSERT one row per element of ``series`` (n), copying all other columns of the source row."""
    cr.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s AND table_schema = 'public'", [table])
    columns = [c for c, in cr.fetchall() if c != "id" or "id" in override]
    values = ", ".join(override.get(c, 's."%s"' % c) for c in columns).replace("%", "%%")
    cr.execute('INSERT INTO %s (%s) SELECT %s FROM %s s, %s WHERE s.id = %%s' % (
        table, ", ".join('"%s"' % c for c in columns), values, table, series), [source_id])


started = time.time()
BASE = 50000000
one = "generate_series(1, %d) n" % PRODUCTS
copy("product_template", product.product_tmpl_id.id, one, id="%d + n" % BASE)
copy("product_product", product.id, one, id="%d + n" % BASE, product_tmpl_id="%d + n" % BASE)
# Move i of a product: 1 receipt of 20, 2 transfer of 8 to the shop, 3 delivery of 5 from stock, 0 delivery of 3 from the shop.
many = "generate_series(1, %d) n, generate_series(1, %d) i" % (PRODUCTS, MOVES)
key = "%d + (n - 1) * %d + i" % (BASE, MOVES)
src = "CASE i %% 4 WHEN 1 THEN %d WHEN 0 THEN %d ELSE %d END" % (vendor.id, shop.id, stock.id)
dst = "CASE i %% 4 WHEN 1 THEN %d WHEN 2 THEN %d ELSE %d END" % (stock.id, shop.id, customer.id)
qty = "CASE i % 4 WHEN 1 THEN 20 WHEN 2 THEN 8 WHEN 3 THEN 5 ELSE 3 END"
date = "now() at time zone 'UTC' - ((%d - i) * 20 + n %% 20) * interval '1 day'" % MOVES
copy("stock_move", move.id, many, id=key, product_id="%d + n" % BASE, date=date, location_id=src, location_dest_id=dst,
     quantity=qty, product_uom_qty=qty)
copy("stock_move_line", line.id, many, id=key, move_id=key, product_id="%d + n" % BASE, date=date, location_id=src,
     location_dest_id=dst, quantity=qty, quantity_product_uom=qty)
rounds = MOVES // 4
copy("stock_quant", quant.id, one, product_id="%d + n" % BASE, quantity=str(rounds * (20 - 8 - 5)))
copy("stock_quant", quant.id, one, product_id="%d + n" % BASE, location_id=str(shop.id), quantity=str(rounds * (8 - 3)))
for table in ("product_template", "product_product", "stock_move", "stock_move_line", "stock_quant"):
    cr.execute("ANALYZE " + table)
env.invalidate_all()
cr.execute("SELECT count(*) FROM stock_move WHERE state = 'done'")
print("BENCH generated %s moves in %.1f s" % (cr.fetchone()[0], time.time() - started))

setup = env["stock.ageing.setup"]
started = time.time()
setup._refresh(company, force=True)
print("BENCH full calculation %.1f s" % (time.time() - started))
started = time.time()
assert not setup._refresh(company)
print("BENCH opening an up-to-date report %.3f s" % (time.time() - started))
started = time.time()
env["stock.ageing.line"]._read_group([("company_id", "=", company.id)], ["categ_id", "bucket_id"], ["quantity:sum", "value:sum"])
print("BENCH pivot query %.3f s" % (time.time() - started))
record = setup._for_company(company)
cr.execute("SELECT count(*) FROM stock_ageing_line")
print("BENCH products %s, lines %s, quantity %s = %s, value %s, difference %s, estimated %s" % (
    record.product_count, cr.fetchone()[0], record.report_quantity, record.onhand_quantity, record.report_value,
    record.value_difference, record.estimated_quantity))
env.cr.rollback()
