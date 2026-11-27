# -*- coding: utf-8 -*-
"""Seam 5 - installation defaults and who may see the SF credentials.

(That the module installs on a fresh database with nothing but Odoo's own addons is shown by this
suite running at all: tools/odoo.sh puts no other addon on the path.)
"""
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import SfCase

CREDENTIAL_FIELDS = (
    "sf_iuop_app_key", "sf_iuop_app_secret", "sf_iuop_sandbox_app_secret", "sf_iuop_aes_key",
    "sf_iuop_customer_code", "sf_iuop_monthly_card")


@tagged("post_install", "-at_install")
class TestInstallAndAccess(SfCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        def user(login, *group_xmlids):
            return cls.env["res.users"].with_context(no_reset_password=True).create({
                "name": login, "login": login, "email": login,
                "groups_id": [(6, 0, [cls.env.ref(x).id for x in group_xmlids])]})

        # inventory rights only, as warehouse staff have: no sales access at all
        cls.packer = user("packer@example.com", "base.group_user", "stock.group_stock_user")
        cls.stock_manager = user("manager@example.com", "base.group_user", "stock.group_stock_manager")

    def test_the_module_depends_on_odoos_own_delivery_modules_only(self):
        module = self.env["ir.module.module"].search([("name", "=", "delivery_sf_iuop")])

        self.assertEqual(set(module.dependencies_id.mapped("name")), {"stock_delivery", "sale_stock"})

    def test_credentials_are_hidden_from_warehouse_users_but_not_from_stock_managers(self):
        as_packer = self.carrier.with_user(self.packer)
        for field in CREDENTIAL_FIELDS:
            with self.assertRaises(AccessError, msg=field):
                as_packer[field]

        as_manager = self.carrier.with_user(self.stock_manager)
        self.assertEqual(as_manager.sf_iuop_app_key, "TEST-APP-KEY")
        self.assertEqual(as_manager.sf_iuop_aes_key, "TEST-AES-KEY")

    def test_the_carrier_form_offers_the_credentials_to_stock_managers_only(self):
        form_id = self.env.ref("delivery.view_delivery_carrier_form").id

        def arch_for(user):
            return self.env["delivery.carrier"].with_user(user).get_view(form_id)["arch"]

        manager_form, packer_form = arch_for(self.stock_manager), arch_for(self.packer)
        for field in ("sf_iuop_app_key", "sf_iuop_aes_key", "sf_iuop_customer_code"):
            self.assertIn('name="%s"' % field, manager_form)
            self.assertNotIn('name="%s"' % field, packer_form)
        self.assertIn('name="sf_iuop_pickup_type"', packer_form)   # the plain settings are not secret

    def test_a_warehouse_user_can_still_book_and_cancel_a_shipment(self):
        picking = self.make_picking([(self.plug, 1)]).with_user(self.packer)

        # Every click is its own request with a cold cache; a warm cache would let the packer
        # read what the setup code cached, and hide a missing access right.
        self.env.invalidate_all()
        picking.send_to_shipper()
        self.assertEqual(picking.carrier_tracking_ref, "SF1000000001")
        self.assertEqual(self.fake.created[0]["declaredValue"], 100.0)
        self.assertEqual(self.fake.created[0]["paymentInfo"]["payMonthCard"], "TEST-MONTHLY")

        self.env.invalidate_all()
        picking.cancel_shipment()
        self.assertFalse(picking.carrier_tracking_ref)
        self.assertEqual(self.fake.cancelled[0]["customer_code"], "TEST-CUSTOMER")

    def test_a_new_sf_carrier_follows_the_woowtech_policy_by_default(self):
        carrier = self.env["delivery.carrier"].create({
            "name": "fresh SF", "delivery_type": "sf_iuop",
            "product_id": self.env.ref("delivery.product_product_delivery").id})

        self.assertEqual(carrier.sf_iuop_pickup_type, "1")         # SF collects at the door
        self.assertEqual(carrier.sf_iuop_freight_payment, "monthly")   # we pay the freight ...
        self.assertEqual(carrier.sf_iuop_tax_payer, "sender")      # ... and the duties

    def test_the_pre_created_carrier_waits_for_a_person_before_booking_real_shipments(self):
        # noupdate data: this is the state of a database INSTALLED from this version. An upgraded
        # database keeps whatever its carrier was set to, on purpose (see the go-live manual).
        carrier = self.env.ref("delivery_sf_iuop.carrier_sf_iuop")

        self.assertEqual(
            carrier.integration_level, "rate",
            "validating a delivery must not create real SF shipments until someone chooses to; "
            "the test database must be one installed from this version of the module")
        self.assertEqual(carrier.delivery_type, "sf_iuop")
