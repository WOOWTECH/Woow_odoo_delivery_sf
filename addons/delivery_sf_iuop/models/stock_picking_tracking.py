from datetime import timedelta
import logging
import re
from urllib.parse import urlencode

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .sf_tracking import TrackingUnavailable, tracking_events

_logger = logging.getLogger(__name__)
STAFF = 'stock.group_stock_user'


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    sf_iuop_tracking_events = fields.Json('SF Tracking Events', copy=False, readonly=True, groups=STAFF)
    sf_iuop_tracking_waybill = fields.Char('SF Tracking Waybill', copy=False, readonly=True, groups=STAFF)
    sf_iuop_tracking_checked_at = fields.Datetime('SF Tracking Checked On', copy=False, readonly=True, groups=STAFF)
    sf_iuop_tracking_updated_at = fields.Datetime('SF Tracking Updated On', copy=False, readonly=True, groups=STAFF)
    sf_iuop_tracking_result = fields.Selection([
        ('ok', 'SF tracking received'), ('empty', 'No SF tracking yet'),
        ('unavailable', 'Tracking temporarily unavailable, please check the SF website'),
    ], string='SF Tracking Result', copy=False, readonly=True, groups=STAFF)

    def write(self, values):
        # Prevent an old parcel's events from surviving a replacement/cancellation.
        identity = {'carrier_tracking_ref', 'carrier_id', 'partner_id',
                    'sf_iuop_receiver_phone', 'sf_iuop_receiver_mode'}
        self.check_access('write')
        changed = self.browse()
        for picking in self:
            if any((picking[name].id if self._fields[name].type == 'many2one' else picking[name])
                   != (values[name] or False) for name in identity.intersection(values)):
                changed |= picking
        result = super().write(values)
        if changed:
            super(StockPicking, changed.sudo()).write({
                'sf_iuop_tracking_events': False, 'sf_iuop_tracking_waybill': False,
                'sf_iuop_tracking_checked_at': False, 'sf_iuop_tracking_updated_at': False,
                'sf_iuop_tracking_result': False,
            })
        return result

    def action_sf_iuop_refresh_tracking(self):
        if not self.env.user.has_group(STAFF):
            raise AccessError(_("Only inventory staff can synchronise SF tracking."))
        self.check_access('write')
        for picking in self:
            if (picking.delivery_type != 'sf_iuop' or picking.picking_type_code != 'outgoing'
                    or picking.state == 'cancel' or not picking.carrier_tracking_ref):
                raise UserError(_(
                    "Choose an outgoing transfer that has an SF waybill number and is not cancelled."))
            picking._sf_iuop_refresh_tracking()
        return True

    def _sf_iuop_refresh_tracking(self):
        self.ensure_one()
        now = fields.Datetime.now()
        if self.sf_iuop_tracking_checked_at and self.sf_iuop_tracking_checked_at > now - timedelta(minutes=30):
            return
        carrier = self.carrier_id.sudo()
        waybill = self.carrier_tracking_ref
        phone = (self.sf_iuop_receiver_phone if self.sf_iuop_receiver_mode == 'custom'
                 else self.partner_id.phone or self.partner_id.mobile or '')
        phone = re.sub(r'\D', '', phone or '')
        values = {'sf_iuop_tracking_checked_at': now}
        try:
            if len(phone) < 4 or carrier._sf_iuop_missing_settings():
                raise TrackingUnavailable('configuration')
            events = tracking_events(carrier._sf_iuop_client().query_tracking(waybill, phone[-4:]), waybill)
            values.update(sf_iuop_tracking_events=events, sf_iuop_tracking_waybill=waybill,
                          sf_iuop_tracking_result='ok' if events else 'empty',
                          sf_iuop_tracking_updated_at=now)
        except Exception as error:  # SF/network/malformed responses must not break the order portal
            _logger.warning('SF tracking unavailable for picking %s (%s)', self.id, type(error).__name__)
            values['sf_iuop_tracking_result'] = 'unavailable'
        self.sudo().write(values)

    @api.model
    def _cron_sf_iuop_tracking(self):
        now = fields.Datetime.now()
        # Opt-in only: SF documents this API as a supplement to route notifications.
        # Old failed queries go last; one unavailable carrier call is retried after 12 hours.
        picks = self.search([
            ('delivery_type', '=', 'sf_iuop'), ('carrier_id.sf_iuop_tracking_sync', '=', True),
            ('picking_type_code', '=', 'outgoing'), ('state', '!=', 'cancel'),
            ('carrier_tracking_ref', '!=', False), ('create_date', '>=', now - timedelta(days=90)),
            '|', ('sf_iuop_tracking_checked_at', '=', False),
            ('sf_iuop_tracking_checked_at', '<', now - timedelta(hours=12)),
        ], order='sf_iuop_tracking_checked_at asc, id', limit=20)
        for picking in picks:
            with self.env.cr.savepoint():
                picking._sf_iuop_refresh_tracking()

    def _sf_iuop_portal_info(self, access_token=None):
        """Private presentation boundary; called only for an authorized order's picking.

        No stock ACL is added for anonymous/portal users and no SF request happens here.
        """
        self.ensure_one()
        picking = self.sudo()
        token_query = '?' + urlencode({'access_token': access_token}) if access_token else ''
        base = '/my/orders/%s/sf-deliveries/%s' % (picking.sale_id.id, picking.id)
        custom = picking.sf_iuop_receiver_mode == 'custom'
        partner = picking.partner_id
        receiver = picking.sf_iuop_receiver_name if custom else partner.name
        address = ' '.join(filter(None, (
            picking.sf_iuop_receiver_country_id.name, picking.sf_iuop_receiver_state_id.name,
            picking.sf_iuop_receiver_city, picking.sf_iuop_receiver_street,
            picking.sf_iuop_receiver_street2, picking.sf_iuop_receiver_zip,
        ))) if custom else partner.contact_address
        events = (picking.sf_iuop_tracking_events or []) if (
            picking.sf_iuop_tracking_waybill == picking.carrier_tracking_ref
            and picking.state != 'cancel') else []
        warehouse = (_('Cancelled') if picking.state == 'cancel' else
                     _('Shipped from the warehouse') if picking.state == 'done' else _('Preparing'))
        return {
            'name': picking.name, 'warehouse_status': warehouse,
            'cancelled': picking.state == 'cancel',
            'waybill': picking.carrier_tracking_ref if picking.state != 'cancel' else False,
            'tracking_url': picking.carrier_id.sf_iuop_get_tracking_link(picking) if picking.state != 'cancel' and picking.carrier_tracking_ref else False,
            'receiver': receiver, 'address': address,
            'detail_url': base + token_query, 'pdf_url': base + '/pdf' + token_query,
            'events': events, 'result': picking.sf_iuop_tracking_result,
            'checked_at': picking.sf_iuop_tracking_checked_at,
            'updated_at': picking.sf_iuop_tracking_updated_at,
            'lines': [{'name': m.product_id.display_name,
                       'quantity': m.quantity if picking.state == 'done' else m.product_uom_qty,
                       'unit': m.product_uom.name}
                      for m in picking.move_ids_without_package if m.state != 'cancel'],
        }
