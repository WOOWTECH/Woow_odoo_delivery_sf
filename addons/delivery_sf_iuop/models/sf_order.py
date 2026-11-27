# -*- coding: utf-8 -*-
"""The IUOP_CREATE_ORDER message.

Pure Python (nothing here imports Odoo). It is exercised through the carrier in the shipment
tests, which assert on the message the fake SF client receives.
"""

# A sender or receiver always states these; the others only when there is something to say (an
# empty string is not "no company" to SF).
PARTY_REQUIRED = ("contact", "country", "postCode", "regionFirst", "regionSecond", "address",
                  "cargoType")
PARTY_OPTIONAL = ("company", "phoneNo", "email", "certType", "certCardNo", "regionFifth",
                  "regionSixth")


def party(info):
    """A sender or receiver in the shape SF expects."""
    result = {key: info.get(key, "") for key in PARTY_REQUIRED}
    result.update({key: info[key] for key in PARTY_OPTIONAL if info.get(key)})
    return result


def build_order(*, customer_code, customer_order_no, sender, receiver, items, product_code,
                currency, declared_value, pay_method, pay_month_card, tax_pay_method,
                tax_pay_month_card, total_weight, pickup_type, parcel_size,
                pickup_time=None, pickup_timezone=None):
    """The order message (SF's IUOP_CREATE_ORDER spec). ``items`` come from
    ``sf_rules.declaration_items``; ``parcel_size`` is (length, width, height) in centimetres,
    ``total_weight`` in kilograms. A door pick-up (``pickup_type`` 1) needs ``pickup_time``
    ('yyyy-MM-dd HH:mm') and ``pickup_timezone`` (e.g. Asia/Taipei)."""
    payment = {"payMethod": pay_method, "taxPayMethod": tax_pay_method}
    if pay_month_card:
        payment["payMonthCard"] = pay_month_card
    if tax_pay_month_card:
        payment["taxPayMonthCard"] = tax_pay_month_card
    length, width, height = parcel_size
    order = {
        "customerCode": customer_code,
        "customerOrderNo": customer_order_no,
        "erpCode": "0000",              # SF's value for a self-built system
        "erpName": "0000",
        "interProductCode": product_code,
        "parcelQuantity": 1,            # one parcel, with all the items inside
        "declaredCurrency": currency,
        "declaredValue": declared_value,  # retired by SF (the items' amounts count); harmless
        "pickupType": pickup_type,      # 0 drop off / own courier, 1 SF collects at the door
        "labelModeSize": 1,             # 0 100x210, 1 100x150, 2 100x45 (mm)
        "isReturnRouteLabel": 1,
        "paymentInfo": payment,
        "senderInfo": party(sender),
        "receiverInfo": party(receiver),
        "parcelInfoList": items,
        "parcelTotalWeight": total_weight,
        "parcelWeightUnit": "KG",
        "parcelTotalLength": length,
        "parcelTotalWidth": width,
        "parcelTotalHeight": height,
        "parcelVolumeUnit": "CM",
    }
    if pickup_time:
        order["pickupAppointTime"] = pickup_time
        order["pickupAppointTimeZone"] = pickup_timezone
    return order
