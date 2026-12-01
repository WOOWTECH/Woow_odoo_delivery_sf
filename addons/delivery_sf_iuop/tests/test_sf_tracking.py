from copy import deepcopy
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import BaseCase
from .common import SfCase
from ..models.sf_tracking import TrackingUnavailable, tracking_events


def response(waybill='SF1000000001', events=None):
    if events is None:
        events = [{'sfWaybillNo': waybill, 'opCode': '31', 'gmt': 'GMT+08:00',
                   'localTm': '2026-12-01 11:00:00', 'trackOutRemark': '已抵達轉運中心',
                   'trackCountry': 'TW', 'trackRegionSecond': '台北'}]
    return {'success': True, 'data': {'success': True, 'code': '0', 'data': [
        {'sfWaybillNo': waybill, 'code': '0', 'trackDetailItems': events}]}}


class TestTrackingParser(BaseCase):
    def test_whitelist_and_no_implicit_delivered(self):
        r = response();r['data']['data'][0]['trackDetailItems'][0]['phoneNo'] = 'SECRET-PHONE'
        events = tracking_events(r, 'SF1000000001')
        self.assertEqual(events[0]['description'], '已抵達轉運中心')
        self.assertNotIn('SECRET-PHONE', str(events))
        self.assertNotIn('delivered', events[0])

    def test_gateway_business_waybill_and_malformed_errors(self):
        bad = [ {'success': False, 'code': '1004', 'message': 'SECRET'},
                {'success': True, 'data': {'success': False}}, response('OTHER'),
                {'success': True, 'data': {'success': True, 'data': 'invalid'}} ]
        for result in bad:
            with self.subTest(result=result):
                with self.assertRaises(TrackingUnavailable): tracking_events(result, 'SF1000000001')

    def test_empty_and_cross_waybill_nodes(self):
        self.assertEqual(tracking_events(response(events=[]), 'SF1000000001'), [])
        r = response();r['data']['data'][0]['trackDetailItems'][0]['sfWaybillNo'] = 'OTHER'
        self.assertEqual(tracking_events(r, 'SF1000000001'), [])

    def test_sort_uses_timezones_not_local_clock(self):
        rows = [dict(localTm='2026-12-01 11:00:00',gmt='GMT+09:00',trackOutRemark='early'),
                dict(localTm='2026-12-01 10:30:00',gmt='GMT+08:00',trackOutRemark='late')]
        self.assertEqual([e['description'] for e in tracking_events(response(events=rows), 'SF1000000001')], ['late', 'early'])


class TestTrackingCache(SfCase):
    def test_refresh_throttle_and_preserve_on_failure(self):
        p=self.make_picking([(self.plug, 2)])
        p.carrier_tracking_ref='SF1000000001'
        with patch.object(type(self.fake), 'query_tracking', create=True, return_value=response()) as query:
            p.action_sf_iuop_refresh_tracking();p.action_sf_iuop_refresh_tracking()
            self.assertEqual(query.call_count, 1)
        self.assertEqual(p.sf_iuop_tracking_result,'ok')
        previous=deepcopy(p.sf_iuop_tracking_events)
        p.sf_iuop_tracking_checked_at=False
        with patch.object(type(self.fake),'query_tracking',create=True,side_effect=RuntimeError('SECRET')):
            p.action_sf_iuop_refresh_tracking()
        self.assertEqual(p.sf_iuop_tracking_events, previous)
        self.assertEqual(p.sf_iuop_tracking_result,'unavailable')

    def test_cache_invalidated_on_waybill_change(self):
        p=self.make_picking([(self.plug, 1)])
        p.carrier_tracking_ref='SF1000000001'
        p.write({'sf_iuop_tracking_waybill':'SF1000000001',
                 'sf_iuop_tracking_events':[{'description':'old'}]})
        p.carrier_tracking_ref='SF1000000002'
        self.assertFalse(p.sf_iuop_tracking_events)
        self.assertFalse(p._sf_iuop_portal_info()['events'])

    def test_portal_cannot_refresh_or_read_internal_tracking_fields(self):
        user=self.env['res.users'].with_context(no_reset_password=True).create({
            'name':'SF test portal','login':'sf-unit-portal',
            'groups_id':[(6,0,[self.env.ref('base.group_portal').id])]})
        p=self.make_picking([(self.plug, 1)])
        with self.assertRaises(AccessError):p.with_user(user).action_sf_iuop_refresh_tracking()
        with self.assertRaises(AccessError):p.with_user(user).read(['sf_iuop_tracking_events'])

    def test_portal_info_excludes_certificates_labels_and_phone(self):
        p=self.make_picking([(self.plug, 1)])
        p.write({'sf_iuop_receiver_mode':'custom','sf_iuop_receiver_name':'現場客戶',
                 'sf_iuop_receiver_street':'案場路1號','sf_iuop_receiver_phone':'SECRET-PHONE',
                 'sf_iuop_receiver_cert_no':'SECRET-CERT','sf_iuop_label_url':'SECRET-LABEL'})
        info=p._sf_iuop_portal_info('token+a&b')
        self.assertEqual(info['receiver'],'現場客戶')
        self.assertIn('案場路1號',info['address'])
        self.assertNotIn('SECRET',str(info))
        self.assertIn('token%2Ba%26b',info['detail_url'])

    def test_default_cron_never_queries_non_opt_in_carrier(self):
        p=self.make_picking([(self.plug, 1)]);p.carrier_tracking_ref='SF1000000001'
        with patch.object(type(self.fake),'query_tracking',create=True) as query:
            self.env['stock.picking']._cron_sf_iuop_tracking();query.assert_not_called()
