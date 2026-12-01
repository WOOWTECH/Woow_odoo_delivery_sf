from odoo import exceptions, http
from odoo.addons.sale.controllers.portal import CustomerPortal
from odoo.http import request


class SfCustomerPortal(CustomerPortal):
    def _sf_delivery_access(self, order_id, picking_id, access_token):
        order = self._document_check_access('sale.order', order_id, access_token=access_token)
        picking = order._sf_iuop_portal_pickings().filtered(lambda p: p.id == picking_id)
        if not picking:
            raise exceptions.AccessError('Delivery unavailable')
        return order, picking

    @http.route('/my/orders/<int:order_id>/sf-deliveries/<int:picking_id>',
                type='http', auth='public', website=True, methods=['GET'], sitemap=False)
    def sf_delivery(self, order_id, picking_id, access_token=None, **kw):
        try:
            order, picking = self._sf_delivery_access(order_id, picking_id, access_token)
        except (exceptions.AccessError, exceptions.MissingError):
            return request.not_found()
        response = request.render('delivery_sf_iuop.portal_delivery', {
            'sale_order': order, 'shipment': picking._sf_iuop_portal_info(access_token),
            'order_url': order.get_portal_url() if access_token else '/my/orders/%s' % order.id,
            'page_name': 'order',
        })
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    @http.route('/my/orders/<int:order_id>/sf-deliveries/<int:picking_id>/pdf',
                type='http', auth='public', website=True, methods=['GET'], sitemap=False)
    def sf_delivery_pdf(self, order_id, picking_id, access_token=None, **kw):
        try:
            order, picking = self._sf_delivery_access(order_id, picking_id, access_token)
        except (exceptions.AccessError, exceptions.MissingError):
            return request.not_found()
        pdf = request.env['ir.actions.report'].sudo()._render_qweb_pdf(
            'stock.action_report_delivery', picking.ids)[0]
        return request.make_response(pdf, headers=[('Content-Type', 'application/pdf'),
            ('Content-Length', len(pdf)), ('Cache-Control', 'private, no-store'),
            ('Referrer-Policy', 'no-referrer')])
