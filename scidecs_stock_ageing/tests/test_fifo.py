# -*- coding: utf-8 -*-
from datetime import datetime, timedelta

from odoo.tests import BaseCase, tagged

from ..models.fifo import ProductReplay

STOCK, SHOP, VENDOR, CUSTOMER, LOSS = 1, 2, 10, 11, 12
USAGE = {STOCK: "internal", SHOP: "internal", VENDOR: "supplier", CUSTOMER: "customer", LOSS: "inventory"}
NOW = datetime(2026, 12, 1, 12)


def ago(days):
    return NOW - timedelta(days=days)


@tagged("post_install", "-at_install")
class TestFifo(BaseCase):

    def setUp(self):
        super().setUp()
        self.replay = ProductReplay(frozenset((STOCK, SHOP)), own_partner=99, demand_from=ago(90))

    def go(self, move_id, days, source, dest, quantity, lot=None, owner=None, origin=None, has_return=False):
        self.replay.move(move_id, ago(days), source, dest, lot, owner, quantity, origin, has_return, USAGE[source], USAGE[dest])

    def ages(self, location, on_hand, lot=None, owner=None, in_days=0):
        result = self.replay.match({(location, lot, owner): (on_hand, ago(in_days))})
        return [((NOW - la[0]).days if la[0] else None, la[2], la[1]) for la in result.get((location, lot, owner), [])]

    def test_oldest_leaves_first(self):
        self.go(1, 100, VENDOR, STOCK, 10)
        self.go(2, 50, VENDOR, STOCK, 10)
        self.go(3, 20, STOCK, CUSTOMER, 12)
        self.assertEqual(self.ages(STOCK, 8), [(50, 8, False)])
        self.assertEqual(self.replay.last_out, ago(20))
        self.assertEqual(self.replay.demand, 12)

    def test_transfer_keeps_age(self):
        self.go(1, 100, VENDOR, STOCK, 10)
        self.go(2, 50, VENDOR, STOCK, 10)
        self.go(3, 5, STOCK, SHOP, 15)
        self.assertEqual(self.ages(SHOP, 15), [(100, 10, False), (50, 5, False)])
        self.assertEqual(self.ages(STOCK, 5), [(50, 5, False)])
        self.assertIsNone(self.replay.last_out)

    def test_transfer_back_keeps_order(self):
        self.go(1, 100, VENDOR, STOCK, 10)
        self.go(2, 80, STOCK, SHOP, 10)
        self.go(3, 50, VENDOR, STOCK, 10)
        self.go(4, 10, SHOP, STOCK, 10)
        self.go(5, 5, STOCK, CUSTOMER, 10)
        self.assertEqual(self.ages(STOCK, 10), [(50, 10, False)])

    def test_customer_return_gets_old_date(self):
        self.go(1, 100, VENDOR, STOCK, 10)
        self.go(2, 40, STOCK, CUSTOMER, 10, has_return=True)
        self.go(3, 30, VENDOR, STOCK, 5)
        self.go(4, 10, CUSTOMER, STOCK, 4, origin=2)
        self.assertEqual(self.ages(STOCK, 9), [(100, 4, False), (30, 5, False)])
        self.assertEqual(self.replay.demand, 6)

    def test_return_larger_than_delivery(self):
        self.go(1, 100, VENDOR, STOCK, 5)
        self.go(2, 40, STOCK, CUSTOMER, 5, has_return=True)
        self.go(3, 10, CUSTOMER, STOCK, 7, origin=2)
        self.assertEqual(self.ages(STOCK, 7), [(100, 5, False), (10, 2, False)])

    def test_vendor_return_takes_its_own_receipt(self):
        self.go(1, 100, VENDOR, STOCK, 10)
        self.go(2, 20, VENDOR, STOCK, 10, has_return=True)
        self.go(3, 10, STOCK, VENDOR, 6, origin=2)
        self.assertEqual(self.ages(STOCK, 14), [(100, 10, False), (20, 4, False)])
        self.assertIsNone(self.replay.last_out)

    def test_loss_is_not_a_sale(self):
        self.go(1, 100, VENDOR, STOCK, 10)
        self.go(2, 10, STOCK, LOSS, 4)
        self.assertEqual(self.ages(STOCK, 6), [(100, 6, False)])
        self.assertIsNone(self.replay.last_out)
        self.assertEqual(self.replay.demand, 0)

    def test_negative_then_filled(self):
        self.go(1, 50, STOCK, CUSTOMER, 5)
        self.assertEqual(self.ages(STOCK, -5), [(None, -5, False)])
        self.go(2, 20, VENDOR, STOCK, 12)
        self.assertEqual(self.ages(STOCK, 7), [(20, 7, False)])

    def test_transfer_from_empty_place(self):
        self.go(1, 30, STOCK, SHOP, 5)
        self.assertEqual(self.ages(SHOP, 5), [(30, 5, True)])
        self.assertEqual(self.ages(STOCK, -5), [(None, -5, False)])

    def test_lots_and_owners_are_separate(self):
        self.go(1, 100, VENDOR, STOCK, 5, lot=7)
        self.go(2, 20, VENDOR, STOCK, 5, lot=8)
        self.go(3, 60, VENDOR, STOCK, 5, owner=99)
        self.go(4, 50, VENDOR, STOCK, 5, owner=55)
        self.go(5, 5, STOCK, CUSTOMER, 5, lot=8)
        self.assertEqual(self.ages(STOCK, 5, lot=7), [(100, 5, False)])
        self.assertEqual(self.ages(STOCK, 5), [(60, 5, False)])
        self.assertEqual(self.ages(STOCK, 5, owner=55), [(50, 5, False)])

    def test_match_follows_odoo(self):
        self.go(1, 100, VENDOR, STOCK, 10)
        self.go(2, 20, VENDOR, STOCK, 10)
        self.assertEqual(self.ages(STOCK, 12), [(100, 2, False), (20, 10, False)])           # Odoo has less
        self.assertEqual(self.ages(STOCK, 25, in_days=300)[-1], (300, 5, True))               # Odoo has more
        self.assertEqual(self.ages(SHOP, 3, in_days=40), [(40, 3, True)])                     # no moves at all
        self.assertEqual(self.ages(STOCK, 0), [])

    def test_zero_and_same_place_are_ignored(self):
        self.go(1, 100, VENDOR, STOCK, 0)
        self.go(2, 100, STOCK, STOCK, 5)
        self.assertEqual(self.ages(STOCK, 0), [])
        self.assertFalse(self.replay.shortage)
