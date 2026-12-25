# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .res_partner import CERT_TYPES


RECEIVER_FIELDS = (
    'sf_iuop_receiver_mode', 'sf_iuop_receiver_name', 'sf_iuop_receiver_phone',
    'sf_iuop_receiver_kind', 'sf_iuop_receiver_company', 'sf_iuop_receiver_country_id',
    'sf_iuop_receiver_state_id', 'sf_iuop_receiver_city', 'sf_iuop_receiver_zip',
    'sf_iuop_receiver_street', 'sf_iuop_receiver_street2', 'sf_iuop_receiver_email',
    'sf_iuop_receiver_cert_type', 'sf_iuop_receiver_cert_no',
    'sf_iuop_receiver_road', 'sf_iuop_receiver_building',
)


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    sf_iuop_order_no = fields.Char("SF Order No.", copy=False, readonly=True)
    sf_iuop_label_url = fields.Char("SF Label URL", copy=False, readonly=True)
    sf_iuop_invoice_url = fields.Char("SF Invoice URL", copy=False, readonly=True)
    sf_iuop_cancel_count = fields.Integer("SF Cancel Count", copy=False, default=0)

    # These values belong to ONE delivery. Never create/write a res.partner for them.
    sf_iuop_receiver_mode = fields.Selection([
        ('delivery', 'Use the delivery address of this transfer'), ('custom', 'Custom address for this transfer only'),
    ], string='SF Receiver Address Source', default='delivery', required=True,
        help="The custom address is used only for this SF shipment and the printed delivery slip; it "
             "never creates or changes a customer contact.")
    sf_iuop_receiver_name = fields.Char('Actual Receiver')
    sf_iuop_receiver_phone = fields.Char('Receiver Phone')
    sf_iuop_receiver_kind = fields.Selection([
        ('person', 'Individual'), ('company', 'Company'),
    ], string='Receiver Type', default='person', required=True)
    sf_iuop_receiver_company = fields.Char('Actual Receiving Company')
    sf_iuop_receiver_country_id = fields.Many2one('res.country', string='Receiver Country')
    sf_iuop_receiver_country_code = fields.Char(
        'Receiver Country Code', related='sf_iuop_receiver_country_id.code')
    sf_iuop_receiver_state_id = fields.Many2one('res.country.state', string='State / Province')
    sf_iuop_receiver_city = fields.Char('City / District')
    sf_iuop_receiver_zip = fields.Char('Postal Code')
    sf_iuop_receiver_street = fields.Char('Street / House Number')
    sf_iuop_receiver_street2 = fields.Char('Floor / Building / Other Address Details')
    sf_iuop_receiver_email = fields.Char('Receiver Email')
    sf_iuop_receiver_cert_type = fields.Selection(CERT_TYPES, string='Receiver Customs ID Type')
    sf_iuop_receiver_cert_no = fields.Char('Receiver Customs ID Number')
    sf_iuop_receiver_road = fields.Char('Korean Road Name')
    sf_iuop_receiver_building = fields.Char('Korean Building Number')
    sf_iuop_receiver_locked = fields.Boolean(
        'SF Receiver Details Locked', compute='_compute_sf_iuop_receiver_locked')
    sf_iuop_receiver_preview = fields.Text('SF Receiver Details for This Shipment', compute='_compute_sf_iuop_receiver_preview')

    @api.depends('state', 'delivery_type', 'carrier_tracking_ref', 'sf_iuop_order_no')
    def _compute_sf_iuop_receiver_locked(self):
        for picking in self:
            picking.sf_iuop_receiver_locked = (
                picking.state in ('done', 'cancel')
                or bool(picking.delivery_type == 'sf_iuop'
                        and (picking.carrier_tracking_ref or picking.sf_iuop_order_no)))

    @api.depends(*RECEIVER_FIELDS, 'partner_id', 'partner_id.contact_address',
                 'partner_id.name', 'partner_id.phone', 'partner_id.mobile')
    def _compute_sf_iuop_receiver_preview(self):
        for picking in self:
            if picking.sf_iuop_receiver_mode == 'custom':
                parts = [
                    picking.sf_iuop_receiver_company if picking.sf_iuop_receiver_kind == 'company' else '',
                    picking.sf_iuop_receiver_name, picking.sf_iuop_receiver_phone,
                    picking.sf_iuop_receiver_country_id.name,
                    picking.sf_iuop_receiver_state_id.name, picking.sf_iuop_receiver_city,
                    picking.sf_iuop_receiver_street, picking.sf_iuop_receiver_street2,
                    picking.sf_iuop_receiver_zip, picking.sf_iuop_receiver_email,
                ]
            else:
                partner = picking.partner_id
                parts = [partner.name, partner.contact_address, partner.phone or partner.mobile]
            picking.sf_iuop_receiver_preview = '\n'.join(part for part in parts if part)

    @api.onchange('sf_iuop_receiver_country_id')
    def _onchange_sf_iuop_receiver_country_id(self):
        for picking in self:
            if picking.sf_iuop_receiver_state_id.country_id != picking.sf_iuop_receiver_country_id:
                picking.sf_iuop_receiver_state_id = False

    @api.constrains('sf_iuop_receiver_mode', 'sf_iuop_receiver_state_id', 'sf_iuop_receiver_country_id')
    def _check_sf_iuop_receiver_region(self):
        for picking in self:
            if (picking.sf_iuop_receiver_mode == 'custom' and picking.sf_iuop_receiver_state_id
                    and picking.sf_iuop_receiver_country_id
                    and picking.sf_iuop_receiver_state_id.country_id != picking.sf_iuop_receiver_country_id):
                raise ValidationError(_(
                    "The state / province of the actual SF delivery address does not belong to "
                    "the selected country. Please choose again."))

    def write(self, values):
        receiver_changes = set(RECEIVER_FIELDS).intersection(values)
        related_changes = {'partner_id', 'carrier_id'}.intersection(values)
        if receiver_changes or related_changes:
            for picking in self:
                booked = picking.delivery_type == 'sf_iuop' and (
                    picking.carrier_tracking_ref or picking.sf_iuop_order_no)
                protected = receiver_changes | (related_changes if booked else set())
                if not (booked or picking.state in ('done', 'cancel')):
                    continue
                for name in protected:
                    old = picking[name]
                    if self._fields[name].type == 'many2one':
                        old = old.id
                    if (old or False) != (values[name] or False):
                        if booked:
                            raise UserError(_(
                                "This transfer already has an SF waybill. First make sure SF has "
                                "cancelled it, then change the receiver address or the carrier "
                                "and book again."))
                        raise UserError(_(
                            "The actual SF receiver details of a done or cancelled transfer "
                            "cannot be changed."))
        return super().write(values)

    def action_sf_iuop_copy_receiver(self):
        self.ensure_one()
        if self.sf_iuop_receiver_locked:
            raise UserError(_(
                "The SF receiver details of this transfer are locked; another address cannot be "
                "copied in."))
        partner = self.partner_id
        if not partner:
            raise UserError(_(
                "First choose the delivery address of the transfer, or enter the custom address "
                "directly."))
        company = partner.commercial_partner_id
        self.write({
            'sf_iuop_receiver_mode': 'custom',
            'sf_iuop_receiver_name': partner.name,
            'sf_iuop_receiver_phone': partner.phone or partner.mobile,
            'sf_iuop_receiver_kind': 'company' if company.is_company else 'person',
            'sf_iuop_receiver_company': company.name if company.is_company else False,
            'sf_iuop_receiver_country_id': partner.country_id.id,
            'sf_iuop_receiver_state_id': partner.state_id.id,
            'sf_iuop_receiver_city': partner.city,
            'sf_iuop_receiver_zip': partner.zip,
            'sf_iuop_receiver_street': partner.street,
            'sf_iuop_receiver_street2': partner.street2,
            'sf_iuop_receiver_email': partner.email,
            'sf_iuop_receiver_cert_type': partner.sf_iuop_cert_type,
            'sf_iuop_receiver_cert_no': partner.sf_iuop_cert_no,
            'sf_iuop_receiver_road': partner.sf_iuop_road,
            'sf_iuop_receiver_building': partner.sf_iuop_building,
        })
        return True

    def _sf_iuop_has_custom_receiver(self):
        self.ensure_one()
        return (self.delivery_type == 'sf_iuop' and self.picking_type_code == 'outgoing'
                and self.sf_iuop_receiver_mode == 'custom')

    def action_sf_iuop_book(self):
        """Book explicitly; the address can be prepared while the delivery is still a draft."""
        for picking in self:
            if picking.delivery_type != 'sf_iuop' or picking.picking_type_code != 'outgoing':
                raise UserError(_(
                    "Choose the SF Express (IUOP) carrier on an outgoing transfer before booking "
                    "an SF waybill."))
            if picking.state in ('draft', 'cancel'):
                raise UserError(_(
                    "First enter the products to ship and click Mark as Todo; an SF waybill "
                    "cannot be booked for a draft or cancelled transfer."))
            if picking.carrier_tracking_ref:
                raise UserError(_("This delivery already has a tracking number (%s). "
                                  "Cancel the existing shipment first.") % picking.carrier_tracking_ref)
        for picking in self:
            picking.send_to_shipper()
