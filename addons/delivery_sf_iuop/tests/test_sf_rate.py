# -*- coding: utf-8 -*-
"""Seam 4 - quoting shipping on a sales order with ``delivery.carrier.rate_shipment``.

IUOP has no rate API: the freight is billed to WoowTech's SF account, so what the customer is
charged is Odoo's own carrier pricing (the fixed margin, free-over), on a base price of zero.
"""
from odoo.tests import tagged

from .common import SfCase


@tagged("post_install", "-at_install")
class TestRateShipment(SfCase):
    def quotation(self):
        return self.env["sale.order"].create({
            "partner_id": self.tw_receiver.id,
            "order_line": [(0, 0, {"product_id": self.plug.id, "product_uom_qty": 2,
                                   "price_unit": 100.0})]})

    def test_the_quote_is_free_by_default_and_needs_no_sf_call(self):
        result = self.carrier.rate_shipment(self.quotation())

        self.assertTrue(result["success"])
        self.assertEqual(result["price"], 0.0)
        self.assertEqual(self.fake.created, [])
        self.assertEqual(self.fake.client_kwargs, [])      # no SF client was even built

    def test_a_flat_shipping_fee_is_set_with_odoos_fixed_margin(self):
        self.carrier.fixed_margin = 120.0

        self.assertEqual(self.carrier.rate_shipment(self.quotation())["price"], 120.0)
