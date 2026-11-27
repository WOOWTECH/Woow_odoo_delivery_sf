# -*- coding: utf-8 -*-
"""Seam 3 - cancelling a shipment through Odoo's own ``stock.picking.cancel_shipment``.

Odoo clears the tracking number after the carrier's cancel returns without raising, so a
cancellation SF did not confirm has to RAISE to leave the shipment alive.
"""
import traceback

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import SfCase


@tagged("post_install", "-at_install")
class TestCancelShipment(SfCase):
    def booked_picking(self):
        picking = self.make_picking([(self.plug, 1)])
        picking.send_to_shipper()
        self.assertEqual(picking.carrier_tracking_ref, "SF1000000001")
        return picking

    def test_a_confirmed_cancellation_asks_sf_for_the_booked_order_and_clears_it(self):
        picking = self.booked_picking()

        picking.cancel_shipment()

        self.assertEqual(self.fake.cancelled, [{
            "order_id": picking.name, "customer_code": "TEST-CUSTOMER",
            "waybill_no": "SF1000000001"}])
        self.assertFalse(picking.carrier_tracking_ref)
        self.assertFalse(picking.sf_iuop_label_url)
        self.assertFalse(picking.sf_iuop_invoice_url)
        self.assertEqual(picking.sf_iuop_cancel_count, 1)

    def test_a_cancellation_sf_refuses_keeps_the_shipment_and_says_why(self):
        picking = self.booked_picking()
        self.fake.cancel_result = {"success": True, "data": {
            "success": False, "code": "123146", "msg": "The customer code is required."}}

        with self.assertRaises(UserError) as caught:
            picking.cancel_shipment()

        self.assertIn("123146", str(caught.exception))
        self.assertEqual(picking.carrier_tracking_ref, "SF1000000001")
        self.assertEqual(picking.sf_iuop_label_url, "https://iuop.sf.global/label?x=1")
        self.assertEqual(picking.sf_iuop_cancel_count, 0)

    def test_a_failed_call_keeps_the_shipment(self):
        picking = self.booked_picking()
        self.fake.cancel_result = {"success": False, "code": "401", "message": "token invalid"}

        with self.assertRaises(UserError) as caught:
            picking.cancel_shipment()

        self.assertIn("token invalid", str(caught.exception))
        self.assertEqual(picking.carrier_tracking_ref, "SF1000000001")

    def test_credentials_do_not_survive_a_failed_call_in_the_exception_chain(self):
        picking = self.booked_picking()
        self.fake.cancel_result = Exception(
            "Network error getting access token: Max retries exceeded with url: "
            "/openapi/api/token?appKey=TEST-APP-KEY&appSecret=TEST-PROD-SECRET")

        with self.assertRaises(UserError) as caught:
            picking.cancel_shipment()

        # Odoo sends the whole exception chain to the browser
        shown = str(caught.exception) + "".join(traceback.format_exception(caught.exception))
        for secret in ("TEST-APP-KEY", "TEST-PROD-SECRET", "TEST-AES-KEY"):
            self.assertNotIn(secret, shown)
        self.assertEqual(picking.carrier_tracking_ref, "SF1000000001")

    def test_an_answer_that_cannot_be_read_keeps_the_shipment(self):
        picking = self.booked_picking()
        self.fake.cancel_result = {"success": True, "data": {"raw_encrypted": "xx"}}

        with self.assertRaises(UserError):
            picking.cancel_shipment()

        self.assertEqual(picking.carrier_tracking_ref, "SF1000000001")
        self.assertEqual(picking.sf_iuop_cancel_count, 0)

    def test_the_order_number_sent_is_the_one_stored_when_it_was_booked(self):
        picking = self.booked_picking()
        booked_as = picking.name
        picking.name = "RENAMED/OUT/00001"       # the delivery was renamed after booking

        picking.cancel_shipment()

        self.assertEqual(self.fake.cancelled[0]["order_id"], booked_as)

    def test_a_shipment_booked_before_the_number_was_stored_is_cancelled_by_its_derived_number(self):
        picking = self.booked_picking()
        picking.sf_iuop_order_no = False       # nothing was stored

        picking.cancel_shipment()

        self.assertEqual(self.fake.cancelled[0]["order_id"], picking.name)

    def test_booking_again_after_a_cancellation_uses_a_new_order_number(self):
        picking = self.booked_picking()
        picking.cancel_shipment()

        picking.send_to_shipper()

        first, second = (order["customerOrderNo"] for order in self.fake.created)
        self.assertEqual(first, picking.name)
        self.assertEqual(second, picking.name + "-R1")     # SF rejects a reused number
        self.assertEqual(picking.sf_iuop_order_no, picking.name + "-R1")
