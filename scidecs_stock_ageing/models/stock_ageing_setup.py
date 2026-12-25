# -*- coding: utf-8 -*-
import logging
import time
from collections import defaultdict
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import formatLang

from .compat import QUANTITY_DIGITS, STORABLE_SQL, check_access, sql_constraints, unit_values, valuation_marker
from .fifo import EPS, ProductReplay

_logger = logging.getLogger(__name__)

PRODUCTS_PER_BATCH = 1000
MAX_AGE = timedelta(hours=1)     # a stored report older than this is always worked out again

LINE_COLUMNS = ("company_id", "product_id", "categ_id", "uom_id", "warehouse_id", "location_id", "lot_id",
                "owner_id", "date", "age_days", "bucket_id", "quantity", "value", "is_estimated", "status")
PRODUCT_COLUMNS = ("company_id", "product_id", "categ_id", "uom_id", "status", "quantity", "value", "oldest_age",
                   "average_age", "last_out_date", "days_idle", "demand", "has_cover", "days_cover")


class StockAgeingSetup(models.Model):
    """Settings of one company, and the outcome of its last calculation."""
    _name = "stock.ageing.setup"
    _description = "Stock Ageing Settings"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _rec_name = "company_id"

    company_id = fields.Many2one("res.company", string="Company", required=True, readonly=True, index=True, ondelete="cascade")
    currency_id = fields.Many2one(related="company_id.currency_id")
    slow_days = fields.Integer(string="Slow Moving After (days)", default=90, required=True,
                               help="A product is slow moving when it was not sold or used for this many days.")
    dead_days = fields.Integer(string="Dead Stock After (days)", default=180, required=True,
                               help="A product is dead stock when it was not sold or used for this many days.")
    cover_days = fields.Integer(string="Measure Sales Over (days)", default=90, required=True,
                                help="Days of cover uses the average daily quantity sold or used in this period.")

    summary_mode = fields.Selection(
        [("off", "Off"), ("todo", "To-do in Odoo"), ("email", "Email")], string="Weekly Summary", default="off", required=True)
    summary_weekday = fields.Selection(
        [("0", "Monday"), ("1", "Tuesday"), ("2", "Wednesday"), ("3", "Thursday"), ("4", "Friday"), ("5", "Saturday"), ("6", "Sunday")],
        string="Send On", default="0", required=True)
    summary_user_ids = fields.Many2many("res.users", string="Send To", domain="[('share', '=', False), ('company_ids', 'in', company_id)]")
    summary_last_date = fields.Date(string="Last Summary", readonly=True)

    signature = fields.Char(readonly=True, copy=False)
    computed_at = fields.Datetime(string="Worked Out At", readonly=True)
    duration = fields.Float(string="Seconds Taken", readonly=True, digits=(16, 1))
    product_count = fields.Integer(string="Products in Stock", readonly=True)
    negative_count = fields.Integer(string="Products with Negative Stock", readonly=True)
    report_quantity = fields.Float(string="Quantity in This Report", readonly=True, digits=QUANTITY_DIGITS)
    onhand_quantity = fields.Float(string="On Hand in Odoo", readonly=True, digits=QUANTITY_DIGITS)
    estimated_quantity = fields.Float(string="Quantity with an Estimated Date", readonly=True, digits=QUANTITY_DIGITS)
    report_value = fields.Monetary(string="Value in This Report", readonly=True, groups="stock.group_stock_manager")
    odoo_value = fields.Monetary(string="Inventory Valuation in Odoo", readonly=True, groups="stock.group_stock_manager")
    value_difference = fields.Monetary(string="Difference", readonly=True, groups="stock.group_stock_manager")

    sql_constraints(
        locals(),
        ("company_unique", "UNIQUE(company_id)", "This company already has stock ageing settings."),
    )

    @api.constrains("slow_days", "dead_days", "cover_days")
    def _check_days(self):
        for rec in self:
            if rec.slow_days < 1 or rec.dead_days <= rec.slow_days:
                raise ValidationError(self.env._("Dead stock must start later than slow moving stock, and both must be 1 day or more."))
            if not 1 <= rec.cover_days <= 3650:
                raise ValidationError(self.env._("Measure sales over 1 to 3650 days."))

    @api.constrains("summary_mode", "summary_user_ids", "company_id")
    def _check_summary(self):
        for rec in self:
            users = rec.sudo().summary_user_ids
            if rec.summary_mode != "off" and not users:
                raise ValidationError(self.env._("Choose who gets the weekly summary."))
            for user in users:
                if not rec._may_receive(user):
                    raise ValidationError(self.env._("%(user)s needs Inventory access and access to %(company)s to get the summary.",
                                            user=user.name, company=rec.company_id.name))
                if rec.summary_mode == "email" and not user.email:
                    raise ValidationError(self.env._("%s has no email address.", user.name))

    def _may_receive(self, user):
        self.ensure_one()
        return (user.active and not user.share and self.company_id in user.company_ids
                and user.has_group("stock.group_stock_user"))

    # --------------------------------------------------------------- one per company
    @api.model
    def _for_company(self, company):
        setup = self.sudo().search([("company_id", "=", company.id)], limit=1)
        return setup or self.sudo().create({"company_id": company.id})

    @api.model
    def _create_missing(self):
        for company in self.env["res.company"].sudo().search([]):
            self._for_company(company)

    @api.model
    def action_open(self):
        check_access(self, "read")
        setups = self.browse()
        for company in self.env.companies:
            setups |= self._for_company(company)
        self._refresh(self.env.companies)
        action = self.env["ir.actions.act_window"]._for_xml_id("scidecs_stock_ageing.action_stock_ageing_setup")
        if len(setups) == 1:
            action.update(res_id=setups.id, view_mode="form", views=[(False, "form")])
        return action

    def action_recalculate(self):
        return self._recalculate_and_reload()

    @api.model
    def _recalculate_and_reload(self):
        check_access(self, "read")
        self._refresh(self.env.companies, force=True)
        return {"type": "ir.actions.client", "tag": "soft_reload"}

    # --------------------------------------------------------------------- calculation
    def _timezone(self):
        name = self.company_id.partner_id.tz or self.env.user.tz or "UTC"
        try:
            return ZoneInfo(name)
        except (KeyError, ValueError, OSError):     # unknown name, or no time zone data on the server
            return timezone.utc

    @api.model
    def _refresh(self, companies, force=False):
        """Work out the stored report again for the companies whose stock, costs or settings changed."""
        self.env.flush_all()
        done = self.browse()
        for company in companies:
            setup = self._for_company(company)
            setup.env.flush_all()
            # One calculation at a time. A later one fails to serialise and is retried by Odoo.
            self.env.cr.execute(
                "SELECT id FROM stock_ageing_setup WHERE id = %s FOR UPDATE SKIP LOCKED", [setup.id])
            if not self.env.cr.fetchone():
                if setup.computed_at:
                    continue
                raise UserError(self.env._("The report of %s is being worked out for someone else. Try again in a moment.", company.name))
            setup = setup.with_company(company).with_context(allowed_company_ids=[company.id], active_test=False)
            if force or setup._is_outdated():
                setup._calculate()
                done |= setup
        if done:
            for model in ("stock.ageing.line", "stock.ageing.product"):
                self.env[model].invalidate_model(flush=False)
        return done

    def _today(self):
        return fields.Datetime.now().replace(tzinfo=timezone.utc).astimezone(self._timezone()).date()

    def _current_signature(self):
        self.ensure_one()
        self.env.cr.execute("""
            SELECT COUNT(*), COALESCE(SUM(q.quantity), 0), MAX(q.write_date), MAX(q.id)
              FROM stock_quant q
              JOIN stock_location l ON l.id = q.location_id
             WHERE l.company_id = %s
        """, [self.company_id.id])
        stock = self.env.cr.fetchone()
        periods = self.env["stock.ageing.bucket"].search([]).mapped(lambda b: (b.id, b.days_to))
        return repr((str(self._today()), [str(x) for x in stock], [str(x) for x in valuation_marker(self.env, self.company_id)],
                     self.slow_days, self.dead_days, self.cover_days, periods))[:4000]

    def _is_outdated(self):
        return (not self.computed_at or fields.Datetime.now() - self.computed_at > MAX_AGE
                or self.signature != self._current_signature())

    def _calculate(self):
        """Replace the stored report of this company. Runs as superuser: the result is shared by all
        users of the company and is read under the record rules of the reader."""
        self.ensure_one()
        started, cr, company = time.time(), self.env.cr, self.company_id
        signature, today, zone = self._current_signature(), self._today(), self._timezone()
        own_partner = company.partner_id.id
        find_bucket = self.env["stock.ageing.bucket"]._finder()

        def local_date(moment):
            return moment.replace(tzinfo=timezone.utc).astimezone(zone).date() if moment else None

        window_start = fields.Datetime.now() - timedelta(days=self.cover_days)

        # Where stock can be: internal locations and transit locations of the company, archived ones too.
        cr.execute("""
            SELECT id, warehouse_id FROM stock_location
             WHERE company_id = %s AND usage IN ('internal', 'transit')
        """, [company.id])
        warehouse_of = dict(cr.fetchall())
        inside = frozenset(warehouse_of)

        on_hand, product_info = defaultdict(dict), {}
        if inside:
            cr.execute("""
                SELECT q.product_id, q.location_id, q.lot_id, NULLIF(q.owner_id, %s) AS owner, SUM(q.quantity), MIN(q.in_date),
                       t.categ_id, t.uom_id
                  FROM stock_quant q
                  JOIN product_product p ON p.id = q.product_id
                  JOIN product_template t ON t.id = p.product_tmpl_id
                 WHERE q.location_id IN %s AND """ + STORABLE_SQL + """
              GROUP BY q.product_id, q.location_id, q.lot_id, owner, t.categ_id, t.uom_id
            """, [own_partner, tuple(inside)])
            for product_id, location_id, lot_id, owner_id, quantity, in_date, categ_id, uom_id in cr.fetchall():
                quantity = float(quantity)
                if abs(quantity) > EPS:
                    on_hand[product_id][(location_id, lot_id, owner_id)] = (quantity, in_date)
                    product_info[product_id] = (categ_id, uom_id)

        cr.execute("DELETE FROM stock_ageing_line WHERE company_id = %s", [company.id])
        cr.execute("DELETE FROM stock_ageing_product WHERE company_id = %s", [company.id])

        product_ids = sorted(on_hand)
        unit_of_product, unit_of_lot, lot_valued, odoo_value = unit_values(self.env, company, product_ids)
        totals = defaultdict(float)
        for start in range(0, len(product_ids), PRODUCTS_PER_BATCH):
            batch = product_ids[start:start + PRODUCTS_PER_BATCH]
            replays = self._replay(batch, inside, own_partner, window_start)
            line_rows, product_rows = [], []
            for product_id in batch:
                replay = replays.get(product_id) or ProductReplay(inside, own_partner, window_start)
                categ_id, uom_id = product_info[product_id]
                quantity = value = dated = weighted = 0.0
                oldest = 0
                lines = []
                for (location_id, lot_id, owner_id), layers in replay.match(on_hand[product_id]).items():
                    unit = 0.0 if owner_id else (
                        unit_of_lot.get(lot_id, 0.0) if product_id in lot_valued else unit_of_product.get(product_id, 0.0))
                    # Several receipts of one day are one line.
                    per_day = defaultdict(float)
                    for moment, estimated, part in layers:
                        per_day[(local_date(moment), estimated)] += part
                    for (date, estimated), part in per_day.items():
                        age = max((today - date).days, 0) if date else None
                        lines.append((location_id, lot_id, owner_id, date, age, estimated, part, part * unit))
                        quantity += part
                        value += part * unit
                        if age is not None:
                            oldest = max(oldest, age)
                            dated += part
                            weighted += part * age
                        if estimated:
                            totals["estimated"] += part
                last_out = local_date(replay.last_out)
                idle = min(oldest, max((today - last_out).days, 0)) if last_out else oldest
                if quantity <= EPS:
                    status = "negative" if quantity < -EPS or not dated else "moving"
                else:
                    status = "dead" if idle >= self.dead_days else "slow" if idle >= self.slow_days else "moving"
                # A product that came in during the period is measured from its first receipt.
                first_in = local_date(replay.first_in)
                days = min(self.cover_days, max((today - first_in).days, 1)) if first_in else self.cover_days
                demand = max(replay.demand, 0.0)
                has_cover = demand > EPS and quantity > EPS
                product_rows.append((
                    company.id, product_id, categ_id, uom_id, status, quantity, value, oldest,
                    round(weighted / dated) if dated else 0, last_out, idle, demand, has_cover,
                    quantity / (demand / days) if has_cover else None))
                for location_id, lot_id, owner_id, date, age, estimated, part, part_value in lines:
                    line_rows.append((
                        company.id, product_id, categ_id, uom_id, warehouse_of[location_id], location_id, lot_id, owner_id,
                        date, age, find_bucket(age), part, part_value, estimated, status))
                totals["quantity"] += quantity
                totals["value"] += value
                totals["negative"] += any(line[6] < 0 for line in lines)
            self._insert("stock_ageing_line", LINE_COLUMNS, line_rows)
            self._insert("stock_ageing_product", PRODUCT_COLUMNS, product_rows)

        cr.execute("""
            SELECT COALESCE(SUM(q.quantity), 0)
              FROM stock_quant q
              JOIN stock_location l ON l.id = q.location_id
              JOIN product_product p ON p.id = q.product_id
              JOIN product_template t ON t.id = p.product_tmpl_id
             WHERE l.company_id = %s AND l.usage IN ('internal', 'transit') AND """ + STORABLE_SQL, [company.id])
        self.write({
            "signature": signature,
            "computed_at": fields.Datetime.now(),
            "duration": time.time() - started,
            "product_count": len(product_ids),
            "negative_count": int(totals["negative"]),
            "report_quantity": totals["quantity"],
            "onhand_quantity": float(cr.fetchone()[0]),
            "estimated_quantity": totals["estimated"],
            "report_value": totals["value"],
            "odoo_value": odoo_value,
            "value_difference": company.currency_id.round(totals["value"] - odoo_value),
        })
        self.flush_recordset()
        _logger.info("Stock ageing of company %s: %s products in %.1f s", company.id, len(product_ids), time.time() - started)

    def _replay(self, product_ids, inside, own_partner, window_start):
        """Run the done stock moves of these products, oldest first."""
        cr, replays = self.env.cr, {}
        cr.execute("""
            SELECT ml.product_id, m.id, m.date, ml.location_id, ml.location_dest_id, ml.lot_id, ml.owner_id,
                   ml.quantity_product_uom, m.origin_returned_move_id,
                   EXISTS (SELECT 1 FROM stock_move r WHERE r.origin_returned_move_id = m.id AND r.state = 'done'),
                   src.usage, dst.usage
              FROM stock_move_line ml
              JOIN stock_move m ON m.id = ml.move_id
              JOIN stock_location src ON src.id = ml.location_id
              JOIN stock_location dst ON dst.id = ml.location_dest_id
             WHERE ml.product_id IN %s AND m.state = 'done'
               AND (ml.location_id IN %s OR ml.location_dest_id IN %s)
          ORDER BY ml.product_id, m.date, m.id, ml.id
        """, [tuple(product_ids), tuple(inside), tuple(inside)])
        while True:
            rows = cr.fetchmany(20000)
            if not rows:
                return replays
            for product_id, *row in rows:
                replay = replays.get(product_id)
                if replay is None:
                    replay = replays[product_id] = ProductReplay(inside, own_partner, window_start)
                row[6] = float(row[6] or 0.0)
                replay.move(*row)

    def _insert(self, table, columns, rows):
        # Table and column names are constants of this file; the values are passed as parameters.
        if rows:
            self.env.cr.execute_values(
                "INSERT INTO %s (%s) VALUES %%s" % (table, ", ".join(columns)), rows, page_size=1000)

    # --------------------------------------------------------------------- weekly summary
    @api.model
    def _cron_weekly_summary(self):
        for setup in self.sudo().search([("summary_mode", "!=", "off")]):
            today = setup._today()
            if str(today.weekday()) != setup.summary_weekday or setup.summary_last_date == today:
                continue
            try:
                with self.env.cr.savepoint():
                    setup._send_summary()
                    setup.summary_last_date = today
            except Exception:  # one company must not stop the others
                _logger.exception("Stock ageing: weekly summary of company %s failed", setup.company_id.id)

    def action_send_summary(self):
        """Send the summary now, to check who gets what."""
        check_access(self, "write")
        for setup in self:
            if setup.summary_mode == "off":
                raise UserError(self.env._("Turn the weekly summary on first."))
            setup.sudo()._send_summary()
        return {
            "type": "ir.actions.client", "tag": "display_notification",
            "params": {"type": "success", "message": self.env._("Summary sent."), "sticky": False},
        }

    def _send_summary(self):
        self.ensure_one()
        self._refresh(self.company_id)
        subject = self.env._("Weekly stock ageing: %s", self.company_id.name)
        for user in self.summary_user_ids.filtered(self._may_receive):
            body = self.with_context(lang=user.lang)._summary_html(user.has_group("stock.group_stock_manager"))
            if self.summary_mode == "email":
                if user.email:
                    self.env["mail.mail"].create({
                        "subject": subject, "body_html": body, "email_to": user.email_formatted, "auto_delete": True})
                continue
            # The new to-do replaces last week's one if it is still open.
            self.env["mail.activity"].search([
                ("res_model", "=", self._name), ("res_id", "=", self.id), ("user_id", "=", user.id), ("automated", "=", True),
            ]).unlink()
            self.with_context(mail_activity_quick_update=True).activity_schedule(
                "mail.mail_activity_data_todo", date_deadline=self._today(), summary=subject, note=body, user_id=user.id)

    def _summary_html(self, with_value):
        """Plain summary. Values only for users who may see them in Odoo."""
        self.ensure_one()
        products = self.env["stock.ageing.product"].search([("company_id", "=", self.company_id.id)])
        money = lambda amount: formatLang(self.env, amount, currency_obj=self.company_id.currency_id)
        rows = []
        for status, label in (("moving", self.env._("Moving")), ("slow", self.env._("Slow moving")), ("dead", self.env._("Dead stock")), ("negative", self.env._("Negative stock"))):
            group = products.filtered(lambda p: p.status == status)
            text = str(len(group))
            if with_value:
                text += ", %s" % money(sum(group.mapped("value")))
            rows.append(Markup("<li>%s: <b>%s</b></li>") % (label, text))
        idle = products.filtered(lambda p: p.status == "dead")
        idle = idle.sorted(lambda p: (-p.value if with_value else 0, -p.days_idle, p.id))[:10]
        parts = [Markup("<p>%s</p><ul>%s</ul>") % (
            self.env._("Products on hand at %s:", self.company_id.name), Markup("").join(rows))]
        if idle:
            items = Markup("").join(
                Markup("<li>%s: %s</li>") % (
                    p.product_id.display_name,
                    (self.env._("%(value)s, %(days)s days without movement", value=money(p.value), days=p.days_idle) if with_value
                     else self.env._("%s days without movement", p.days_idle)))
                for p in idle)
            parts.append(Markup("<p>%s</p><ul>%s</ul>") % (
                self.env._("Dead stock with the highest value:") if with_value else self.env._("Dead stock waiting longest:"), items))
        parts.append(Markup("<p>%s</p>") % self.env._("Open Stock Ageing in Odoo for the full list."))
        return Markup("").join(parts)
