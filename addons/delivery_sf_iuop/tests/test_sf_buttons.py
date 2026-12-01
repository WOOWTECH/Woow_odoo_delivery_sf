"""Customer-facing warehouse controls must follow the actual shipment lifecycle."""
from lxml import etree

from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval

from .common import SfCase


@tagged('post_install', '-at_install')
class TestSfButtons(SfCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.packer = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'SF button packer', 'login': 'sf-button-packer', 'email': 'packer@example.invalid',
            'groups_id': [(6, 0, [cls.env.ref('stock.group_stock_user').id])],
        })

    def visible(self, name, picking=None, **values):
        form = self.env['stock.picking'].with_user(self.packer).get_view(
            self.env.ref('stock.view_picking_form').id, 'form')['arch']
        root = etree.fromstring(form)
        context = {'state': 'assigned', 'delivery_type': 'sf_iuop',
                   'picking_type_code': 'outgoing', 'carrier_tracking_ref': False}
        if picking:
            context.update({key: picking[key] for key in context})
        context.update(values)
        return any(all(not safe_eval(node.get('invisible', 'False'), context)
                       for node in [button, *button.iterancestors()])
                   for button in root.xpath('//header/button[@name="%s"]' % name))

    def test_booked_delivery_can_be_cancelled_before_inventory_validation(self):
        picking = self.make_picking([(self.plug, 1)])
        self.assertTrue(self.visible('action_sf_iuop_book', picking))
        picking.with_user(self.packer).action_sf_iuop_book()
        self.assertNotEqual(picking.state, 'done')
        self.assertFalse(self.visible('action_sf_iuop_book', picking))
        self.assertTrue(self.visible('cancel_shipment', picking))
        before = picking.state
        picking.with_user(self.packer).cancel_shipment()
        self.assertEqual(picking.state, before, 'Shipment cancellation must not cancel inventory')
        self.assertTrue(self.visible('action_sf_iuop_book', picking))
        self.assertFalse(self.visible('cancel_shipment', picking))

    def test_sf_cancellation_visibility_matches_live_waybill_not_inventory_completion(self):
        for state in ('assigned', 'confirmed', 'waiting', 'done', 'cancel'):
            with self.subTest(state=state):
                self.assertTrue(self.visible('cancel_shipment', state=state,
                                             carrier_tracking_ref='SF-TEST'))
                self.assertFalse(self.visible('cancel_shipment', state=state))
        self.assertFalse(self.visible('cancel_shipment', delivery_type='fixed',
                                      carrier_tracking_ref='OTHER'))
        self.assertFalse(self.visible('cancel_shipment', picking_type_code='incoming',
                                      carrier_tracking_ref='SF-TEST'))

    def test_completed_delivery_without_carrier_has_no_workflow_actions(self):
        for name in ('action_sf_iuop_book', 'cancel_shipment', 'button_validate', 'action_cancel'):
            self.assertFalse(self.visible(name, state='done', delivery_type=False))

    def test_ready_sf_delivery_has_booking_and_native_inventory_actions(self):
        for name in ('action_sf_iuop_book', 'button_validate', 'action_cancel'):
            self.assertTrue(self.visible(name))
        self.assertFalse(self.visible('action_sf_iuop_book', state='draft'))
        self.assertFalse(self.visible('action_sf_iuop_book', state='cancel'))
