# -*- coding: utf-8 -*-
"""Seam 1 - declaration / payment rules. Pure Python: no Odoo, no database, no network.

Expected values are worked by hand (independent of the code under test).

These run in two places: under Odoo's own runner (BaseCase carries the test tags that make the
runner pick them up) and under tools/run_pure_tests.sh, which has no Odoo at all.
"""
import datetime
import functools
import importlib.util
import pathlib
import unittest

try:
    from odoo.tests import BaseCase
except ImportError:     # the pure runner: no Odoo on the path
    BaseCase = unittest.TestCase

try:
    from .zh_tw import zh
except ImportError:     # the pure runner loads this file as a top-level module
    from zh_tw import zh

_PATH = pathlib.Path(__file__).resolve().parents[1] / "models" / "sf_rules.py"
_spec = importlib.util.spec_from_file_location("sf_rules", _PATH)
sf_rules = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sf_rules)

# The rules answer in English unless they are given a translator; these tests read them the way a
# zh_TW user does, so the Chinese text a Taiwan site shows is pinned word for word.
sf_rules_en = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sf_rules_en)
for _name in ("declaration_items", "create_outcome", "cancel_outcome", "party_problems",
              "iuop_payment", "iuop_tax_payment", "destination_problems"):
    setattr(sf_rules, _name, functools.partial(getattr(sf_rules, _name), _=zh))


def line(**overrides):
    base = dict(name="智能插座", ename="Smart Plug", quantity=3, unit_price=100.0,
                origin_country="TW", hs_code="8536.69", unit_weight_kg=0.25)
    base.update(overrides)
    return base


class EnglishSource(BaseCase):
    def test_without_a_translator_the_rules_answer_in_english(self):
        with self.assertRaises(sf_rules_en.SfRuleError) as caught:
            sf_rules_en.declaration_items([line(quantity=0, unit_price=None)],
                                          sender_country="TW", receiver_country="TW")
        self.assertEqual(caught.exception.problems, [
            "智能插座: the quantity must be a positive whole number (now 0)",
            "智能插座: the declared unit price is missing"])
        self.assertEqual(sf_rules_en.party_problems({"contact": "A"}, "Receiver")[0],
                         "Receiver: the country is missing")
        self.assertEqual(sf_rules_en.create_outcome({"success": False}).detail,
                         "SF request failed: unknown error")

    def test_the_unit_and_company_words_of_sf_are_the_same_in_every_language(self):
        """Protocol data: sent to SF, or compared with an address - never translated."""
        for rules in (sf_rules_en, sf_rules):
            [item] = rules.declaration_items([line()], sender_country="TW", receiver_country="TW")
            self.assertEqual(item["unit"], "個")
            self.assertEqual(rules._COMPANY_WORDS[0], "公司")


class DeclarationItems(BaseCase):
    def test_amount_is_the_unit_price_and_the_total_is_the_sum_of_the_lines(self):
        items = sf_rules.declaration_items(
            [line(quantity=3, unit_price=100.0),
             line(name="閘道器", ename="Gateway", quantity=1, unit_price=250.0)],
            sender_country="TW", receiver_country="TW")

        self.assertEqual([i["amount"] for i in items], [100.0, 250.0])
        self.assertEqual([i["quantity"] for i in items], [3, 1])
        # 3 x 100 + 1 x 250
        self.assertEqual(sf_rules.declared_total(items), 550.0)

    def test_customs_fields_come_from_the_product_not_from_the_sender(self):
        items = sf_rules.declaration_items(
            [line(name="閘道器", ename="Gateway", quantity=3, origin_country="CN",
                  hs_code="8517.62", unit_weight_kg=0.4)],
            sender_country="TW", receiver_country="JP")

        item = items[0]
        self.assertEqual(item["name"], "閘道器")
        self.assertEqual(item["eName"], "Gateway")
        self.assertEqual(item["originCountry"], "CN")   # product origin, not the TW sender
        self.assertEqual(item["hsCode"], "8517.62")
        self.assertEqual(item["unit"], "個")
        # SF's item weight is the weight of ONE unit (单件商品SKU重量), not of the line
        self.assertAlmostEqual(item["weight"], 0.4)

    def test_every_problem_is_reported_at_once_instead_of_being_invented(self):
        lines = [
            line(name="無價商品", unit_price=None),
            line(name="無重量商品", unit_weight_kg=0),
            line(name="無原產地商品", origin_country=None),
        ]

        with self.assertRaises(sf_rules.SfRuleError) as caught:
            sf_rules.declaration_items(lines, sender_country="TW", receiver_country="JP")

        problems = caught.exception.problems
        self.assertEqual(len(problems), 3)
        for name in ("無價商品", "無重量商品", "無原產地商品"):
            self.assertTrue(any(name in problem for problem in problems), name)

    def test_a_delivery_with_no_goods_is_rejected_instead_of_inventing_a_parcel(self):
        with self.assertRaises(sf_rules.SfRuleError) as caught:
            sf_rules.declaration_items([], sender_country="TW", receiver_country="TW")

        self.assertEqual(caught.exception.problems, ["出貨單沒有任何可申報的商品"])

    def test_a_price_of_zero_or_less_is_rejected_because_customs_needs_a_value(self):
        for bad in (0, 0.0, -5):
            with self.assertRaises(sf_rules.SfRuleError, msg=repr(bad)) as caught:
                sf_rules.declaration_items(
                    [line(name="贈品", unit_price=bad)], sender_country="TW", receiver_country="TW")
            self.assertEqual(caught.exception.problems,
                             ["贈品: 申報單價必須大於 0（贈品也要填商品價值）"], bad)

    def test_two_unknown_countries_are_not_a_domestic_shipment(self):
        # blank == blank must not unlock the domestic stand-ins for origin and English name
        with self.assertRaises(sf_rules.SfRuleError) as caught:
            sf_rules.declaration_items([line(name="閘道器", ename=None, origin_country=None)],
                                       sender_country="", receiver_country="")

        self.assertEqual(sorted(caught.exception.problems), sorted([
            "閘道器: 缺少原產地", "閘道器: 缺少英文品名（跨境申報必填）"]))

    def test_an_item_weight_has_two_decimals_and_a_light_item_is_never_weightless(self):
        items = sf_rules.declaration_items(
            [line(name="插座", unit_weight_kg=0.257), line(name="墊片", unit_weight_kg=0.004)],
            sender_country="TW", receiver_country="TW")

        # SF carries two decimals; 4 g would round to 0.00, so the smallest weight it can carry
        self.assertEqual([item["weight"] for item in items], [0.26, 0.01])

    def test_a_domestic_shipment_may_default_the_origin_to_the_sender_country(self):
        items = sf_rules.declaration_items(
            [line(origin_country=None)], sender_country="TW", receiver_country="TW")

        self.assertEqual(items[0]["originCountry"], "TW")

    def test_a_configured_default_weight_stands_in_for_a_product_without_weight(self):
        items = sf_rules.declaration_items(
            [line(quantity=4, unit_weight_kg=0)], sender_country="TW", receiver_country="TW",
            default_unit_weight_kg=0.5)

        self.assertAlmostEqual(items[0]["weight"], 0.5)     # one unit

    def test_a_quantity_must_be_a_positive_whole_number(self):
        for bad in (0, 2.5, -1):
            with self.assertRaises(sf_rules.SfRuleError, msg=repr(bad)) as caught:
                sf_rules.declaration_items(
                    [line(name="插座", quantity=bad)], sender_country="TW", receiver_country="TW")
            self.assertEqual(len(caught.exception.problems), 1, bad)
            self.assertIn("插座", caught.exception.problems[0])
            self.assertIn("數量", caught.exception.problems[0])

    def test_an_english_name_is_required_across_borders_but_not_inside_one_country(self):
        with self.assertRaises(sf_rules.SfRuleError) as caught:
            sf_rules.declaration_items(
                [line(name="閘道器", ename=None)], sender_country="TW", receiver_country="JP")
        self.assertEqual(caught.exception.problems, ["閘道器: 缺少英文品名（跨境申報必填）"])

        items = sf_rules.declaration_items(
            [line(name="閘道器", ename=None)], sender_country="TW", receiver_country="TW")
        self.assertEqual(items[0]["eName"], "閘道器")   # domestic: the Chinese name stands in

    def test_a_quantity_given_as_a_float_is_sent_as_a_whole_number(self):
        # Odoo quantities are floats: 3.0 is fine and is sent as the whole number 3
        items = sf_rules.declaration_items(
            [line(quantity=3.0)], sender_country="TW", receiver_country="TW")
        self.assertEqual(items[0]["quantity"], 3)
        self.assertIsInstance(items[0]["quantity"], int)


def party(**overrides):
    base = dict(contact="王小明", country="TW", address="台北市內湖區陽光街92巷31號1樓",
                phoneNo="0912345678", telNo="", postCode="114", regionFirst="台北市",
                regionSecond="內湖區")
    base.update(overrides)
    return base


class PartyProblems(BaseCase):
    def test_a_complete_party_has_no_problems(self):
        self.assertEqual(sf_rules.party_problems(party(), "收件人"), [])

    def test_a_missing_country_is_reported_and_never_assumed_to_be_taiwan(self):
        self.assertEqual(sf_rules.party_problems(party(country=""), "收件人"),
                         ["收件人: 缺少國家"])

    def test_every_missing_required_field_is_listed_with_the_role_in_a_fixed_order(self):
        problems = sf_rules.party_problems(
            party(phoneNo="", postCode="", address=""), "收件人")

        self.assertEqual(problems, [
            "收件人: 缺少詳細地址", "收件人: 缺少電話", "收件人: 缺少郵遞區號"])

    def test_blank_strings_count_as_missing(self):
        # the carrier builds the address from a format string, so an empty address is "   "
        problems = sf_rules.party_problems(
            party(contact=" ", address="   ", phoneNo=" ", postCode=" "), "收件人")

        self.assertEqual(problems, [
            "收件人: 缺少聯絡人", "收件人: 缺少詳細地址", "收件人: 缺少電話", "收件人: 缺少郵遞區號"])

    def test_a_landline_alone_satisfies_the_phone_requirement(self):
        self.assertEqual(
            sf_rules.party_problems(party(phoneNo="", telNo="02-12345678"), "寄件人"), [])

    def test_both_region_levels_are_mandatory(self):
        self.assertEqual(
            sf_rules.party_problems(party(regionFirst="", regionSecond=""), "寄件人"),
            ["寄件人: 缺少一級區劃（州／省／縣市）", "寄件人: 缺少二級區劃（城市／區）"])
        self.assertEqual(
            sf_rules.party_problems(party(regionFirst=""), "收件人"),
            ["收件人: 缺少一級區劃（州／省／縣市）"])


def sf_answer(business):
    """What the client returns: the transport result wrapping SF's decrypted business result."""
    return {"success": True, "code": "0", "message": "success", "data": business}


class CreateOutcome(BaseCase):
    def test_a_created_order_yields_the_waybill_and_its_documents(self):
        outcome = sf_rules.create_outcome(sf_answer({
            "success": True, "code": "0", "data": {
                "sfWaybillNo": "SF1000000001", "labelUrl": "https://sf/label",
                "invoiceUrl": "https://sf/invoice",
                "routeLabelInfoList": [{"destRouteLabel": "886WA-886", "codingMapping": "WU"}]}}))

        self.assertEqual(outcome.status, "created")
        self.assertEqual(outcome.waybill, "SF1000000001")
        self.assertEqual(outcome.label_url, "https://sf/label")
        self.assertEqual(outcome.invoice_url, "https://sf/invoice")
        self.assertEqual(outcome.route_label, "886WA-886")
        self.assertEqual(outcome.coding, "WU")

    def test_a_business_rejection_carries_sfs_code_and_message(self):
        outcome = sf_rules.create_outcome(sf_answer(
            {"success": False, "code": "124052", "msg": "Receiver address is required."}))

        self.assertEqual(outcome.status, "rejected")
        self.assertIn("124052", outcome.detail)
        self.assertIn("Receiver address is required.", outcome.detail)
        self.assertIsNone(outcome.waybill)

    def test_a_transport_failure_carries_the_message(self):
        outcome = sf_rules.create_outcome(
            {"success": False, "code": "401", "message": "token invalid"})

        self.assertEqual(outcome.status, "failed")
        self.assertIn("token invalid", outcome.detail)

    def test_a_reused_customer_order_number_is_recognised(self):
        outcome = sf_rules.create_outcome(sf_answer(
            {"success": False, "code": "123052", "msg": "customerOrderNo already exists"}))

        self.assertEqual(outcome.status, "duplicate")
        self.assertIn("123052", outcome.detail)

    def test_the_other_duplicate_code_is_recognised_too(self):
        outcome = sf_rules.create_outcome(sf_answer(
            {"success": False, "code": "123198", "msg": "customer order number or waybill exists"}))

        self.assertEqual(outcome.status, "duplicate")

    def test_an_accepted_order_without_a_waybill_is_not_a_created_shipment(self):
        for answer in (sf_answer({"success": True, "code": "0", "data": {}}),
                       sf_answer({"success": True, "code": "0", "data": {"sfWaybillNo": ""}}),
                       sf_answer({"success": True, "code": "0"}),
                       sf_answer({"raw_encrypted": "xx"})):
            outcome = sf_rules.create_outcome(answer)
            self.assertEqual(outcome.status, "no_waybill", answer)
            self.assertIsNone(outcome.waybill)


class Redact(BaseCase):
    def test_every_secret_is_masked_wherever_it_appears(self):
        # requests puts the whole URL, query string included, into its network errors
        text = ("Max retries exceeded with url: /openapi/api/token?appKey=KEY123&appSecret=SECRET456"
                " (retry with SECRET456)")

        self.assertEqual(
            sf_rules.redact(text, ["SECRET456", "KEY123"]),
            "Max retries exceeded with url: /openapi/api/token?appKey=***&appSecret=***"
            " (retry with ***)")

    def test_blank_secrets_are_ignored_instead_of_masking_everything(self):
        self.assertEqual(sf_rules.redact("abc", ["", None, "b"]), "a***c")
        self.assertEqual(sf_rules.redact("abc", [None, ""]), "abc")


class FindWaybill(BaseCase):
    def test_the_waybill_is_found_wherever_sf_nests_it(self):
        nested = {"success": True, "data": {"success": True,
                  "data": {"sfWaybillNo": "SF0000000001", "customerOrderNo": "WH/OUT/00001"}}}
        in_a_list = {"success": True, "data": {"data": [{"sfWaybillNo": "SF0000000002"}]}}

        self.assertEqual(sf_rules.find_waybill(nested), "SF0000000001")
        self.assertEqual(sf_rules.find_waybill(in_a_list), "SF0000000002")

    def test_a_blank_or_missing_waybill_is_none(self):
        self.assertIsNone(sf_rules.find_waybill({"success": True, "data": {"data": {"sfWaybillNo": ""}}}))
        self.assertIsNone(sf_rules.find_waybill({"success": False, "message": "not found"}))


class CancelOutcome(BaseCase):
    """Response shapes seen against SF: transport result wraps the decrypted business result."""

    def test_only_an_explicit_business_success_confirms_the_cancellation(self):
        confirmed, detail = sf_rules.cancel_outcome(
            {"success": True, "data": {"success": True, "code": "0", "msg": "Executed successfully"}})

        self.assertTrue(confirmed)
        self.assertEqual(detail, "")

    def test_a_business_rejection_is_not_a_cancellation_and_carries_sfs_code_and_message(self):
        confirmed, detail = sf_rules.cancel_outcome(
            {"success": True,
             "data": {"success": False, "code": "123146", "msg": "The customer code is required."}})

        self.assertFalse(confirmed)
        self.assertIn("123146", detail)
        self.assertIn("The customer code is required.", detail)

    def test_a_transport_failure_is_not_a_cancellation(self):
        confirmed, detail = sf_rules.cancel_outcome(
            {"success": False, "code": "401", "message": "token invalid"})

        self.assertFalse(confirmed)
        self.assertIn("token invalid", detail)

    def test_an_unreadable_response_is_not_treated_as_success(self):
        for unreadable in ({"success": True, "data": {"raw_encrypted": "xx"}},
                           {"success": True, "data": {}},
                           {"success": True}):
            confirmed, detail = sf_rules.cancel_outcome(unreadable)
            self.assertFalse(confirmed, unreadable)
            self.assertIn("無法確認", detail)


class IuopPayment(BaseCase):
    """Who pays the freight: 'monthly' (sender, monthly account), 'cash' (sender, settled at pick-up)
    or 'receiver'. IUOP's own payMethod is 1 sender, 2 receiver, 3 THIRD party."""

    def test_monthly_settlement_is_sender_pays_with_the_monthly_card(self):
        self.assertEqual(sf_rules.iuop_payment("monthly", "MC-1"), ("1", "MC-1"))

    def test_receiver_pays_never_carries_the_senders_monthly_card(self):
        self.assertEqual(sf_rules.iuop_payment("receiver", "MC-1"), ("2", None))

    def test_cash_settlement_is_sender_pays_and_never_attaches_a_card(self):
        self.assertEqual(sf_rules.iuop_payment("cash", "MC-1"), ("1", None))
        self.assertEqual(sf_rules.iuop_payment("cash", ""), ("1", None))

    def test_monthly_settlement_without_a_card_is_rejected(self):
        with self.assertRaises(sf_rules.SfRuleError):
            sf_rules.iuop_payment("monthly", "")

    def test_an_unknown_choice_is_rejected_rather_than_treated_as_cash(self):
        with self.assertRaises(sf_rules.SfRuleError):
            sf_rules.iuop_payment("barter", "MC-1")


class IuopTaxPayment(BaseCase):
    """Duties and taxes: 'sender' (settled on the monthly card, so one is required) or 'receiver'."""

    def test_receiver_pays_the_tax_without_any_card(self):
        self.assertEqual(sf_rules.iuop_tax_payment("receiver", "MC-1"), ("2", None))

    def test_sender_pays_the_tax_with_the_monthly_card(self):
        self.assertEqual(sf_rules.iuop_tax_payment("sender", "MC-1"), ("1", "MC-1"))

    def test_sender_pays_the_tax_without_a_card_is_rejected(self):
        with self.assertRaises(sf_rules.SfRuleError):
            sf_rules.iuop_tax_payment("sender", "")

    def test_a_domestic_shipment_has_no_duties_so_the_receiver_is_named_without_a_card(self):
        # SF: 非跨境订单或无税金产生时选择收方现金支付即可
        self.assertEqual(sf_rules.iuop_tax_payment("sender", "MC-1", domestic=True), ("2", None))
        self.assertEqual(sf_rules.iuop_tax_payment("sender", "", domestic=True), ("2", None))

    def test_an_unknown_payer_is_rejected_rather_than_assumed(self):
        with self.assertRaises(sf_rules.SfRuleError):
            sf_rules.iuop_tax_payment("somebody", "MC-1")


class ParcelDimensions(BaseCase):
    def test_parcel_size_stacks_the_heights_and_takes_the_widest_footprint(self):
        parcel = sf_rules.parcel_dimensions_cm([
            dict(length_cm=25, width_cm=15, height_cm=10, quantity=2),
            dict(length_cm=20, width_cm=30, height_cm=5, quantity=1),
        ])

        # length max(25, 20), width max(15, 30), height 2 x 10 + 1 x 5
        self.assertEqual(parcel, (25.0, 30.0, 25.0))

    def test_the_default_parcel_size_is_used_when_any_product_lacks_dimensions(self):
        parcel = sf_rules.parcel_dimensions_cm([
            dict(length_cm=25, width_cm=15, height_cm=10, quantity=1),
            dict(length_cm=0, width_cm=0, height_cm=0, quantity=1),
        ])

        self.assertEqual(parcel, (30.0, 20.0, 15.0))

    def test_a_product_without_dimensions_never_shrinks_the_parcel_below_what_is_known(self):
        parcel = sf_rules.parcel_dimensions_cm([
            dict(length_cm=60, width_cm=40, height_cm=40, quantity=1),
            dict(length_cm=0, width_cm=0, height_cm=0, quantity=1),
        ])

        # the default parcel (30 x 20 x 15) is smaller than the known product on every side
        self.assertEqual(parcel, (60.0, 40.0, 40.0))


if __name__ == "__main__":
    unittest.main()


class ParcelWeight(BaseCase):
    def test_the_parcel_weight_is_every_unit_counted_to_two_decimals(self):
        lines = [line(quantity=3, unit_weight_kg=0.25), line(name="墊片", quantity=1, unit_weight_kg=0.1)]

        # 3 x 0.25 + 1 x 0.1 = 0.85 kg
        self.assertEqual(sf_rules.parcel_weight_kg(lines), 0.85)

    def test_the_parcel_weight_uses_the_default_for_a_product_without_weight(self):
        self.assertEqual(
            sf_rules.parcel_weight_kg([line(quantity=4, unit_weight_kg=0)], default_unit_weight_kg=0.5),
            2.0)

    def test_the_parcel_weight_has_no_float_artefacts(self):
        lines = [line(quantity=1, unit_weight_kg=0.1), line(name="墊片", quantity=1, unit_weight_kg=0.2)]

        self.assertEqual(sf_rules.parcel_weight_kg(lines), 0.3)     # not 0.30000000000000004


def receiver(**overrides):
    base = dict(contact="田中太郎", company="", country="JP", address="Tokyo Shibuya 1-1",
                email="tanaka@example.com", certType="", certCardNo="", regionFifth="", regionSixth="")
    base.update(overrides)
    return base


def sender(**overrides):
    base = dict(contact="WoowTech", company="WoowTech Co.", country="TW",
                address="台北市 內湖區 陽光街92巷31號1樓")
    base.update(overrides)
    return base


class DestinationProblems(BaseCase):
    """What a destination asks for on top of the plain fields (SF's IUOP_CREATE_ORDER spec)."""

    def test_a_plain_shipment_inside_taiwan_asks_for_nothing_more(self):
        self.assertEqual(sf_rules.destination_problems(
            sender(), receiver(country="TW", email="")), [])

    def test_japan_vietnam_and_indonesia_require_the_receivers_email(self):
        for country in ("JP", "VN", "ID"):
            problems = sf_rules.destination_problems(
                sender(), receiver(country=country, email="", certType="029", certCardNo="1"))
            self.assertIn("收件人: 寄往 %s 必須有收件人 Email" % country, problems)

    def test_korea_requires_the_customs_code_and_the_road_and_building(self):
        self.assertEqual(sf_rules.destination_problems(sender(), receiver(country="KR")), [
            "收件人: 寄往 KR 必須有證件類型與號碼（韓國個人清關編碼）",
            "收件人: 寄往 KR 必須有道路名（regionFifth）",
            "收件人: 寄往 KR 必須有建築編號（regionSixth）"])
        self.assertEqual(sf_rules.destination_problems(sender(), receiver(
            country="KR", certType="016", certCardNo="P123456789012",
            regionFifth="Teheran-ro", regionSixth="152")), [])

    def test_indonesia_requires_an_identity_document(self):
        self.assertEqual(
            sf_rules.destination_problems(sender(), receiver(country="ID")),
            ["收件人: 寄往 ID 必須有證件類型與號碼"])

    def test_an_address_bound_for_japan_must_not_name_a_company(self):
        problems = sf_rules.destination_problems(
            sender(address="台北市 內湖區 某某股份有限公司"), receiver(address="Shibuya ABC Co.,Ltd."))

        self.assertEqual(problems, [
            "寄件人: 寄往日本的詳細地址不能含「公司」或 Co.Ltd（會影響清關）",
            "收件人: 寄往日本的詳細地址不能含「公司」或 Co.Ltd（會影響清關）"])

    def test_an_underscore_in_the_senders_name_company_or_address_is_refused(self):
        problems = sf_rules.destination_problems(
            sender(contact="Woow_Tech", company="Woow_Co", address="Lane_1"), receiver(country="TW"))

        self.assertEqual(len(problems), 3)
        self.assertTrue(all("底線" in problem for problem in problems))


class PickupAppointment(BaseCase):
    """When SF is asked to collect at the door, it needs a time: 'yyyy-MM-dd HH:mm'."""

    def appointment(self, now):
        return sf_rules.pickup_appointment(datetime.datetime(*now), hour=15.0)

    def test_today_when_there_is_still_an_hour_to_go(self):
        self.assertEqual(self.appointment((2026, 11, 25, 10, 0)), "2026-11-25 15:00")   # Wednesday

    def test_the_next_working_day_when_it_is_too_late_today(self):
        self.assertEqual(self.appointment((2026, 11, 25, 14, 30)), "2026-11-26 15:00")

    def test_a_weekend_moves_to_monday(self):
        self.assertEqual(self.appointment((2026, 11, 27, 16, 0)), "2026-11-30 15:00")   # Friday late
        self.assertEqual(self.appointment((2026, 11, 28, 9, 0)), "2026-11-30 15:00")    # Saturday

    def test_a_half_hour_is_kept(self):
        self.assertEqual(sf_rules.pickup_appointment(
            datetime.datetime(2026, 11, 25, 8, 0), hour=13.5), "2026-11-25 13:30")
