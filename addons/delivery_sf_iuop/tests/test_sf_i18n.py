# -*- coding: utf-8 -*-
"""English source, zh_TW translation: which language a message is in, and that SF never notices."""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import SfCase, rejected
from .zh_tw import TERMS


@tagged("post_install", "-at_install")
class TestLanguages(SfCase):
    def refusal(self, **context):
        """The text a user reads when the receiver of a new delivery has no phone number."""
        receiver = self._partner("林小姐", self.tw, phone=False, mobile=False)
        picking = self.make_picking([(self.plug, 1)], receiver=receiver)
        with self.assertRaises(UserError) as caught:
            self.carrier.with_context(**context).sf_iuop_send_shipping(picking.with_context(**context))
        return str(caught.exception)

    def test_messages_follow_the_language_of_the_user(self):
        self.assertIn("Receiver: the phone number is missing", self.refusal(lang="en_US"))
        self.assertIn("收件人: 缺少電話", self.refusal(lang="zh_TW"))

    def test_without_a_user_language_a_site_with_chinese_answers_in_chinese(self):
        # the company contact is still on English: a new Taiwan database looks like this
        self.env.company.partner_id.lang = "en_US"
        others = self.env["res.lang"].search([("code", "not in", ("en_US", "zh_TW"))])
        self.assertFalse(others, "this test needs a database with zh_TW as its only other language")
        self.assertIn("收件人: 缺少電話", self.refusal())
        self.assertIn("無法建立", self.refusal())

    def test_without_chinese_the_site_answers_in_english(self):
        with patch.object(type(self.env["res.lang"]), "get_installed",
                          return_value=[("en_US", "English (US)")]):
            self.assertIn("Receiver: the phone number is missing", self.refusal())

    def test_the_cancel_and_order_answers_are_translated_around_sfs_own_words(self):
        self.fake.create_results = [rejected("124052", "Receiver address is required.")]
        picking = self.make_picking([(self.plug, 1)])
        for lang, text in (("en_US", "SF refused the order [124052]: Receiver address is required."),
                           ("zh_TW", "順豐拒絕建單 [124052]: Receiver address is required.")):
            with self.assertRaises(UserError) as caught:
                self.carrier.with_context(lang=lang).sf_iuop_send_shipping(picking)
            self.assertIn(text, str(caught.exception))

    def test_the_order_sent_to_sf_does_not_depend_on_the_language(self):
        picking = self.make_picking([(self.plug, 2)])
        orders = []
        for context in ({}, {"lang": "en_US"}, {"lang": "zh_TW"}):
            order, problems = self.carrier.with_context(**context)._sf_iuop_build_order(
                picking.with_context(**context))
            self.assertEqual(problems, [])
            orders.append(order)
        self.assertEqual(orders[0]["parcelInfoList"][0]["unit"], "個")
        self.assertEqual(orders[0], orders[1])
        self.assertEqual(orders[0], orders[2])

    def test_every_term_has_a_chinese_text(self):
        self.assertGreater(len(TERMS), 200)
        self.assertEqual([source for source, text in TERMS.items() if not text], [])
