# -*- coding: utf-8 -*-
from odoo import _, fields, models
from odoo.exceptions import UserError


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    sf_iuop_order_no = fields.Char("SF Order No.", copy=False, readonly=True)
    sf_iuop_label_url = fields.Char("SF Label URL", copy=False, readonly=True)
    sf_iuop_invoice_url = fields.Char("SF Invoice URL", copy=False, readonly=True)
    sf_iuop_cancel_count = fields.Integer("SF Cancel Count", copy=False, default=0)

    def action_sf_iuop_book(self):
        """The 'Order SF' button: book the shipment now instead of waiting for the delivery to be
        validated (validating books it automatically when the carrier is set to create shipments)."""
        for picking in self:
            if picking.carrier_tracking_ref:
                raise UserError(_("This delivery already has a tracking number (%s). "
                                  "Cancel the existing shipment first.") % picking.carrier_tracking_ref)
        for picking in self:
            picking.send_to_shipper()
