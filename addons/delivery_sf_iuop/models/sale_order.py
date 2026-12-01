from odoo import models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _sf_iuop_portal_pickings(self):
        self.ensure_one()
        return self.picking_ids.filtered(lambda p: (
            p.sale_id == self and p.company_id == self.company_id
            and p.picking_type_code == 'outgoing' and p.delivery_type == 'sf_iuop'
        )).sorted('id', reverse=True)
