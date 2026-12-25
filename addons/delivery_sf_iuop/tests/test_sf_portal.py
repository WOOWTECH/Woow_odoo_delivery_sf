from unittest.mock import patch
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestSfPortal(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for code in ('en_US', 'zh_TW'):
            cls.env['res.lang']._activate_lang(code)
        cls.env['ir.module.module']._load_module_terms(['delivery_sf_iuop'], ['zh_TW'])
        cls.users=[];cls.orders=[];cls.pickings=[]
        product=cls.env['product.product'].create({'name':'Portal sensor','type':'consu','list_price':100})
        carrier=cls.env['delivery.carrier'].search([('delivery_type','=','sf_iuop')],limit=1)
        for suffix in ['alpha','bravo']:
            user=cls.env['res.users'].with_context(no_reset_password=True).create({
                'name':'Customer '+suffix, 'login':'sf-portal-'+suffix,'password':'sf-portal-test-only','lang':'en_US',
                'groups_id':[(6,0,[cls.env.ref('base.group_portal').id])]})
            so=cls.env['sale.order'].with_context(mail_create_nosubscribe=True).create({
                'partner_id':user.partner_id.id,'carrier_id':carrier.id,
                'order_line':[(0,0,{'product_id':product.id,'product_uom_qty':2,'price_unit':100})]})
            so.action_confirm();so._portal_ensure_token()
            p=so.picking_ids
            p.write({'carrier_tracking_ref':'SF-TEST-'+suffix,
                     'sf_iuop_receiver_mode':'custom','sf_iuop_receiver_name':'Receiver '+suffix,
                     'sf_iuop_receiver_street':'Test site '+suffix,
                     'sf_iuop_receiver_cert_no':'PRIVATE-CERT-'+suffix,
                     'sf_iuop_label_url':'https://example.invalid/PRIVATE-LABEL-'+suffix})
            cls.users.append(user);cls.orders.append(so);cls.pickings.append(p)

    def url(self,index=0,order_index=None,token=None,pdf=False):
        so=self.orders[index if order_index is None else order_index]
        path='/my/orders/%s/sf-deliveries/%s%s' % (so.id,self.pickings[index].id,'/pdf' if pdf else '')
        return path+('?access_token='+token if token else '')

    def test_owner_and_other_customer(self):
        self.authenticate(self.users[0].login,'sf-portal-test-only')
        r=self.url_open(self.url());self.assertEqual(r.status_code,200)
        self.assertIn('SF-TEST-alpha',r.text);self.assertIn('Test site alpha',r.text)
        self.assertIn('https://htm.sf-express.com/tw/tc/dynamic_function/waybill/',r.text)
        self.assertIn('Copy the SF waybill number above',r.text)
        self.assertNotIn('PRIVATE-CERT',r.text);self.assertNotIn('PRIVATE-LABEL',r.text)
        self.assertEqual(r.headers['Cache-Control'],'private, no-store')
        self.assertEqual(self.url_open(self.url(1)).status_code,404)
        self.assertEqual(self.url_open(self.url(1,order_index=0)).status_code,404)
        self.assertEqual(self.url_open(self.url(1,pdf=True)).status_code,404)

    def test_a_zh_tw_customer_reads_the_page_in_chinese(self):
        self.users[0].lang='zh_TW'
        self.authenticate(self.users[0].login,'sf-portal-test-only')
        r=self.url_open(self.url());self.assertEqual(r.status_code,200)
        for text in ('請複製上方順豐單號','順豐單號：','倉庫處理狀態：','本次實際收貨地址','本次出貨商品','備貨中'):
            self.assertIn(text,r.text)
        self.assertNotIn('Warehouse status',r.text)
        order=self.url_open('/my/orders/%s' % self.orders[0].id)
        self.assertIn('順豐出貨與貨況',order.text);self.assertIn('查看送貨明細與貨況',order.text)

    def test_anonymous_tokens_and_pdf(self):
        self.authenticate(None,None)
        self.assertEqual(self.url_open(self.url()).status_code,404)
        self.assertEqual(self.url_open(self.url(token='bad')).status_code,404)
        token=self.orders[0].access_token
        self.assertEqual(self.url_open(self.url(token=token)).status_code,200)
        self.assertEqual(self.url_open(self.url(1,order_index=0,token=token)).status_code,404)
        with patch.object(type(self.env['ir.actions.report']), '_render_qweb_pdf', return_value=(b'%PDF-test','pdf')):
            r=self.url_open(self.url(token=token,pdf=True));self.assertEqual(r.status_code,200)
            self.assertTrue(r.content.startswith(b'%PDF'))
        self.assertEqual(self.url_open(self.url(1,token=token,pdf=True)).status_code,404)

    def test_native_order_all_split_shipments_and_escaped_events(self):
        p=self.pickings[0];p.write({'sf_iuop_tracking_waybill':p.carrier_tracking_ref,
            'sf_iuop_tracking_events':[{'description':'<script>leak()</script>','time':'2026-12-01 12:00:00',
                'timezone':'GMT+08:00','location':'TW'}],'sf_iuop_tracking_result':'ok'})
        for i in range(4):
            extra=p.copy({'name':'SF-SPLIT-'+str(i),'carrier_tracking_ref':False})
            # sale_id is derived from procurement group in native stock picking.
            self.assertEqual(extra.sale_id,self.orders[0])
        self.authenticate(self.users[0].login,'sf-portal-test-only')
        r=self.url_open('/my/orders/%s'%self.orders[0].id)
        self.assertEqual(r.status_code,200)
        self.assertIn('sf-deliveries',r.text)
        for i in range(4):self.assertIn('SF-SPLIT-'+str(i),r.text)
        r=self.url_open(self.url());self.assertNotIn('<script>leak()',r.text)
        self.assertIn('&lt;script&gt;',r.text)
        self.assertIn('noopener noreferrer',r.text)

    def test_cancelled_has_no_active_tracking_link_and_non_sf_is_denied(self):
        p=self.pickings[0];p.action_cancel()
        self.authenticate(self.users[0].login,'sf-portal-test-only')
        r=self.url_open(self.url());self.assertEqual(r.status_code,200)
        self.assertNotIn('SF-TEST-alpha',r.text)
        p.carrier_tracking_ref=False
        p.carrier_id=False
        self.assertEqual(self.url_open(self.url()).status_code,404)
