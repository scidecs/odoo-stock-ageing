# -*- coding: utf-8 -*-
{
    "name": "Stock Ageing & Dead Stock",
    "summary": "See how old your stock is and what is not selling",
    "description": """
Stock Ageing & Dead Stock
=========================
See how old your stock is and what is not selling. Free, for Odoo 18, 19 and 20, Community and Enterprise.
""",
    "version": "19.0.1.0.0",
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
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
