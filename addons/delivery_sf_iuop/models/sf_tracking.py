"""Public tracking data from the documented GTS_QUERY_TRACK response, without Odoo."""
from datetime import datetime, timedelta, timezone
import re


class TrackingUnavailable(ValueError):
    pass


def _text(value, limit=1000):
    return str(value)[:limit] if value is not None else ''


def _instant(local_time, offset):
    try:
        dt = datetime.strptime(local_time, '%Y-%m-%d %H:%M:%S')
        match = re.fullmatch(r'GMT\s*([+-])\s*(\d{2}):(\d{2})', offset)
        if not match:
            return None
        hours, minutes = int(match[2]), int(match[3])
        if hours > 14 or minutes > 59:
            return None
        delta = timedelta(hours=hours, minutes=minutes)
        return dt.replace(tzinfo=timezone(delta if match[1] == '+' else -delta)).timestamp()
    except (ValueError, OverflowError):
        return None


def tracking_events(result, waybill):
    """Match the requested waybill; whitelist public fields, newest instant first.

    Error responses and unmatched data never become an empty successful result. Raw gateway
    messages/objects, phones, certificates and label URLs are never persisted or displayed.
    """
    if not isinstance(result, dict) or result.get('success') is not True:
        raise TrackingUnavailable('gateway')
    business = result.get('data')
    if not isinstance(business, dict) or business.get('success') is not True:
        raise TrackingUnavailable('business')
    rows = business.get('data')
    if not isinstance(rows, list):
        raise TrackingUnavailable('format')
    matching = [r for r in rows if isinstance(r, dict) and r.get('sfWaybillNo') == waybill]
    if len(matching) != 1 or str(matching[0].get('code')) != '0':
        raise TrackingUnavailable('waybill')
    items = matching[0].get('trackDetailItems')
    if not isinstance(items, list):
        raise TrackingUnavailable('format')
    events = []
    for item in items:
        if not isinstance(item, dict) or item.get('sfWaybillNo') not in (None, '', waybill):
            continue
        event = {
            'time': _text(item.get('localTm'), 30), 'timezone': _text(item.get('gmt'), 20),
            'description': _text(item.get('trackOutRemark')),
            'location': ' / '.join(_text(item.get(k), 150) for k in (
                'trackCountry', 'trackRegionFirst', 'trackRegionSecond') if item.get(k)),
            'code': _text(item.get('opCode'), 40),
        }
        if event['description']:
            event['instant'] = _instant(event['time'], event['timezone'])
            events.append(event)
    # Undated nodes follow dated nodes; stable ordering preserves carrier order for ties.
    events.sort(key=lambda e: e['instant'] if e['instant'] is not None else float('-inf'), reverse=True)
    return events[:100]
