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
        ('delivery', '沿用送貨單的收貨地址'), ('custom', '本張送貨單自訂地址'),
    ], string='順豐收件地址來源', default='delivery', required=True,
        help='自訂地址只用於本張順豐出貨及送貨單列印，不會建立或修改客戶聯絡人。')
    sf_iuop_receiver_name = fields.Char('實際收件人')
    sf_iuop_receiver_phone = fields.Char('收件電話')
    sf_iuop_receiver_kind = fields.Selection([
        ('person', '個人收件'), ('company', '公司收件'),
    ], string='收件身分', default='person', required=True)
    sf_iuop_receiver_company = fields.Char('實際收件公司')
    sf_iuop_receiver_country_id = fields.Many2one('res.country', string='收件國家')
    sf_iuop_receiver_country_code = fields.Char(related='sf_iuop_receiver_country_id.code')
    sf_iuop_receiver_state_id = fields.Many2one('res.country.state', string='縣市／州／省')
    sf_iuop_receiver_city = fields.Char('城市／區')
    sf_iuop_receiver_zip = fields.Char('郵遞區號')
    sf_iuop_receiver_street = fields.Char('街道／門牌')
    sf_iuop_receiver_street2 = fields.Char('樓層／棟別／其他地址')
    sf_iuop_receiver_email = fields.Char('收件 Email')
    sf_iuop_receiver_cert_type = fields.Selection(CERT_TYPES, string='收件人清關證件類型')
    sf_iuop_receiver_cert_no = fields.Char('收件人清關證件號碼')
    sf_iuop_receiver_road = fields.Char('韓國道路名稱')
    sf_iuop_receiver_building = fields.Char('韓國建築號碼')
    sf_iuop_receiver_locked = fields.Boolean(compute='_compute_sf_iuop_receiver_locked')
    sf_iuop_receiver_preview = fields.Text('本次順豐收件資料', compute='_compute_sf_iuop_receiver_preview')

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
                raise ValidationError(_('順豐實際收件地址的縣市／州／省不屬於所選國家，請重新選擇。'))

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
                            raise UserError(_('這張送貨單已有順豐運單。請先確認順豐取消成功，再修改收件地址或承運商並重新建單。'))
                        raise UserError(_('已完成或已取消的送貨單，不能修改順豐實際收件資料。'))
        return super().write(values)

    def action_sf_iuop_copy_receiver(self):
        self.ensure_one()
        if self.sf_iuop_receiver_locked:
            raise UserError(_('本張送貨單的順豐收件資料已鎖定，不能帶入其他地址。'))
        partner = self.partner_id
        if not partner:
            raise UserError(_('請先選擇送貨單的收貨地址，或直接輸入本張單的自訂地址。'))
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
                raise UserError(_('請在出貨送貨單選擇 SF Express (IUOP) 承運商，再建立順豐運單。'))
            if picking.state in ('draft', 'cancel'):
                raise UserError(_('請先填寫出貨品項並按「標記為待辦」，草稿或取消的送貨單不能建立順豐運單。'))
            if picking.carrier_tracking_ref:
                raise UserError(_("This delivery already has a tracking number (%s). "
                                  "Cancel the existing shipment first.") % picking.carrier_tracking_ref)
        for picking in self:
            picking.send_to_shipper()
