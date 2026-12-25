# -*- coding: utf-8 -*-
"""First-in first-out replay of the stock moves of one product. Plain Python, no database access.

Every place stock can be (location, lot, owner) holds *layers*: a received date and a quantity.
- A receipt adds a layer with the date of the move.
- A delivery, consumption, scrap or loss takes the oldest layers of that place.
- An internal transfer takes the oldest layers and puts them, dates unchanged, in the other place.
- A customer return puts back the layers its delivery took, with their old dates.
- A return to a vendor takes the layers of that receipt first.
- What leaves a place that has nothing left is remembered as a shortage and is filled by the next receipt there.
"""
from bisect import insort
from collections import defaultdict

EPS = 1e-6


class Layer(list):
    """``[date, estimated, quantity]``; sorts by date."""
    __slots__ = ()


class ProductReplay:

    def __init__(self, inside, own_partner=None, demand_from=None):
        self.inside = inside              # ids of the locations that count as stock of the company
        self.own_partner = own_partner    # goods owned by the company itself have no foreign owner
        self.demand_from = demand_from
        self.places = defaultdict(list)
        self.shortage = defaultdict(float)
        self.taken_by = {}                # (move, lot) -> layers a delivery took, if it was returned later
        self.move_date = {}
        self.first_in = None
        self.last_out = None
        self.demand = 0.0

    # ------------------------------------------------------------------ places
    def place(self, location, lot, owner):
        return location, lot or None, owner if owner and owner != self.own_partner else None

    def put(self, place, date, quantity, estimated=False):
        short = self.shortage.get(place, 0.0)
        if short > EPS:
            used = min(short, quantity)
            self.shortage[place] = short - used
            quantity -= used
        if quantity <= EPS:
            return
        layers = self.places[place]
        for layer in reversed(layers):
            if layer[0] < date:
                break
            if layer[0] == date and layer[1] == estimated:
                layer[2] += quantity
                return
        insort(layers, Layer((date, estimated, quantity)))

    def take(self, place, quantity, prefer=None):
        """Take the oldest layers. Returns ``(taken layers, quantity that was not there)``."""
        layers, taken = self.places[place], []
        if prefer is not None:
            for layer in [la for la in layers if la[0] == prefer]:
                used = min(layer[2], quantity)
                taken.append((layer[0], layer[1], used))
                layer[2] -= used
                quantity -= used
                if layer[2] <= EPS:
                    layers.remove(layer)
                if quantity <= EPS:
                    return taken, 0.0
        drop = 0
        for layer in layers:
            if quantity <= EPS:
                break
            used = min(layer[2], quantity)
            taken.append((layer[0], layer[1], used))
            layer[2] -= used
            quantity -= used
            if layer[2] <= EPS:
                drop += 1
        del layers[:drop]
        missing = quantity if quantity > EPS else 0.0
        if missing:
            self.shortage[place] += missing
        return taken, missing

    # ------------------------------------------------------------------- moves
    def move(self, move_id, date, source, dest, lot, owner, quantity, origin_id, has_return, source_usage, dest_usage):
        if quantity <= EPS or source == dest:
            return
        from_stock, to_stock = source in self.inside, dest in self.inside
        if has_return:
            self.move_date[move_id] = date
        if from_stock and to_stock:
            taken, missing = self.take(self.place(source, lot, owner), quantity)
            target = self.place(dest, lot, owner)
            for layer_date, estimated, part in taken:
                self.put(target, layer_date, part, estimated)
            if missing:
                self.put(target, date, missing, True)
        elif from_stock:
            prefer = self.move_date.get(origin_id) if dest_usage == "supplier" else None
            taken, missing = self.take(self.place(source, lot, owner), quantity, prefer)
            if has_return:
                self.taken_by.setdefault((move_id, lot), []).extend(taken)
            if dest_usage in ("customer", "production"):
                self.last_out = max(self.last_out or date, date)
                if self.demand_from and date >= self.demand_from:
                    self.demand += quantity
        elif to_stock:
            self.first_in = min(self.first_in or date, date)
            if self.demand_from and date >= self.demand_from and origin_id and source_usage in ("customer", "production"):
                self.demand -= quantity
            target = self.place(dest, lot, owner)
            back = self.taken_by.get((origin_id, lot)) if origin_id else None
            while back and quantity > EPS:
                layer_date, estimated, part = back.pop(0)
                used = min(part, quantity)
                self.put(target, layer_date, used, estimated)
                quantity -= used
                if part - used > EPS:
                    back.insert(0, (layer_date, estimated, part - used))
            self.put(target, date, quantity)

    # ------------------------------------------------------------------ result
    def match(self, on_hand):
        """Make the layers agree with Odoo's on-hand quantity.

        ``on_hand``: ``{place: (quantity, incoming date Odoo keeps on the quant)}``.
        Returns ``{place: [(date or None, estimated, quantity)]}``. A quantity the moves do not explain
        (imported quants, deleted moves) takes the quant's own incoming date and is marked estimated.
        Negative stock has no date.
        """
        result = {}
        for place, (quantity, in_date) in on_hand.items():
            if abs(quantity) <= EPS:
                continue
            if quantity < 0:
                result[place] = [(None, False, quantity)]
                continue
            layers = [tuple(la) for la in self.places.get(place, ())]
            excess = sum(la[2] for la in layers) - quantity
            while excess > EPS:
                date, estimated, part = layers[0]
                if part <= excess + EPS:
                    layers.pop(0)
                    excess -= part
                else:
                    layers[0] = (date, estimated, part - excess)
                    excess = 0
            if excess < -EPS:
                layers.append((in_date, True, -excess))
            result[place] = layers
        return result
