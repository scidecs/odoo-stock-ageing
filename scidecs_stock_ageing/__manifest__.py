# -*- coding: utf-8 -*-
{
    "name": "Stock Ageing & Dead Stock",
    "summary": "See how old your stock is and what is not selling",
    "description": """
Stock Ageing & Dead Stock
=========================
See how old your stock is and what is not selling. Free, for Odoo 17, 18, 19 and 20, Community and Enterprise.

- Stock ageing by age periods you choose, in quantity and value, by product, category, warehouse, location and lot
- First in first out from your own stock moves; internal transfers do not make stock look new
- Slow moving and dead stock by days since the last sale or use in production, and days of cover
- Excel and PDF reports, and an optional weekly summary
- A check of the totals against Odoo's on-hand quantity and inventory valuation
""",
    "version": "17.0.1.0.1",
    "category": "Inventory/Inventory",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-stock-ageing",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["stock_account", "mail"],
    "data": [
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "data/stock_ageing_data.xml",
        "report/stock_ageing_report.xml",
        "views/stock_ageing_views.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
