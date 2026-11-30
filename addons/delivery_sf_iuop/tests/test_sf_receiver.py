# -*- coding: utf-8 -*-
"""Actual picking -> carrier -> SF message, with a per-delivery address (no partner creation)."""
from lxml import etree

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import SfCase, created_ok


@tagged('post_install', '-at_install')
class TestPickingReceiver(SfCase):
    def custom_values(self, **values):
        result = {
            'sf_iuop_receiver_mode': 'custom',
            'sf_iuop_receiver_name': '案場收件人',
            'sf_iuop_receiver_phone': '0200000099',
            'sf_iuop_receiver_kind': 'person',
            'sf_iuop_receiver_country_id': self.tw.id,
            'sf_iuop_receiver_state_id': self.env['res.country.state'].search(
                [('country_id', '=', self.tw.id)], limit=1).id,
            'sf_iuop_receiver_city': '內湖區',
            'sf_iuop_receiver_street': '案場教學路999號',
            'sf_iuop_receiver_street2': '一樓收貨處',
            'sf_iuop_receiver_zip': '114',
        }
        result.update(values)
        return result

    def custom_picking(self, **values):
        picking = self.make_picking([(self.plug, 1)])
        picking.write(self.custom_values(**values))
        return picking

    def test_custom_receiver_reaches_sf_without_creating_or_changing_a_partner(self):
        picking = self.make_picking([(self.plug, 2)])
        original_partner = picking.partner_id
        original_address = original_partner.read(['name', 'street', 'phone'])
        original_order = picking.sale_id.read(['partner_id', 'partner_invoice_id', 'partner_shipping_id'])
        count = self.env['res.partner'].search_count([])
        picking.write(self.custom_values())
        picking.action_sf_iuop_book()
        receiver = self.fake.created[0]['receiverInfo']
        self.assertEqual(receiver['contact'], '案場收件人')
        self.assertEqual(receiver['phoneNo'], '0200000099')
        self.assertIn('案場教學路999號', receiver['address'])
        self.assertIn('一樓收貨處', receiver['address'])
        self.assertEqual(receiver['cargoType'], 1)
        self.assertNotIn('company', receiver)
        self.assertEqual(self.env['res.partner'].search_count([]), count)
        self.assertEqual(picking.partner_id, original_partner)
        self.assertEqual(original_partner.read(['name', 'street', 'phone']), original_address)
        self.assertEqual(picking.sale_id.read(['partner_id', 'partner_invoice_id', 'partner_shipping_id']), original_order)

    def test_existing_deliveries_keep_the_original_recipient_by_default(self):
        picking = self.make_picking([(self.plug, 1)])
        self.assertEqual(picking.sf_iuop_receiver_mode, 'delivery')
        picking.action_sf_iuop_book()
        self.assertEqual(self.fake.created[0]['receiverInfo']['contact'], picking.partner_id.name)

    def test_switching_back_uses_original_contact_and_ignores_saved_custom_values(self):
        picking = self.custom_picking()
        picking.sf_iuop_receiver_mode = 'delivery'
        picking.action_sf_iuop_book()
        self.assertEqual(self.fake.created[0]['receiverInfo']['contact'], picking.partner_id.name)
        self.assertEqual(picking.sf_iuop_receiver_name, '案場收件人')

    def test_incomplete_custom_address_blocks_before_any_sf_client_is_created(self):
        picking = self.custom_picking(sf_iuop_receiver_phone=False, sf_iuop_receiver_street=False,
                                      sf_iuop_receiver_street2=False)
        with self.assertRaises(UserError) as error:
            picking.action_sf_iuop_book()
        self.assertIn('電話', str(error.exception))
        self.assertIn('詳細地址', str(error.exception))
        self.assertEqual(self.fake.client_kwargs, [])

    def test_company_recipient_uses_explicit_company_and_company_cargo_type(self):
        picking = self.custom_picking(sf_iuop_receiver_kind='company', sf_iuop_receiver_company='實際收件公司')
        picking.action_sf_iuop_book()
        self.assertEqual(self.fake.created[0]['receiverInfo']['company'], '實際收件公司')
        self.assertEqual(self.fake.created[0]['receiverInfo']['cargoType'], 2)

    def test_company_recipient_requires_company_name_before_booking(self):
        picking = self.custom_picking(sf_iuop_receiver_kind='company')
        with self.assertRaises(UserError) as error:
            picking.action_sf_iuop_book()
        self.assertIn('公司', str(error.exception))
        self.assertFalse(self.fake.client_kwargs)

    def test_actual_custom_country_controls_cross_border_product_and_customs(self):
        self.plug.sf_iuop_ename = 'Smart Plug'
        picking = self.custom_picking(
            sf_iuop_receiver_country_id=self.jp.id,
            sf_iuop_receiver_state_id=self.env.ref('base.state_jp_jp-13').id,
            sf_iuop_receiver_city='Shibuya', sf_iuop_receiver_street='1-1 Dogenzaka',
            sf_iuop_receiver_zip='150-0043', sf_iuop_receiver_email='receiver@example.invalid')
        picking.action_sf_iuop_book()
        order = self.fake.created[0]
        self.assertEqual(order['receiverInfo']['country'], 'JP')
        self.assertEqual(order['interProductCode'], 'INT0008')
        self.assertEqual(order['paymentInfo']['taxPayMethod'], '1')
        self.assertEqual(picking.partner_id.country_id, self.tw)

    def test_missing_cross_border_email_is_not_taken_from_original_customer(self):
        picking = self.custom_picking(
            sf_iuop_receiver_country_id=self.jp.id,
            sf_iuop_receiver_state_id=self.env.ref('base.state_jp_jp-13').id)
        self.plug.sf_iuop_ename = 'Smart Plug'
        picking.partner_id.email = 'billing@example.invalid'
        with self.assertRaises(UserError) as error:
            picking.action_sf_iuop_book()
        self.assertIn('Email', str(error.exception))
        self.assertFalse(self.fake.client_kwargs)

    def test_custom_region_must_belong_to_custom_country(self):
        picking = self.custom_picking()
        with self.assertRaises(ValidationError), self.cr.savepoint():
            picking.sf_iuop_receiver_state_id = self.env.ref('base.state_jp_jp-13')

    def test_copy_original_address_is_explicit_and_does_not_save_a_contact(self):
        picking = self.make_picking([(self.plug, 1)])
        count = self.env['res.partner'].search_count([])
        picking.action_sf_iuop_copy_receiver()
        self.assertEqual(picking.sf_iuop_receiver_mode, 'custom')
        self.assertEqual(picking.sf_iuop_receiver_name, picking.partner_id.name)
        self.assertEqual(picking.sf_iuop_receiver_phone, picking.partner_id.phone)
        self.assertEqual(self.env['res.partner'].search_count([]), count)

    def test_known_shipment_locks_mode_address_contact_and_carrier_even_through_rpc(self):
        picking = self.custom_picking()
        picking.action_sf_iuop_book()
        fixed = picking.sf_iuop_receiver_name
        for values in ({'sf_iuop_receiver_name': '另一個收件人'},
                       {'sf_iuop_receiver_mode': 'delivery'},
                       {'partner_id': self.jp_receiver.id}, {'carrier_id': False}):
            with self.assertRaises(UserError), self.cr.savepoint():
                picking.write(values)
        self.assertEqual(picking.sf_iuop_receiver_name, fixed)
        self.assertEqual(picking.carrier_tracking_ref, 'SF1000000001')

    def test_sending_address_and_clear_tracking_together_cannot_bypass_lock(self):
        picking = self.custom_picking()
        picking.action_sf_iuop_book()
        with self.assertRaises(UserError):
            picking.write({'carrier_tracking_ref': False, 'sf_iuop_receiver_name': '偷偷改址'})

    def test_cancel_confirmed_then_edit_and_rebook_uses_new_address_and_order_number(self):
        picking = self.custom_picking()
        self.fake.create_results = [created_ok(), created_ok('SF1000000002')]
        picking.action_sf_iuop_book()
        picking.cancel_shipment()
        picking.write({'sf_iuop_receiver_name': '新案場收件人', 'sf_iuop_receiver_street': '新案場路888號'})
        picking.action_sf_iuop_book()
        self.assertEqual(self.fake.created[1]['receiverInfo']['contact'], '新案場收件人')
        self.assertEqual(self.fake.created[1]['customerOrderNo'], picking.name + '-R1')

    def test_failed_cancellation_does_not_unlock_address(self):
        picking = self.custom_picking()
        picking.action_sf_iuop_book()
        self.fake.cancel_result = {'success': False, 'message': 'not cancelled'}
        with self.assertRaises(UserError):
            picking.cancel_shipment()
        with self.assertRaises(UserError):
            picking.sf_iuop_receiver_street = '別的地方'

    def test_duplicate_picking_keeps_custom_address_but_not_the_waybill(self):
        picking = self.custom_picking()
        picking.action_sf_iuop_book()
        duplicate = picking.copy()
        self.assertEqual(duplicate.sf_iuop_receiver_mode, 'custom')
        self.assertEqual(duplicate.sf_iuop_receiver_name, picking.sf_iuop_receiver_name)
        self.assertFalse(duplicate.carrier_tracking_ref)
        self.assertFalse(duplicate.sf_iuop_order_no)

    def test_outgoing_form_exposes_receiver_controls_without_sf_carrier_and_in_draft(self):
        view = self.env['stock.picking'].get_view(self.env.ref('stock.view_picking_form').id)
        tree = etree.fromstring(view['arch'].encode())
        page = tree.xpath("//page[@name='sf_iuop_shipping']")[0]
        self.assertEqual(page.get('invisible'), "picking_type_code != 'outgoing'")
        self.assertTrue(page.xpath(".//field[@name='sf_iuop_receiver_mode']"))
        self.assertTrue(page.xpath(".//field[@name='sf_iuop_receiver_street']"))

    def test_delivery_slip_uses_custom_shipping_address(self):
        picking = self.custom_picking()
        html, _ = self.env['ir.actions.report']._render_qweb_html('stock.action_report_delivery', picking.ids)
        tree = etree.HTML(html)
        address = tree.xpath("//div[@name='outgoing_delivery_address']")[0]
        text = ''.join(address.itertext())
        self.assertIn('案場收件人', text)
        self.assertIn('案場教學路999號', text)
        self.assertNotIn(picking.partner_id.name, text)

    def test_delivery_slip_keeps_original_address_in_default_mode(self):
        picking = self.make_picking([(self.plug, 1)])
        html, _ = self.env['ir.actions.report']._render_qweb_html('stock.action_report_delivery', picking.ids)
        self.assertIn(picking.partner_id.name.encode(), html)

    def test_manual_delivery_can_ship_without_creating_a_contact_or_sales_order(self):
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)
        destination = self.env.ref('stock.stock_location_customers')
        values = dict(self.custom_values(), picking_type_id=warehouse.out_type_id.id,
                      carrier_id=self.carrier.id, location_id=warehouse.lot_stock_id.id,
                      location_dest_id=destination.id, move_ids_without_package=[(0, 0, {
                          'name': self.plug.name, 'product_id': self.plug.id, 'product_uom_qty': 1,
                          'product_uom': self.plug.uom_id.id, 'location_id': warehouse.lot_stock_id.id,
                          'location_dest_id': destination.id})])
        count = self.env['res.partner'].search_count([])
        picking = self.env['stock.picking'].create(values)
        self.assertEqual(picking.state, 'draft')
        with self.assertRaises(UserError):
            picking.action_sf_iuop_book()
        self.assertFalse(self.fake.created)
        picking.action_confirm()
        picking.action_sf_iuop_book()
        self.assertEqual(self.fake.created[0]['receiverInfo']['contact'], '案場收件人')
        self.assertFalse(picking.partner_id)
        self.assertFalse(picking.sale_id)
        self.assertEqual(self.env['res.partner'].search_count([]), count)

    def test_warehouse_user_can_edit_and_book_custom_address(self):
        packer = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Address packer', 'login': 'address-packer@example.invalid',
            'email': 'address-packer@example.invalid',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('stock.group_stock_user').id])]})
        picking = self.make_picking([(self.plug, 1)]).with_user(packer)
        self.env.invalidate_all()
        picking.write(self.custom_values())
        picking.action_sf_iuop_book()
        self.assertEqual(self.fake.created[0]['receiverInfo']['contact'], '案場收件人')
        self.assertTrue(picking.carrier_tracking_ref)

    def test_country_filtered_carrier_rejects_custom_address_before_sf(self):
        self.carrier.country_ids = self.jp
        picking = self.custom_picking()
        with self.assertRaises(UserError) as error:
            picking.action_sf_iuop_book()
        self.assertIn('範圍', str(error.exception))
        self.assertFalse(self.fake.client_kwargs)

    def test_custom_korean_identity_and_road_fields_reach_sf(self):
        self.plug.sf_iuop_ename = 'Smart Plug'
        kr = self.env.ref('base.kr')
        picking = self.custom_picking(
            sf_iuop_receiver_country_id=kr.id,
            sf_iuop_receiver_state_id=self.env['res.country.state'].search([('country_id', '=', kr.id)], limit=1).id,
            sf_iuop_receiver_city='Seoul', sf_iuop_receiver_street='123 Test Road',
            sf_iuop_receiver_cert_type='016', sf_iuop_receiver_cert_no='P123456789012',
            sf_iuop_receiver_road='Test Road', sf_iuop_receiver_building='123')
        picking.action_sf_iuop_book()
        receiver = self.fake.created[0]['receiverInfo']
        self.assertEqual(receiver['certType'], '016')
        self.assertEqual(receiver['certCardNo'], 'P123456789012')
        self.assertEqual(receiver['regionFifth'], 'Test Road')
        self.assertEqual(receiver['regionSixth'], '123')

    def test_finished_or_cancelled_delivery_locks_custom_address_even_without_waybill(self):
        picking = self.custom_picking()
        picking.action_cancel()
        with self.assertRaises(UserError):
            picking.sf_iuop_receiver_name = '改址'

    def test_non_sf_delivery_slip_ignores_unused_sf_custom_address(self):
        picking = self.custom_picking()
        picking.carrier_id = False
        html, _ = self.env['ir.actions.report']._render_qweb_html('stock.action_report_delivery', picking.ids)
        self.assertIn(picking.partner_id.name.encode(), html)
        self.assertNotIn('案場教學路999號'.encode(), html)
