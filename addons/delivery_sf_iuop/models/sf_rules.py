# -*- coding: utf-8 -*-
"""Business rules for SF IUOP shipments.

Pure Python on purpose (no Odoo, no HTTP): the rules are tested in isolation and the Odoo
layer only gathers record data and hands it over.

Messages are English source text. The functions that produce messages take the translator as
``_`` (the caller passes ``env._``, so the text is in that environment's language); without one
they answer in English.
"""
import datetime
from collections import namedtuple


def _source_text(source, *args, **kwargs):
    """Stands in for ``env._`` when no translator is given: the English text, formatted."""
    return source % (args or kwargs) if args or kwargs else source


class SfRuleError(ValueError):
    """Input that SF would reject or that would misdeclare the goods.

    ``problems`` lists every issue found so the user can fix them in one pass.
    """

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


def declaration_items(lines, *, sender_country, receiver_country, default_unit_weight_kg=0.0,
                      _=_source_text):
    """Customs-declaration items for ``parcelInfoList`` from normalised product lines.

    SF's ``amount`` is the declared value of ONE unit; the line total is amount x quantity.
    Missing data is reported, never replaced by an invented value - the only stand-ins are
    the explicitly configured default weight and, for domestic shipments, the sender country.
    """
    if not lines:
        raise SfRuleError([_("The delivery has no goods to declare")])
    items = []
    problems = []
    # two unknown countries are not "the same country"
    domestic = bool(sender_country) and sender_country == receiver_country
    for entry in lines:
        name = entry["name"]
        origin = entry.get("origin_country") or (sender_country if domestic else None)
        ename = entry.get("ename") or (name if domestic else None)
        unit_weight = entry.get("unit_weight_kg") or default_unit_weight_kg
        quantity = entry["quantity"]
        if not (quantity > 0 and float(quantity).is_integer()):
            problems.append(_(
                "%(product)s: the quantity must be a positive whole number (now %(quantity)s)",
                product=name, quantity=quantity))
        price = entry.get("unit_price")
        if price is None:
            problems.append(_("%s: the declared unit price is missing", name))
        elif price <= 0:
            problems.append(_("%s: the declared unit price must be above 0 (a gift has a value too)", name))
        if not unit_weight:
            problems.append(_("%s: the product weight is missing", name))
        if not origin:
            problems.append(_("%s: the country of origin is missing", name))
        if not ename:
            problems.append(_(
                "%s: the English product name is missing (required for cross-border customs)", name))
        if problems:
            continue
        item = {
            "name": name,
            "eName": ename,
            "unit": "個",
            "amount": float(entry["unit_price"]),
            "quantity": int(quantity),
            "originCountry": origin,
            # SF: the weight of ONE unit (单件商品SKU重量), two decimals
            "weight": _two_decimal_weight(unit_weight),
        }
        if entry.get("hs_code"):
            item["hsCode"] = entry["hs_code"]
        items.append(item)
    if problems:
        raise SfRuleError(problems)
    return items


def redact(text, secrets):
    """``text`` with every non-blank secret replaced by ``***`` (for logs and user messages)."""
    text = str(text)
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


# Fields after `detail` are only known for a created order; a typo in a keyword is an error
CreateOutcome = namedtuple(
    "CreateOutcome", "status detail waybill label_url invoice_url route_label coding",
    defaults=("",) + (None,) * 5)

# SF refuses a customerOrderNo (or waybill) it has seen before
DUPLICATE_ORDER_CODES = {"123052", "123198"}


def create_outcome(result, _=_source_text):
    """Interpret an IUOP_CREATE_ORDER answer (the client's wrapped result).

    ``status`` is one of: created (has a waybill), duplicate (SF already holds this
    customerOrderNo), rejected (SF refused the order), failed (the call itself failed),
    no_waybill (accepted or unreadable, but no waybill to hand to the customer).
    """
    if not result.get("success"):
        return CreateOutcome("failed", _(
            "SF request failed: %s", result.get("message") or result.get("code") or _("unknown error")))
    business = result.get("data")
    if isinstance(business, dict) and business.get("success") is False:
        code = str(business.get("code", ""))
        return CreateOutcome("duplicate" if code in DUPLICATE_ORDER_CODES else "rejected",
                             _("SF refused the order [%(code)s]: %(reason)s",
                               code=code, reason=business.get("msg", "")))
    inner = business.get("data") if isinstance(business, dict) else None
    if not isinstance(inner, dict) or not inner.get("sfWaybillNo"):
        return CreateOutcome("no_waybill", _("SF returned no waybill number"))
    route = (inner.get("routeLabelInfoList") or [{}])[0]
    return CreateOutcome(
        "created", waybill=inner["sfWaybillNo"], label_url=inner.get("labelUrl"),
        invoice_url=inner.get("invoiceUrl"), route_label=route.get("destRouteLabel"),
        coding=route.get("codingMapping"))


def find_waybill(payload):
    """First non-empty ``sfWaybillNo`` anywhere in a nested SF response, else None.

    SF's query response layout is not documented, so it is searched rather than indexed.
    """
    if isinstance(payload, dict):
        value = payload.get("sfWaybillNo")
        if value:
            return value
        payload = list(payload.values())
    if isinstance(payload, list):
        for child in payload:
            found = find_waybill(child)
            if found:
                return found
    return None


def cancel_outcome(result, _=_source_text):
    """``(confirmed, detail)`` for an IUOP cancel response.

    The client wraps SF's decrypted business result in ``data``. Anything other than an
    explicit business ``success: true`` leaves the shipment alive - an unreadable answer is
    not a cancellation, otherwise Odoo would forget a waybill SF still holds.
    """
    if not result.get("success"):
        return False, _("SF cancellation failed: %s",
                        result.get("message") or result.get("code") or _("unknown error"))
    business = result.get("data")
    if not isinstance(business, dict) or "success" not in business:
        return False, _(
            "Could not confirm that SF cancelled the shipment (its answer is unreadable). The "
            "waybill was kept; please check on the SF platform.")
    if business["success"] is not True:
        return False, _("SF refused the cancellation [%(code)s]: %(reason)s",
                        code=business.get("code", ""), reason=business.get("msg", ""))
    return True, ""


def party_problems(party, role, _=_source_text):
    """Required sender/receiver data that is missing (SF rejects these orders anyway).

    ``role`` is the label shown to the user, e.g. Receiver. The order of the checks is fixed.
    """
    def present(key):
        return (party.get(key) or "").strip()

    problems = []
    if not present("contact"):
        problems.append(_("%s: the contact name is missing", role))
    if not present("country"):
        problems.append(_("%s: the country is missing", role))
    if not present("address"):
        problems.append(_("%s: the street address is missing", role))
    if not (present("phoneNo") or present("telNo")):
        problems.append(_("%s: the phone number is missing", role))
    if not present("postCode"):
        problems.append(_("%s: the postal code is missing", role))
    if not present("regionFirst"):
        problems.append(_("%s: the first-level region (state / province / county) is missing", role))
    if not present("regionSecond"):
        problems.append(_("%s: the second-level region (city / district) is missing", role))
    return problems


def iuop_payment(choice, monthly_card, _=_source_text):
    """IUOP ``(payMethod, payMonthCard)`` for the freight.

    ``monthly``  sender pays on the monthly account: payMethod 1 with the card, which is mandatory;
    ``cash``     sender pays at pick-up: payMethod 1, no card;
    ``receiver`` receiver pays: payMethod 2, and never the sender's card.
    (IUOP's payMethod 3 is a THIRD party, which is not offered.)
    """
    if choice == "receiver":
        return "2", None
    if choice == "monthly":
        if not monthly_card:
            raise SfRuleError([_(
                "Freight is set to the sender's monthly account, but no monthly account number is set")])
        return "1", monthly_card
    if choice == "cash":
        return "1", None
    raise SfRuleError([_("Unknown freight payment method: %s", choice)])


def iuop_tax_payment(payer, monthly_card, domestic=False, _=_source_text):
    """IUOP ``(taxPayMethod, taxPayMonthCard)`` for duties and taxes.

    ``sender`` pays on the monthly account, so a card is required (1) - and SF wants a DDP
    agreement signed for it; ``receiver`` pays (2). A shipment inside one country raises no
    duties, and SF asks for "receiver, cash" then (非跨境订单或无税金产生时选择收方现金支付即可).
    """
    if domestic:
        return "2", None
    if payer == "sender":
        if not monthly_card:
            raise SfRuleError([_(
                "Duties are set to be paid by the sender, but no monthly account number is set")])
        return "1", monthly_card
    if payer == "receiver":
        return "2", None
    raise SfRuleError([_("Unknown payer of the duties: %s", payer)])


DEFAULT_PARCEL_CM = (30.0, 20.0, 15.0)  # length, width, height used when sizes are unknown


def parcel_dimensions_cm(products):
    """Parcel length, width, height in cm from products already converted to cm.

    Items are stacked: widest footprint, summed heights. SF re-measures at pick-up, so when any
    product lacks complete dimensions the default parcel is declared instead of a guess - but
    never a parcel smaller than what is known about the other products.
    """
    known = [p for p in products if p["length_cm"] and p["width_cm"] and p["height_cm"]]
    stacked = (
        float(max(p["length_cm"] for p in known)),
        float(max(p["width_cm"] for p in known)),
        float(sum(p["height_cm"] * p["quantity"] for p in known)),
    ) if known else (0.0, 0.0, 0.0)
    if products and len(known) == len(products):
        return stacked
    return tuple(max(default, size) for default, size in zip(DEFAULT_PARCEL_CM, stacked))


def _two_decimal_weight(kilograms):
    """SF carries weights with two decimals; a light item is never declared weightless."""
    return max(0.01, round(kilograms, 2))


def parcel_weight_kg(lines, default_unit_weight_kg=0.0):
    """The whole parcel's weight in kg: every unit counted, two decimals (SF's precision)."""
    return round(sum((entry.get("unit_weight_kg") or default_unit_weight_kg) * entry["quantity"]
                     for entry in lines), 2)


def declared_total(items):
    """Total declared value: the sum of unit amount x quantity over all items."""
    return sum(item["amount"] * item["quantity"] for item in items)


# Destinations whose receivers must have an email (SF's IUOP_CREATE_ORDER spec, receiverInfo.email)
EMAIL_REQUIRED_COUNTRIES = frozenset("""
    US MX PA GT AR BR BO EC CO PE SR VE UY CL IE EE AT BG BE PL DK DE FR FI NL CZ HR LV LT LU RO NO
    PT SE CH SK SI TR ES GR HU IL IT GB AE OM QA JO EG TG CD GH CM KE ML MA NG TZ UG JP IN SA CA ID MT
    CY VN""".split())
# Cross-border receivers in these need an identity document (receiverInfo.certType / certCardNo)
CERTIFICATE_REQUIRED_COUNTRIES = frozenset({"ID", "TW", "KR"})
_COMPANY_WORDS = ("公司", "co.ltd", "co., ltd", "co.,ltd", "co ltd")


def destination_problems(sender, receiver, _=_source_text):
    """What SF requires for this route on top of the plain fields, as a list of problems.

    ``sender`` and ``receiver`` are the party dicts sent to SF (``email``, ``certType``,
    ``certCardNo``, ``regionFifth``, ``regionSixth`` included for the receiver).
    """
    def present(party, key):
        return (party.get(key) or "").strip()

    problems = []
    country = present(receiver, "country")
    cross_border = country != present(sender, "country")
    if country in EMAIL_REQUIRED_COUNTRIES and not present(receiver, "email"):
        problems.append(_("Receiver: shipments to %s need the receiver's email", country))
    if cross_border and country in CERTIFICATE_REQUIRED_COUNTRIES and not (
            present(receiver, "certType") and present(receiver, "certCardNo")):
        if country == "KR":
            problems.append(_("Receiver: shipments to KR need an identity document type and number "
                              "(Korean personal customs clearance code)"))
        else:
            problems.append(_("Receiver: shipments to %s need an identity document type and number",
                              country))
    if country == "KR":
        if not present(receiver, "regionFifth"):
            problems.append(_("Receiver: shipments to KR need the road name (regionFifth)"))
        if not present(receiver, "regionSixth"):
            problems.append(_("Receiver: shipments to KR need the building number (regionSixth)"))
    if country == "JP" and cross_border:
        for party, role in ((sender, _("Sender")), (receiver, _("Receiver"))):
            address = present(party, "address").lower()
            if any(word in address for word in _COMPANY_WORDS):
                problems.append(_(
                    "%s: a street address on a shipment to Japan must not contain a company "
                    "suffix such as Co.Ltd (it disturbs customs clearance)", role))
    for key, label in (
            ("contact", _("name")), ("company", _("company")), ("address", _("address"))):
        if "_" in present(sender, key):
            problems.append(_(
                "Sender: the %s must not contain an underscore '_' (it disturbs customs clearance)", label))
    return problems


def pickup_appointment(now, hour, lead_minutes=60, workdays=(0, 1, 2, 3, 4)):
    """The next door pick-up time SF can be asked for, as 'yyyy-MM-dd HH:mm'.

    ``now`` is local time at the sender; ``hour`` is the time of day, 15.5 meaning 15:30. Today
    when there is still ``lead_minutes`` to go, otherwise the next working day (Monday-Friday).
    """
    minutes = int(round(hour * 60))
    candidate = now.replace(hour=minutes // 60, minute=minutes % 60, second=0, microsecond=0)
    while candidate.weekday() not in workdays or \
            candidate < now + datetime.timedelta(minutes=lead_minutes):
        candidate = (candidate + datetime.timedelta(days=1)).replace(
            hour=minutes // 60, minute=minutes % 60)
    return candidate.strftime("%Y-%m-%d %H:%M")
