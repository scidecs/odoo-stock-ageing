# Stock Ageing & Dead Stock

See how old your stock is and what is not selling. Free, LGPL-3, for Odoo 17, 18, 19 and 20, Community and Enterprise.
Published by [Scidecs](https://www.scidecs.com).

## What it does

- **Stock Ageing**: quantity and value by age period (0-30, 31-60, 61-90, 91-180, 181-365, 365+ days, all editable), by
  product, category, warehouse, location, lot and company, as a pivot, list or chart.
- **Slow & Dead Stock**: days since each product was last sold or used in production, with limits you set (90 and 180 days
  to start with), and days of cover.
- **Excel & PDF** reports, one line per product, category, warehouse, location or lot.
- **Weekly summary** as an Odoo to-do or an email. Off until someone turns it on.
- **Settings & Check**: the totals of the report next to Odoo's own on-hand quantity and inventory valuation.

## How age is worked out

The app replays the done stock moves of every product on hand, oldest first, for each location, lot and owner.

| Move | Effect on age |
|---|---|
| Receipt, production output, positive stock count | New stock, dated on the day of the move |
| Delivery, use in production, scrap, negative count | The oldest stock of that location and lot leaves first |
| Transfer between your own locations or warehouses, also through transit | The oldest stock moves and **keeps its date** |
| Customer return made from the delivery | Gets back the date it had before the delivery |
| Return to the vendor made from the receipt | That receipt leaves first |
| More goes out than was there | Negative stock, shown apart without an age; the next receipt fills it first |

The result is then compared with Odoo's on-hand quantity (`stock.quant`) for each location, lot and owner, and Odoo's figure
always wins. Where moves leave too much, the oldest part is dropped. Where they explain too little (imported stock, deleted
moves), the rest takes the incoming date Odoo keeps on the quant and is marked **Estimated**.

**Value** is the quantity x the average unit value Odoo holds today for the product, or for the lot when it is valued by lot (from Odoo 18). It
is the same sum Odoo shows as *Value* on its stock lines: from `stock.valuation.layer` on Odoo 17 and 18, and from the product
valuation on Odoo 19 and 20, where that model no longer exists. *Settings & Check* shows any difference with Odoo's total.

**Days without movement** counts from the last delivery to a customer or use in production, and is never more than the age of the
oldest stock on hand, so a product restocked last week is not dead. Scrap, losses, transfers and vendor returns are not sales.

**Days of cover** = quantity on hand / average daily quantity sold or used, less returns, over the last 90 days (a setting). A
product first received during that period is measured from its first receipt.

## Set-up

1. Install the app. It needs Inventory and Invoicing (`stock_account`).
2. Open *Stock Ageing*. The report is worked out from your existing moves; there is nothing to configure first.
3. Optional: change the periods and the slow and dead limits under *Stock Ageing > Configuration*.

Inventory users see quantities. Values and settings are for Inventory administrators, as in Odoo itself.

The report is stored and worked out again when it is opened after stock, costs or settings changed, after a new day, or after one
hour. *Recalculate* does it at once.

## Limits

- No "as of" a past date: the report is always for now. A past quantity can be replayed, but it cannot be checked against Odoo's
  on-hand quantity, so it was left out.
- Stock entered at go-live is dated on the day it was entered in Odoo. Its real age before that is unknown to Odoo.
- With FIFO costing, all age periods of a product use its average unit value, not the cost of each receipt.
- Slow and dead stock is judged for the product in the whole company, not for each warehouse.
- Goods that come from another company of yours are new stock for the receiving company. A finished product is new on the day it
  is made, whatever the age of its components.
- A sale that was returned in full still counts as the date of the last sale. It does not count in days of cover.
- Stock kept for another owner is counted in the quantity, with no value. Locations without a company are left out.
- Quantities in different units are added up in totals, as Odoo does.
- Warehouse access rules made with custom record rules on stock moves do not apply to this report. Company rules do.
- Odoo itself has something close in two versions: *Inventory > Reporting > Inventory Aging* in Odoo 17, and the saved filter *Aging
  Report* on stock moves in Odoo 20. Both show the remaining quantity and value by month of receipt. They have no periods in days,
  slow or dead stock, or days of cover. Odoo 18 and 19 have neither.
- Not tested yet: Odoo Enterprise, a customer's live database, a live mail server, and PDF files on a Linux server. On the Mac used for testing,
  some PDF files came out without text, and so did Odoo's own delivery note. The screens were checked by eye on Odoo 19 only.
- Odoo 17 has no cost per lot, so there the value always uses the average of the product.

## Speed

Measured once with `scripts/benchmark.py` on Odoo 20 Community, on a laptop (Apple M4 Max) that was busy with other work: 10,001 products,
200,001 stock moves and 40,001 report lines were calculated in 9.7 seconds. Opening the report again while it was up to date took 0.02
seconds. The data was generated, with products valued at standard price. FIFO and average cost products were not part of this
measurement, and Odoo 17, 18 and 19 were not measured.

## Development

- The source is in Odoo 19 form. `python3 scripts/make_series.py <17|18|19|20> <destination>` writes the module for one version.
- `python3 .github/store_checks.py scidecs_stock_ageing` runs the store checks.
- `models/fifo.py` holds the ageing rules, without database access. Differences between versions are in `models/compat.py`.
- `scripts/benchmark.py` repeats the speed test on a throw-away database.

## Usage reporting and update alerts

After an install or upgrade from Apps, an administrator is asked once for an email or phone number for update alerts and set-up help. *Skip* sends no contact details and is not asked again.

The app checks once a day for updates and critical fixes and shows them in *Stock Ageing > Updates & Alerts*. The daily report
contains an install ID, the Odoo address, company names and country, Odoo and app versions, user counts,
record counts for this app and an alert contact if you entered one. Never products, quantities, values, warehouses or locations.
Turn it off on the same screen. Each administrator gets one to-do per new version, removed after the upgrade.
