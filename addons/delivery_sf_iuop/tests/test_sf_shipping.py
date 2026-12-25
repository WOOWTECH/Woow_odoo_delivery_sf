# -*- coding: utf-8 -*-
"""Seam 2 - creating a shipment with ``delivery.carrier.sf_iuop_send_shipping``."""
import inspect
import traceback
from unittest.mock import ANY, patch

from freezegun import freeze_time

from odoo.addons.delivery_sf_iuop.models.sf_client import SfClientError, SfIuopClient
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import CLIENT_PATH, FakeSf, SfCase, created_ok, rejected


@tagged("post_install", "-at_install")
class TestCreateShipment(SfCase):
    def test_the_fake_client_takes_the_same_arguments_as_the_real_one(self):
        # Everything below is tested against the fake; if the real client's methods drift, the
        # fake must not keep passing.
        for method in ("create_order", "cancel_order", "query_order"):
            real = list(inspect.signature(getattr(SfIuopClient, method)).parameters)[1:]
            fake = list(inspect.signature(getattr(FakeSf, method)).parameters)[1:]
            self.assertEqual(fake, real, method)

    def test_a_taiwan_shipment_declares_the_unit_price_and_keeps_sfs_documents(self):
        picking = self.make_picking([(self.plug, 3)])

        result = self.carrier.sf_iuop_send_shipping(picking)

        self.assertEqual(result, [{"exact_price": 0, "tracking_number": "SF1000000001"}])
        order = self.fake.created[0]
        item = order["parcelInfoList"][0]
        self.assertEqual(item["amount"], 100.0)          # one unit, not the 300 line total
        self.assertEqual(item["quantity"], 3)
        self.assertEqual(order["declaredValue"], 300.0)  # 3 x 100
        self.assertEqual(order["customerOrderNo"], picking.name)
        self.assertEqual(picking.sf_iuop_order_no, picking.name)
        self.assertEqual(picking.sf_iuop_label_url, "https://iuop.sf.global/label?x=1")
        self.assertEqual(picking.sf_iuop_invoice_url, "https://iuop.sf.global/invoice?x=1")

    def test_the_tracking_link_follows_the_waybill(self):
        picking = self.make_picking([(self.plug, 1)])
        picking.send_to_shipper()

        url = picking.carrier_tracking_url      # what the Tracking button and the portal use

        self.assertEqual(url, "https://htm.sf-express.com/tw/tc/dynamic_function/waybill/")

    # --- WoowTech's policy is the default ------------------------------------------------------

    def test_by_default_we_pay_the_freight_on_the_monthly_account(self):
        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)]))

        # inside Taiwan no duties arise: SF wants "receiver, cash" for them then
        self.assertEqual(self.fake.created[0]["paymentInfo"], {
            "payMethod": "1", "payMonthCard": "TEST-MONTHLY", "taxPayMethod": "2"})

    def test_by_default_we_pay_the_duties_of_a_cross_border_shipment(self):
        self.plug.sf_iuop_ename = "Smart Plug"      # needed across a border
        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)], receiver=self.jp_receiver))

        self.assertEqual(self.fake.created[0]["paymentInfo"], {
            "payMethod": "1", "payMonthCard": "TEST-MONTHLY",
            "taxPayMethod": "1", "taxPayMonthCard": "TEST-MONTHLY"})        # DDP

    @freeze_time("2026-11-25 02:00:00")          # Wednesday 10:00 in Taipei
    def test_by_default_sf_collects_at_the_door_at_the_next_pickup_time(self):
        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)]))

        order = self.fake.created[0]
        self.assertEqual(order["pickupType"], "1")                          # 上門收件
        self.assertEqual(order["pickupAppointTime"], "2026-11-25 15:00")    # SF requires the time
        self.assertEqual(order["pickupAppointTimeZone"], "Asia/Taipei")

    @freeze_time("2026-11-27 08:30:00")          # Friday 16:30 in Taipei: too late for today
    def test_a_late_booking_is_collected_on_the_next_working_day(self):
        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)]))

        self.assertEqual(self.fake.created[0]["pickupAppointTime"], "2026-11-30 15:00")  # Monday

    def test_a_drop_off_needs_no_appointment(self):
        self.carrier.sf_iuop_pickup_type = "0"

        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)]))

        self.assertNotIn("pickupAppointTime", self.fake.created[0])

    def test_inside_taiwan_and_abroad_each_use_their_own_product_code(self):
        self.plug.sf_iuop_ename = "Smart Plug"      # needed across a border
        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)]))
        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)], receiver=self.jp_receiver))

        domestic, abroad = self.fake.created
        self.assertEqual(domestic["interProductCode"], "INT0005")   # 順豐特快, proven Taiwan to Taiwan
        self.assertEqual(abroad["interProductCode"], "INT0008")     # 國際標快（包裹）

    def test_receiver_pays_the_freight_without_the_senders_monthly_card(self):
        self.carrier.sf_iuop_freight_payment = "receiver"

        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)]))

        payment = self.fake.created[0]["paymentInfo"]
        self.assertEqual(payment["payMethod"], "2")
        self.assertNotIn("payMonthCard", payment)

    def test_cash_settlement_is_sender_pays_without_a_card(self):
        self.carrier.sf_iuop_freight_payment = "cash"

        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)]))

        payment = self.fake.created[0]["paymentInfo"]
        self.assertEqual(payment["payMethod"], "1")
        self.assertNotIn("payMonthCard", payment)

    def test_the_receiver_can_be_set_to_pay_duties_and_taxes(self):
        self.plug.sf_iuop_ename = "Smart Plug"      # needed across a border
        self.carrier.sf_iuop_tax_payer = "receiver"

        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)], receiver=self.jp_receiver))

        payment = self.fake.created[0]["paymentInfo"]
        self.assertEqual(payment["taxPayMethod"], "2")
        self.assertNotIn("taxPayMonthCard", payment)

    def test_monthly_settlement_without_a_card_is_reported_before_anything_is_sent(self):
        self.carrier.sf_iuop_monthly_card = False
        picking = self.make_picking([(self.plug, 1)])

        with self.assertRaises(UserError) as caught:
            self.carrier.sf_iuop_send_shipping(picking)

        self.assertIn("月結卡號", str(caught.exception))
        self.assertEqual(self.fake.created, [])

    def test_pickup_can_be_set_to_a_service_point_drop_off(self):
        self.carrier.sf_iuop_pickup_type = "0"

        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)]))

        self.assertEqual(self.fake.created[0]["pickupType"], "0")    # 服務點自寄 / own courier

    # --- what is declared ----------------------------------------------------------------------

    def test_the_declaration_states_what_the_customer_pays_in_the_order_currency(self):
        usd = self.env.ref("base.USD")
        pricelist = self.env["product.pricelist"].create({"name": "USD list", "currency_id": usd.id})
        picking = self.make_picking(
            [(self.plug, 2)], pricelist=pricelist, price_unit=32.0, discount=10.0)

        self.carrier.sf_iuop_send_shipping(picking)

        order = self.fake.created[0]
        self.assertEqual(order["declaredCurrency"], "USD")        # not a hard-coded TWD
        # 32 less 10 % = 28.80 per unit; 2 units = 57.60 (hand-worked, not recomputed from code)
        self.assertAlmostEqual(order["parcelInfoList"][0]["amount"], 28.8, places=6)
        self.assertAlmostEqual(order["declaredValue"], 57.6, places=6)

    def test_a_cross_border_shipment_carries_the_products_customs_data(self):
        gateway = self._product("閘道器", "Zigbee Gateway", price=250.0, weight=0.4,
                                origin=self.cn, hs_code="8517.62")
        picking = self.make_picking([(gateway, 3)], receiver=self.jp_receiver)

        self.carrier.sf_iuop_send_shipping(picking)

        order = self.fake.created[0]
        item = order["parcelInfoList"][0]
        self.assertEqual(order["senderInfo"]["country"], "TW")
        self.assertEqual(order["receiverInfo"]["country"], "JP")
        self.assertEqual(item["name"], "閘道器")
        self.assertEqual(item["eName"], "Zigbee Gateway")
        self.assertEqual(item["originCountry"], "CN")   # the product's origin, not the TW sender
        self.assertEqual(item["hsCode"], "8517.62")
        self.assertEqual(item["weight"], 0.4)                 # one unit (SF: 单件商品SKU重量)
        self.assertEqual(order["parcelTotalWeight"], 1.2)     # 3 x 0.4 kg
        self.assertEqual(order["parcelWeightUnit"], "KG")

    def test_a_partly_picked_delivery_declares_only_what_is_in_the_parcel(self):
        picking = self.make_picking([(self.plug, 3)])
        picking.move_ids.quantity = 2          # only two of the three units are picked

        self.carrier.sf_iuop_send_shipping(picking)

        order = self.fake.created[0]
        self.assertEqual(order["parcelInfoList"][0]["quantity"], 2)
        self.assertEqual(order["declaredValue"], 200.0)           # 2 x 100
        self.assertAlmostEqual(order["parcelTotalWeight"], 0.5)   # 2 x 0.25 kg

    def test_a_cancelled_move_is_not_declared(self):
        gateway = self._product("閘道器", None, price=250.0, weight=0.4, origin=self.tw,
                                hs_code="8517.62")
        picking = self.make_picking([(self.plug, 1), (gateway, 1)])
        picking.move_ids.filtered(lambda move: move.product_id == gateway)._action_cancel()

        self.carrier.sf_iuop_send_shipping(picking)

        order = self.fake.created[0]
        self.assertEqual([item["name"] for item in order["parcelInfoList"]], ["智能插座"])
        self.assertEqual(order["declaredValue"], 100.0)

    def test_quantities_prices_and_weights_are_declared_per_unit_of_the_product(self):
        dozen = self.env.ref("uom.product_uom_dozen")
        picking = self.make_picking([(self.plug, 2)], uom=dozen, price_unit=1200.0)  # 2 dozen

        self.carrier.sf_iuop_send_shipping(picking)

        item = self.fake.created[0]["parcelInfoList"][0]
        self.assertEqual(item["quantity"], 24)               # 2 dozen = 24 units
        self.assertEqual(item["amount"], 100.0)              # 1200 a dozen = 100 a unit
        self.assertEqual(item["weight"], 0.25)               # one unit
        self.assertEqual(self.fake.created[0]["parcelTotalWeight"], 6.0)   # 24 x 0.25 kg
        self.assertEqual(self.fake.created[0]["declaredValue"], 2400.0)

    def test_a_tax_included_price_is_declared_without_the_tax(self):
        tax = self.env["account.tax"].create({
            "name": "VAT 5% included", "type_tax_use": "sale", "amount_type": "percent",
            "amount": 5.0, "price_include_override": "tax_included"})
        picking = self.make_picking([(self.plug, 2)], price_unit=105.0, taxes=tax)  # 100 + 5 tax

        self.carrier.sf_iuop_send_shipping(picking)

        order = self.fake.created[0]
        self.assertAlmostEqual(order["parcelInfoList"][0]["amount"], 100.0, places=2)
        self.assertAlmostEqual(order["declaredValue"], 200.0, places=2)

    def test_a_free_gift_is_declared_at_its_catalogue_price(self):
        picking = self.make_picking([(self.plug, 1)], price_unit=0.0)   # given away on the order

        self.carrier.sf_iuop_send_shipping(picking)

        # customs still needs a value: the catalogue price, not the 0 on the invoice
        self.assertEqual(self.fake.created[0]["parcelInfoList"][0]["amount"], 100.0)

    def test_the_totals_are_rounded_so_they_equal_the_sum_of_the_items(self):
        small = self._product("小零件", None, price=0.1, weight=0.1, origin=self.tw,
                              hs_code="8536.69")
        other = self._product("另一零件", None, price=0.2, weight=0.2, origin=self.tw,
                              hs_code="8536.69")
        picking = self.make_picking([(small, 1), (other, 1)])

        self.carrier.sf_iuop_send_shipping(picking)

        # 0.10 + 0.20 = 0.30 - not the float artefact 0.30000000000000004 SF would compare
        order = self.fake.created[0]
        self.assertEqual(order["declaredValue"], 0.3)
        self.assertEqual(order["parcelTotalWeight"], 0.3)

    def test_weights_kept_in_pounds_are_sent_in_kilograms(self):
        self.env["ir.config_parameter"].sudo().set_param("product.weight_in_lbs", "1")
        heavy = self._product("重商品", None, price=10.0, weight=2.0,       # 2 lb
                              origin=self.tw, hs_code="8536.69")
        picking = self.make_picking([(heavy, 1)])

        self.carrier.sf_iuop_send_shipping(picking)

        order = self.fake.created[0]
        self.assertEqual(order["parcelInfoList"][0]["weight"], 0.91)        # 2 lb = 0.907 kg
        self.assertEqual(order["parcelTotalWeight"], 0.91)

    def test_a_configured_default_weight_covers_a_product_without_weight(self):
        no_weight = self._product("無重量商品", None, price=50.0, weight=0.0,
                                  origin=self.tw, hs_code="8536.69")
        self.carrier.sf_iuop_default_unit_weight = 0.5
        picking = self.make_picking([(no_weight, 4)])

        self.carrier.sf_iuop_send_shipping(picking)

        order = self.fake.created[0]
        self.assertEqual(order["parcelInfoList"][0]["weight"], 0.5)        # one unit
        self.assertEqual(order["parcelTotalWeight"], 2.0)                  # 4 x 0.5 kg

    def test_parcel_size_comes_from_the_product_dimensions_in_centimetres(self):
        boxed = self._product("盒裝閘道器", None, price=100.0, weight=0.3, origin=self.tw,
                              hs_code="8517.62", dims=(25, 15, 10))
        picking = self.make_picking([(boxed, 2)])

        self.carrier.sf_iuop_send_shipping(picking)

        order = self.fake.created[0]
        # 25 x 15 x 10 cm per unit, two stacked: 25 cm x 15 cm x 20 cm - in the fields SF reads
        self.assertEqual(
            (order["parcelTotalLength"], order["parcelTotalWidth"], order["parcelTotalHeight"]),
            (25.0, 15.0, 20.0))
        self.assertEqual(order["parcelVolumeUnit"], "CM")
        self.assertNotIn("parcelLength", order)

    def test_the_cargo_type_follows_the_receiver_a_person_or_a_company(self):
        company = self._partner("某某股份有限公司", self.tw, is_company=True)

        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)]))
        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)], receiver=company))

        person_order, company_order = self.fake.created
        self.assertEqual(person_order["receiverInfo"]["cargoType"], 1)    # 個人件
        self.assertEqual(company_order["receiverInfo"]["cargoType"], 2)   # 公司件
        self.assertEqual(company_order["senderInfo"]["cargoType"], 2)     # we ship as a company
        # a company shipment names the company: here the receiver is the company itself
        self.assertEqual(company_order["receiverInfo"]["company"], "某某股份有限公司")
        self.assertNotIn("company", person_order["receiverInfo"])         # nothing to say: left out

    # --- nothing is invented; everything wrong is said at once ---------------------------------

    def test_incomplete_data_is_reported_in_one_message_and_nothing_is_sent_to_sf(self):
        no_weight = self._product("無重量商品", "No Weight", price=50.0, weight=0.0,
                                  origin=self.tw, hs_code="8536.69")
        bad_receiver = self._partner("林小姐", self.tw, phone=False, mobile=False, zip=False)
        picking = self.make_picking([(self.plug, 1), (no_weight, 1)], receiver=bad_receiver)

        with self.assertRaises(UserError) as caught:
            self.carrier.sf_iuop_send_shipping(picking)

        message = str(caught.exception)
        self.assertIn(picking.name, message)
        self.assertIn("收件人: 缺少電話", message)
        self.assertIn("收件人: 缺少郵遞區號", message)
        self.assertIn("無重量商品: 缺少商品重量", message)
        self.assertEqual(self.fake.created, [])   # SF was never called

    def test_japan_requires_the_receivers_email(self):
        self.jp_receiver.email = False

        with self.assertRaises(UserError) as caught:
            self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)], receiver=self.jp_receiver))

        self.assertIn("寄往 JP 必須有收件人 Email", str(caught.exception))
        self.assertEqual(self.fake.created, [])

    def test_a_korean_receiver_carries_the_customs_code_and_the_road_and_building(self):
        self.plug.sf_iuop_ename = "Smart Plug"      # needed across a border
        korean = self._partner("金敏俊", self.env.ref("base.kr"), city="Gangnam-gu", zip="06236",
                               state_id=self.env.ref("base.kr").state_ids[:1].id)

        with self.assertRaises(UserError) as caught:
            self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)], receiver=korean))
        self.assertIn("韓國個人清關編碼", str(caught.exception))

        korean.write({"sf_iuop_cert_type": "016", "sf_iuop_cert_no": "P123456789012",
                      "sf_iuop_road": "Teheran-ro", "sf_iuop_building": "152"})
        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)], receiver=korean))

        receiver = self.fake.created[0]["receiverInfo"]
        self.assertEqual((receiver["certType"], receiver["certCardNo"]), ("016", "P123456789012"))
        self.assertEqual((receiver["regionFifth"], receiver["regionSixth"]), ("Teheran-ro", "152"))

    def test_a_country_with_states_needs_the_state(self):
        self.jp_receiver.state_id = False

        with self.assertRaises(UserError) as caught:
            self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)], receiver=self.jp_receiver))

        self.assertIn("收件人: 缺少一級區劃", str(caught.exception))

    def test_a_city_state_names_its_city_as_the_first_region(self):
        self.plug.sf_iuop_ename = "Smart Plug"      # needed across a border
        singapore = self._partner("Tan Ah Kow", self.env.ref("base.sg"), city="Singapore",
                                  zip="018989", street="1 Marina Blvd")

        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)], receiver=singapore))

        receiver = self.fake.created[0]["receiverInfo"]
        self.assertEqual((receiver["regionFirst"], receiver["regionSecond"]), ("Singapore", "Singapore"))

    def test_a_missing_country_is_reported_not_assumed_to_be_taiwan(self):
        no_country = self._partner("無國別收件人", self.tw)
        no_country.country_id = False
        picking = self.make_picking([(self.plug, 1)], receiver=no_country)

        with self.assertRaises(UserError) as caught:
            self.carrier.sf_iuop_send_shipping(picking)
        self.assertIn("收件人: 缺少國家", str(caught.exception))

        self.sender.country_id = False
        with self.assertRaises(UserError) as caught:
            self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)]))
        self.assertIn("寄件人: 缺少國家", str(caught.exception))
        self.assertEqual(self.fake.created, [])

    def test_a_batch_is_validated_as_a_whole_before_anything_is_sent(self):
        good = self.make_picking([(self.plug, 1)])
        bad = self.make_picking([(self.plug, 1)], receiver=self._partner(
            "林小姐", self.tw, phone=False, mobile=False))

        with self.assertRaises(UserError) as caught:
            self.carrier.sf_iuop_send_shipping(good | bad)

        self.assertIn(bad.name, str(caught.exception))
        self.assertIn("收件人: 缺少電話", str(caught.exception))
        self.assertEqual(self.fake.created, [])       # the good one was not booked at SF either

    def test_every_missing_credential_is_listed_at_once_and_nothing_is_sent(self):
        self.carrier.write({"sf_iuop_app_key": False, "sf_iuop_app_secret": False,
                            "sf_iuop_aes_key": False, "sf_iuop_customer_code": False})
        picking = self.make_picking([(self.plug, 1)])

        with self.assertRaises(UserError) as caught:
            self.carrier.with_context(lang="en_US").sf_iuop_send_shipping(picking)

        message = str(caught.exception)
        for label in ("APP Key", "APP Secret (Production)", "AES Key", "Customer Code"):
            self.assertIn(label, message)
        self.assertEqual(self.fake.created, [])

        # the sandbox uses its own secret
        self.carrier.write({"prod_environment": False, "sf_iuop_sandbox_app_secret": False})
        with self.assertRaises(UserError) as caught:
            self.carrier.with_context(lang="en_US").sf_iuop_send_shipping(picking)
        self.assertIn("APP Secret (Sandbox)", str(caught.exception))

    def test_a_key_the_client_refuses_is_reported_and_nothing_is_sent(self):
        picking = self.make_picking([(self.plug, 1)])

        with patch(CLIENT_PATH, side_effect=SfClientError("The AES Key must be the 43-character key")), \
                self.assertRaises(UserError) as caught:
            self.carrier.sf_iuop_send_shipping(picking)

        self.assertIn("AES Key", str(caught.exception))
        self.assertEqual(self.fake.created, [])

    def test_the_sandbox_client_is_built_for_the_sandbox_with_its_own_secret(self):
        self.carrier.prod_environment = False

        self.carrier.sf_iuop_send_shipping(self.make_picking([(self.plug, 1)]))

        self.assertEqual(self.fake.client_kwargs, [dict(
            app_key="TEST-APP-KEY", app_secret="TEST-SANDBOX-SECRET", aes_key="TEST-AES-KEY",
            sandbox=True, translate=ANY)])

    # --- SF's answers ---------------------------------------------------------------------------

    def test_a_refused_order_raises_sfs_reason_and_stores_nothing(self):
        self.fake.create_results = [rejected("124052", "Receiver address is required.")]
        picking = self.make_picking([(self.plug, 1)])

        with self.assertRaises(UserError) as caught:
            self.carrier.sf_iuop_send_shipping(picking)

        self.assertIn("124052", str(caught.exception))
        self.assertIn("Receiver address is required.", str(caught.exception))
        self.assertFalse(picking.sf_iuop_order_no)
        self.assertFalse(picking.sf_iuop_label_url)

    def test_an_order_without_a_waybill_is_never_given_a_made_up_tracking_number(self):
        self.fake.create_results = [{"success": True, "data": {"success": True, "code": "0", "data": {}}}]
        picking = self.make_picking([(self.plug, 1)])

        with self.assertRaises(UserError) as caught:
            self.carrier.sf_iuop_send_shipping(picking)

        self.assertIn(picking.name, str(caught.exception))    # the order number to look up at SF
        self.assertNotIn("PENDING", str(caught.exception))
        # it first asked SF whether the order exists
        self.assertEqual(self.fake.queried, [(picking.name, "TEST-CUSTOMER")])
        self.assertFalse(picking.sf_iuop_order_no)

    def test_a_reused_order_number_is_recovered_by_looking_the_order_up(self):
        # e.g. the first attempt timed out after SF had already accepted the order
        self.fake.create_results = [rejected("123052", "customerOrderNo already exists")]
        self.fake.query_result = {"success": True, "data": {"success": True, "code": "0", "data": {
            "sfWaybillNo": "SF2000000002"}}}
        picking = self.make_picking([(self.plug, 1)])

        result = self.carrier.sf_iuop_send_shipping(picking)

        self.assertEqual(result, [{"exact_price": 0, "tracking_number": "SF2000000002"}])
        self.assertEqual(self.fake.queried, [(picking.name, "TEST-CUSTOMER")])
        self.assertEqual(picking.sf_iuop_order_no, picking.name)

    def test_a_reused_order_number_that_cannot_be_found_is_explained(self):
        self.fake.create_results = [rejected("123052", "customerOrderNo already exists")]
        picking = self.make_picking([(self.plug, 1)])      # query_result: not scripted -> nothing found

        with self.assertRaises(UserError) as caught:
            self.carrier.sf_iuop_send_shipping(picking)

        self.assertIn("123052", str(caught.exception))
        self.assertIn(picking.name, str(caught.exception))

    def test_a_recovered_waybill_that_belongs_to_another_delivery_is_never_adopted(self):
        first = self.make_picking([(self.plug, 1)])
        first.send_to_shipper()                       # booked: SF1000000001
        second = self.make_picking([(self.plug, 1)])
        # SF calls second's number a duplicate (say another system used it) and answers the
        # lookup with the waybill that first already carries
        self.fake.create_results = [created_ok(), rejected("123052", "customerOrderNo already exists")]
        self.fake.query_result = {"success": True, "data": {"success": True, "code": "0", "data": {
            "sfWaybillNo": "SF1000000001"}}}

        with self.assertRaises(UserError) as caught:
            second.send_to_shipper()

        self.assertIn(first.name, str(caught.exception))
        self.assertFalse(second.carrier_tracking_ref)
        self.assertEqual(first.carrier_tracking_ref, "SF1000000001")

    def test_credentials_never_appear_in_the_error_shown_to_the_user(self):
        self.fake.create_results = [Exception(
            "Network error getting access token: HTTPSConnectionPool(host='api-ifsp.sf.global'): "
            "Max retries exceeded with url: /openapi/api/token"
            "?appKey=TEST-APP-KEY&appSecret=TEST-PROD-SECRET")]
        picking = self.make_picking([(self.plug, 1)])

        with self.assertLogs("odoo.addons.delivery_sf_iuop", level="ERROR") as logged, \
                self.assertRaises(UserError) as caught:
            self.carrier.sf_iuop_send_shipping(picking)

        # Odoo sends traceback.format_exc() - the WHOLE exception chain - to the browser, so the
        # original network error chained behind the UserError must not carry the secrets either.
        chain = "".join(traceback.format_exception(caught.exception))
        shown = str(caught.exception) + "\n".join(logged.output) + chain
        for secret in ("TEST-APP-KEY", "TEST-PROD-SECRET", "TEST-AES-KEY"):
            self.assertNotIn(secret, shown)
        self.assertIn("api-ifsp.sf.global", shown)     # the rest of the diagnosis is kept

    # --- Odoo's own entry points ---------------------------------------------------------------

    def test_odoos_own_send_to_shipper_records_the_tracking_number(self):
        picking = self.make_picking([(self.plug, 2)])

        picking.send_to_shipper()          # what validating a delivery calls

        self.assertEqual(picking.carrier_tracking_ref, "SF1000000001")
        self.assertEqual(picking.sf_iuop_order_no, picking.name)

    def test_the_order_sf_button_books_once_and_refuses_a_second_booking(self):
        picking = self.make_picking([(self.plug, 2)])

        picking.action_sf_iuop_book()
        self.assertEqual(picking.carrier_tracking_ref, "SF1000000001")

        with self.assertRaises(UserError):
            picking.action_sf_iuop_book()
        self.assertEqual(len(self.fake.created), 1)       # SF was called only once
