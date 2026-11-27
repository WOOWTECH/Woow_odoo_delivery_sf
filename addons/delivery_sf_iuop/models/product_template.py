# -*- coding: utf-8 -*-
from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    sf_iuop_ename = fields.Char(
        "English Name for Customs",
        help="English goods name declared to customs on cross-border SF shipments "
             "(e.g. 'Zigbee Gateway'). Required for shipments that leave the country; inside one "
             "country the product name is used when this is empty.")
    sf_iuop_length = fields.Float(
        "Package Length (cm)", digits=(8, 1),
        help="Dimensions of one boxed unit, in centimetres. SF validates the parcel size; when a "
             "product has none a default parcel is declared (never smaller than what is known).")
    sf_iuop_width = fields.Float("Package Width (cm)", digits=(8, 1))
    sf_iuop_height = fields.Float("Package Height (cm)", digits=(8, 1))
