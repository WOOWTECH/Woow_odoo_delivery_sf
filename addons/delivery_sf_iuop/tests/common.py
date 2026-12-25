# -*- coding: utf-8 -*-
"""Shared fixtures. SF's network boundary (the client class) is replaced by a scripted fake;
everything above it - credential handling, payload building, state changes - is real.

All credentials below are obvious placeholders, never real values.
"""
from unittest.mock import patch

from odoo.tests import TransactionCase

CLIENT_PATH = "odoo.addons.delivery_sf_iuop.models.delivery_carrier.SfIuopClient"


def created_ok(waybill="SF1000000001", label="https://iuop.sf.global/label?x=1",
               invoice="https://iuop.sf.global/invoice?x=1"):
    """Shape of a successful IUOP_CREATE_ORDER answer as the client returns it."""
    return {"success": True, "data": {"success": True, "code": "0", "data": {
        "sfWaybillNo": waybill, "labelUrl": label, "invoiceUrl": invoice,
        "routeLabelInfoList": [{"destRouteLabel": "886WA-886", "codingMapping": "WU"}]}}}


def rejected(code, message):
    """SF accepted the call (transport ok) but refused the order (business error)."""
    return {"success": True, "data": {"success": False, "code": code, "msg": message}}


class FakeSf:
    """Stands in for the SF client class: records every call and answers from scripted results."""

    def __init__(self):
        self.reset()

    def reset(self):
        """Forget every call and restore the default scripted answers (run before each test)."""
        self.client_kwargs = []
        self.created, self.cancelled, self.queried = [], [], []
        self.create_results = [created_ok()]
        self.cancel_result = {"success": True, "data": {"success": True, "code": "0",
                                                        "msg": "Executed successfully"}}
        self.query_result = {"success": False, "message": "not scripted"}

    def __call__(self, **kwargs):  # the patched "class": building a client returns this fake
        self.client_kwargs.append(kwargs)
        return self

    def create_order(self, order_data):
        self.created.append(order_data)
        index = min(len(self.created), len(self.create_results)) - 1
        result = self.create_results[index]
        if isinstance(result, Exception):   # e.g. a network error out of the real client
            raise result
        return result

    def cancel_order(self, customer_order_no, customer_code, waybill_no=None):
        self.cancelled.append(dict(order_id=customer_order_no, customer_code=customer_code,
                                   waybill_no=waybill_no))
        if isinstance(self.cancel_result, Exception):
            raise self.cancel_result
        return self.cancel_result

    def query_order(self, customer_order_no, customer_code=None):
        self.queried.append((customer_order_no, customer_code))
        return self.query_result


class SfCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        # A Taiwan site: zh_TW next to English. These tests run without a user language, so what
        # they read is what automatic booking shows there (see _sf_iuop_text_env).
        env["res.lang"]._activate_lang("zh_TW")
        cls.fake = FakeSf()
        patcher = patch(CLIENT_PATH, cls.fake)
        patcher.start()
        cls.addClassCleanup(patcher.stop)

        cls.tw = env.ref("base.tw")
        cls.jp = env.ref("base.jp")
        cls.cn = env.ref("base.cn")
        cls.sender = env["res.partner"].create({
            "name": "WoowTech Test Co", "is_company": True, "country_id": cls.tw.id,
            "street": "陽光街92巷31號1樓", "city": "台北市", "zip": "114", "phone": "0227000000"})
        cls.tw_receiver = cls._partner("王小明", cls.tw, city="新北市", zip="220")
        cls.jp_receiver = cls._partner("田中太郎", cls.jp, street="1-1 Dogenzaka", city="Shibuya",
                                       zip="150-0043", phone="+81 3 1234 5678",
                                       state_id=env.ref("base.state_jp_jp-13").id,     # 東京都
                                       email="tanaka@example.com")
        # The settings that are NOT given are the module's own defaults: SF collects at the door,
        # the sender pays the freight and the duties on the monthly account.
        cls.carrier = env["delivery.carrier"].create({
            "name": "SF IUOP test", "delivery_type": "sf_iuop",
            "product_id": env.ref("delivery.product_product_delivery").id,
            "prod_environment": True,
            "sf_iuop_app_key": "TEST-APP-KEY", "sf_iuop_app_secret": "TEST-PROD-SECRET",
            "sf_iuop_sandbox_app_secret": "TEST-SANDBOX-SECRET", "sf_iuop_aes_key": "TEST-AES-KEY",
            "sf_iuop_customer_code": "TEST-CUSTOMER", "sf_iuop_monthly_card": "TEST-MONTHLY",
            "sf_iuop_sender_id": cls.sender.id})
        # no English name: fine inside one country, the Chinese name stands in
        cls.plug = cls._product("智能插座", None, price=100.0, weight=0.25,
                                origin=cls.tw, hs_code="8536.69")

    def setUp(self):
        super().setUp()
        self.fake.reset()

    @classmethod
    def _partner(cls, name, country, **values):
        base = {"name": name, "country_id": country.id, "street": "中山路1號", "city": "台北市",
                "zip": "100", "phone": "0912345678"}
        base.update(values)
        return cls.env["res.partner"].create(base)

    @classmethod
    def _product(cls, name, english_name, price, weight, origin, hs_code, dims=(0, 0, 0)):
        values = {
            "name": name, "type": "consu", "list_price": price, "weight": weight,
            "country_of_origin": origin.id, "hs_code": hs_code,
            "sf_iuop_length": dims[0], "sf_iuop_width": dims[1], "sf_iuop_height": dims[2]}
        if english_name:
            values["sf_iuop_ename"] = english_name
        return cls.env["product.product"].create(values)

    def make_picking(self, lines, receiver=None, carrier=None, pricelist=None,
                     price_unit=None, discount=0.0, uom=None, taxes=None):
        """Sale order -> confirmed -> its delivery. ``lines`` is [(product, quantity), ...].

        ``price_unit`` overrides the catalogue price on every line; ``discount`` is a percentage;
        ``uom`` sells every line in that unit of measure; ``taxes`` puts those taxes on the lines.
        """
        def line_values(product, quantity):
            values = {
                "product_id": product.id, "product_uom_qty": quantity, "discount": discount,
                "price_unit": product.list_price if price_unit is None else price_unit}
            if uom:
                values["product_uom"] = uom.id
            if taxes is not None:
                values["tax_id"] = [(6, 0, taxes.ids)]
            return (0, 0, values)

        values = {
            "partner_id": (receiver or self.tw_receiver).id,
            "carrier_id": (carrier or self.carrier).id,
            "order_line": [line_values(product, quantity) for product, quantity in lines]}
        if pricelist:
            values["pricelist_id"] = pricelist.id
        order = self.env["sale.order"].create(values)
        order.action_confirm()
        return order.picking_ids
