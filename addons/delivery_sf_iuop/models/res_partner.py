# -*- coding: utf-8 -*-
from odoo import fields, models

# SF's identity document types (appendix '證件類型聲明'), the ones a WoowTech receiver can need
CERT_TYPES = [
    ('001', '001 ID card'),
    ('002', '002 Passport'),
    ('009', '009 Taiwan company number'),
    ('016', '016 Korean personal customs clearance code (PCCC)'),
    ('017', '017 Korean company customs clearance code'),
    ('029', '029 Indonesian ID card'),
    ('034', '034 Indonesian tax number'),
    ('100', '100 Other document'),
]


class ResPartner(models.Model):
    _inherit = 'res.partner'

    sf_iuop_cert_type = fields.Selection(
        CERT_TYPES, string="Customs ID Type",
        help="SF requires an identity document for cross-border receivers in Korea and Indonesia "
             "(Korea: the personal customs clearance code, PCCC).")
    sf_iuop_cert_no = fields.Char("Customs ID Number")
    sf_iuop_road = fields.Char(
        "Road Name (Korea)", help="Korean addresses: the road name (SF regionFifth).")
    sf_iuop_building = fields.Char(
        "Building Number (Korea)", help="Korean addresses: the building number (SF regionSixth).")
