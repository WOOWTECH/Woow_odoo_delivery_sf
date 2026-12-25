# -*- coding: utf-8 -*-
import logging
import re

import pytz
from markupsafe import Markup

from odoo import fields, models
from odoo.exceptions import UserError

from . import sf_order, sf_rules
from .sf_client import SfClientError, SfIuopClient

_logger = logging.getLogger(__name__)

# Who may see the SF credentials. The shipping code reads them through sudo(), so ordinary
# warehouse users can still book and cancel shipments without ever seeing them.
CREDENTIAL_GROUP = 'stock.group_stock_manager'

# Official Taiwan tracking page. Enter the waybill there; do not assume an unsupported deep link.
TRACKING_URL = "https://htm.sf-express.com/tw/tc/dynamic_function/waybill/"

PICKUP_TYPES = [
    ('0', 'Drop off at an SF point / arrange the courier yourself'),
    ('1', 'SF collects at the door'),
]
FREIGHT_PAYMENTS = [
    ('monthly', 'Sender, on the monthly account'),
    ('cash', 'Sender, paid at pick-up'),
    ('receiver', 'Receiver pays'),
]
TAX_PAYERS = [
    ('sender', 'Sender pays the duties, on the monthly account'),
    ('receiver', 'Receiver pays the duties'),
]


class DeliveryCarrier(models.Model):
    _inherit = 'delivery.carrier'

    delivery_type = fields.Selection(
        selection_add=[('sf_iuop', 'SF Express (IUOP)')], ondelete={'sf_iuop': 'cascade'})

    # --- credentials: stock managers only -----------------------------------------------------
    sf_iuop_app_key = fields.Char("APP Key", groups=CREDENTIAL_GROUP)
    sf_iuop_app_secret = fields.Char("APP Secret (Production)", groups=CREDENTIAL_GROUP)
    sf_iuop_sandbox_app_secret = fields.Char("APP Secret (Sandbox)", groups=CREDENTIAL_GROUP)
    sf_iuop_aes_key = fields.Char(
        "AES Key", groups=CREDENTIAL_GROUP,
        help="The AES key of the SF application; every IUOP message is encrypted with it.")
    sf_iuop_customer_code = fields.Char(
        "Customer Code", groups=CREDENTIAL_GROUP,
        help="SF's customer code (looks like ICRM-XXXXXXXXXX); sent with every order.")
    sf_iuop_monthly_card = fields.Char(
        "Monthly Account", groups=CREDENTIAL_GROUP,
        help="SF monthly settlement card number: needed when freight or duties are paid by the sender "
             "on the monthly account.")

    sf_iuop_tracking_sync = fields.Boolean(
        "Synchronise SF tracking (needs route query access)", default=False,
        help="SF's GTS_QUERY_TRACK is a supplement to its route notifications. Confirm your access "
             "and how to use it with SF first, then enable the supplementary synchronisation every "
             "12 hours. Without it, customers can still look the parcel up on the SF website.")

    # --- settings -----------------------------------------------------------------------------
    sf_iuop_domestic_product_code = fields.Char(
        "Product Code (inside one country)", default='INT0005',
        help="SF's product for a shipment that stays in the sender's country. INT0005 is the "
             "one proven Taiwan to Taiwan; which products are open to the account is for SF to say.")
    sf_iuop_product_code = fields.Char(
        "Product Code (abroad)", default='INT0008',
        help="SF's product for a cross-border shipment (see SF's appendix of international "
             "product codes): INT0008 (standard, parcel) for CN, JP, KR, SG, MY, TH, VN, ID, AU, KH, "
             "MM, MN; other destinations (e.g. HK, MO, PH) need INT0139 (standard plus, parcel) - use "
             "a second carrier limited to those countries. INT0014 (parcel) is the economy service.")
    sf_iuop_pickup_type = fields.Selection(
        PICKUP_TYPES, string="Pickup", default='1', help="How SF collects the parcel.")
    sf_iuop_pickup_hour = fields.Float(
        "Pick-up Time", default=15.0,
        help="Door pick-up: the time of day SF is asked to come. Today when there is still an hour "
             "to go, otherwise the next working day (Monday to Friday).")
    sf_iuop_pickup_timezone = fields.Char(
        "Pick-up Time Zone", default='Asia/Taipei',
        help="The sender's time zone, as SF names it, e.g. Asia/Taipei.")
    sf_iuop_freight_payment = fields.Selection(
        FREIGHT_PAYMENTS, string="Freight Paid By", default='monthly')
    sf_iuop_tax_payer = fields.Selection(
        TAX_PAYERS, string="Duties & Taxes Paid By", default='sender',
        help="Who pays import duties and taxes on cross-border shipments.")
    sf_iuop_default_unit_weight = fields.Float(
        "Default Unit Weight (kg)", digits=(8, 3),
        help="Used for a product that has no weight. Left at 0, a product without weight stops the "
             "shipment and is named in the error instead.")
    sf_iuop_sender_id = fields.Many2one(
        'res.partner', string="Sender Address",
        help="Where parcels are sent from. Empty: the warehouse's address, then the company's.")

    # ------------------------------------------------------------------------------------------
    # Odoo's carrier interface (delivery_type 'sf_iuop' -> sf_iuop_<method>)
    # ------------------------------------------------------------------------------------------

    def sf_iuop_rate_shipment(self, order):
        # IUOP has no rate API and the freight is billed to our SF account. What the customer is
        # charged is Odoo's own carrier pricing (fixed margin, free-over) on a base of zero.
        return {"success": True, "price": 0.0, "error_message": False, "warning_message": False}

    def sf_iuop_get_tracking_link(self, picking):
        return TRACKING_URL

    def sf_iuop_send_shipping(self, pickings):
        """Book each picking with SF; returns one ``{exact_price, tracking_number}`` per picking.

        Everything SF would reject (missing party data, goods without price, weight, origin ...)
        is reported together for the whole batch before anything is sent, and nothing is
        invented to fill a gap.
        """
        # The credentials are readable by stock managers only, so the carrier is read with sudo;
        # the pickings stay in the caller's environment and keep their access rules.
        carrier = self.sudo()
        _ = self._sf_iuop_text_env()._
        missing = carrier._sf_iuop_missing_settings()
        if missing:
            raise UserError(_("SF carrier %(carrier)s is missing settings: %(settings)s",
                              carrier=carrier.name, settings=", ".join(missing)))

        # The whole batch is checked before the first order is sent: a later picking's error
        # must not follow an earlier picking that is already booked at SF.
        orders, reports = [], []
        for picking in pickings:
            order, problems = carrier._sf_iuop_build_order(picking)
            if problems:
                reports.append("%s\n%s" % (
                    _("Cannot create the SF shipment for %s:") % picking.name, "\n".join(problems)))
            else:
                orders.append((picking, order))
        if reports:
            raise UserError("\n\n".join(reports))

        client = carrier._sf_iuop_client()
        results = []
        for picking, order in orders:
            order_no = order["customerOrderNo"]
            _logger.info("[SF IUOP] Creating order %s", order_no)

            recovered = None
            try:
                outcome = sf_rules.create_outcome(client.create_order(order), _=_)
                if outcome.status in ("duplicate", "no_waybill"):
                    # SF may already hold the order (e.g. an earlier attempt timed out)
                    recovered = carrier._sf_iuop_find_waybill(client, order_no)
            except Exception as error:  # noqa: BLE001 - whatever the client raised, say it plainly
                reason = carrier._sf_iuop_scrub(error)
                _logger.error("[SF IUOP] Error creating order %s: %s", order_no, reason)
                raise UserError(_("SF IUOP shipment failed: %s") % reason) from None

            if recovered:
                # Never hand one parcel's waybill to two deliveries (two databases sharing an SF
                # account can produce the same delivery name).
                owner = self.env['stock.picking'].sudo().search([
                    ('carrier_tracking_ref', '=', recovered), ('id', '!=', picking.id)], limit=1)
                if owner:
                    raise UserError(_(
                        "SF already holds an order numbered %(order)s, and its waybill %(waybill)s "
                        "is recorded on %(other)s, so it was not given to %(picking)s.",
                        order=order_no, waybill=recovered, other=owner.name, picking=picking.name))
                outcome = outcome._replace(status="created", waybill=recovered)

            if outcome.status in ("duplicate", "no_waybill"):
                raise UserError(_(
                    "SF holds the order %(order)s but returned no waybill number (%(detail)s). "
                    "Look it up in the SF portal by this order number and enter the waybill "
                    "number by hand - do not create the order again.",
                    order=order_no, detail=outcome.detail))
            if outcome.status != "created":
                _logger.error("[SF IUOP] Order %s failed: %s", order_no, outcome.detail)
                raise UserError(_("SF IUOP shipment failed for %(order)s: %(detail)s",
                                  order=order_no, detail=outcome.detail))

            carrier._sf_iuop_store_shipment(picking, order_no, outcome)
            results.append({'exact_price': 0, 'tracking_number': outcome.waybill})
        return results

    def sf_iuop_cancel_shipment(self, pickings):
        """Cancel at SF. Odoo clears the tracking number as soon as this returns without raising, so
        a cancellation SF did not explicitly confirm must raise and leave the shipment alone."""
        carrier = self.sudo()
        for picking in pickings:
            carrier._sf_iuop_cancel(picking)

    # ------------------------------------------------------------------------------------------
    # Credentials and the client
    # ------------------------------------------------------------------------------------------

    def _sf_iuop_text_env(self):
        """Environment in whose language booking and cancellation messages are written.

        Normally the language of the user who books. A delivery can also be booked by code that
        has no user language (scheduled actions, integrations); the message is then written in the
        company's language, and never silently in English when the site has one other language
        (zh_TW first when it has several). Only the text is switched: the order data sent to SF is
        read in the caller's own environment, exactly as before.
        """
        if self.env.context.get('lang'):
            return self.env
        installed = [code for code, _name in self.env['res.lang'].get_installed()]
        lang = (self.company_id or self.env.company).partner_id.lang
        if lang not in installed or lang.startswith('en'):
            local = [code for code in installed if not code.startswith('en')]
            if len(local) == 1 or 'zh_TW' in local:
                lang = local[0] if len(local) == 1 else 'zh_TW'
        return self.with_context(lang=lang if lang in installed else 'en_US').env

    def _sf_iuop_app_secret(self):
        """The APP Secret of the environment in use: production or sandbox."""
        return self.sf_iuop_app_secret if self.prod_environment else self.sf_iuop_sandbox_app_secret

    def _sf_iuop_missing_settings(self):
        """Labels of the settings IUOP_CREATE_ORDER cannot work without."""
        _ = self._sf_iuop_text_env()._
        secret_label = (_("APP Secret (Production)") if self.prod_environment
                        else _("APP Secret (Sandbox)"))
        required = [
            (self.sf_iuop_app_key, _("APP Key")),
            (self._sf_iuop_app_secret(), secret_label),
            (self.sf_iuop_aes_key, _("AES Key")),
            (self.sf_iuop_customer_code, _("Customer Code")),
        ]
        return [label for value, label in required if not value]

    def _sf_iuop_client(self):
        try:
            return SfIuopClient(
                app_key=self.sf_iuop_app_key, app_secret=self._sf_iuop_app_secret(),
                aes_key=self.sf_iuop_aes_key, sandbox=not self.prod_environment,
                translate=self._sf_iuop_text_env()._)
        except SfClientError as error:
            raise UserError(str(error)) from None

    def _sf_iuop_scrub(self, text):
        """``text`` with this carrier's credentials masked (the client already avoids quoting them;
        this is the second wall)."""
        return sf_rules.redact(text, [
            self.sf_iuop_app_key, self.sf_iuop_app_secret, self.sf_iuop_sandbox_app_secret,
            self.sf_iuop_aes_key])

    # ------------------------------------------------------------------------------------------
    # Building the order
    # ------------------------------------------------------------------------------------------

    def _sf_iuop_build_order(self, picking):
        """``(order, problems)`` for one picking. Everything SF would reject is collected into
        ``problems`` (and ``order`` is None) so it can be reported before anything is sent."""
        _ = self._sf_iuop_text_env()._
        sender = self._sf_iuop_sender(picking)
        sender_info = self._sf_iuop_party(sender, sender.commercial_partner_id.name, cargo_type=2)
        receiver_info = self._sf_iuop_receiver_info(picking)
        domestic = bool(sender_info["country"]) and sender_info["country"] == receiver_info["country"]

        problems = (sf_rules.party_problems(sender_info, _("Sender"), _=_)
                    + sf_rules.party_problems(receiver_info, _("Receiver"), _=_)
                    + sf_rules.destination_problems(sender_info, receiver_info, _=_))
        if picking.sf_iuop_receiver_mode == 'custom':
            if not (picking.sf_iuop_receiver_street or '').strip() and not (
                    picking.sf_iuop_receiver_street2 or '').strip():
                problems.append(
                    _("Receiver: the street address (street / house number) is missing"))
            if picking.sf_iuop_receiver_kind == 'company' and not receiver_info['company'].strip():
                problems.append(
                    _("Receiver: a company delivery needs the actual receiving company"))
            if ((self.country_ids and picking.sf_iuop_receiver_country_id not in self.country_ids)
                    or (self.state_ids and picking.sf_iuop_receiver_state_id not in self.state_ids)
                    or (self.zip_prefix_ids and not re.match(
                        '|'.join('^' + prefix for prefix in self.zip_prefix_ids.mapped('name')),
                        (picking.sf_iuop_receiver_zip or '').upper()))):
                problems.append(
                    _("Receiver: the actual delivery address is outside this carrier's countries / "
                      "regions / postal codes; choose the right SF carrier"))
        lines = self._sf_iuop_declaration_lines(picking)
        items = self._sf_iuop_collect(
            problems, sf_rules.declaration_items, lines,
            sender_country=sender_info["country"], receiver_country=receiver_info["country"],
            default_unit_weight_kg=self.sf_iuop_default_unit_weight, _=_) or []
        parcel_size = self._sf_iuop_parcel_size(picking)
        monthly_card = self.sf_iuop_monthly_card
        pay_method, pay_month_card = self._sf_iuop_collect(
            problems, sf_rules.iuop_payment, self.sf_iuop_freight_payment, monthly_card, _=_
        ) or (None, None)
        tax_pay_method, tax_pay_month_card = self._sf_iuop_collect(
            problems, sf_rules.iuop_tax_payment, self.sf_iuop_tax_payer, monthly_card,
            domestic=domestic, _=_) or (None, None)
        pickup_time = None
        if self.sf_iuop_pickup_type == '1':
            pickup_time = self._sf_iuop_collect(problems, self._sf_iuop_pickup_time)
        if problems:
            return None, problems

        currency = self._sf_iuop_declared_currency(picking)
        return sf_order.build_order(
            customer_code=self.sf_iuop_customer_code,
            customer_order_no=self._sf_iuop_order_no(picking),
            sender=sender_info, receiver=receiver_info, items=items,
            product_code=self.sf_iuop_domestic_product_code if domestic else self.sf_iuop_product_code,
            currency=currency.name,
            declared_value=currency.round(sf_rules.declared_total(items)),
            pay_method=pay_method, pay_month_card=pay_month_card,
            tax_pay_method=tax_pay_method, tax_pay_month_card=tax_pay_month_card,
            total_weight=sf_rules.parcel_weight_kg(lines, self.sf_iuop_default_unit_weight),
            pickup_type=self.sf_iuop_pickup_type, parcel_size=parcel_size,
            pickup_time=pickup_time,
            pickup_timezone=self.sf_iuop_pickup_timezone if pickup_time else None), []

    @staticmethod
    def _sf_iuop_collect(problems, rule, *args, **kwargs):
        """Run a rule; its problems are added to ``problems`` and None is returned on failure."""
        try:
            return rule(*args, **kwargs)
        except sf_rules.SfRuleError as error:
            problems.extend(error.problems)
            return None

    def _sf_iuop_sender(self, picking):
        """Where the parcel is sent from: the carrier's sender address, else the warehouse's,
        else the company's."""
        warehouse_partner = picking.picking_type_id.warehouse_id.partner_id
        return self.sf_iuop_sender_id or warehouse_partner or picking.company_id.partner_id

    def _sf_iuop_receiver_info(self, picking):
        """Read the chosen source without creating a contact, even a temporary database one."""
        if picking.sf_iuop_receiver_mode != 'custom':
            receiver = picking.partner_id
            company = receiver.commercial_partner_id
            return self._sf_iuop_party(
                receiver, company.name if company.is_company else '',
                cargo_type=2 if company.is_company else 1, receiver=True)
        country = picking.sf_iuop_receiver_country_id
        city = picking.sf_iuop_receiver_city or ''
        state = picking.sf_iuop_receiver_state_id.name or ''
        return {
            'contact': picking.sf_iuop_receiver_name or '',
            'company': (picking.sf_iuop_receiver_company or '') if picking.sf_iuop_receiver_kind == 'company' else '',
            'country': country.code or '',
            'postCode': picking.sf_iuop_receiver_zip or '',
            'regionFirst': state or (city if country and not country.state_ids else ''),
            'regionSecond': city,
            'address': ' '.join(part for part in (
                state, city, picking.sf_iuop_receiver_street, picking.sf_iuop_receiver_street2) if part),
            'phoneNo': picking.sf_iuop_receiver_phone or '',
            'email': picking.sf_iuop_receiver_email or '',
            'cargoType': 2 if picking.sf_iuop_receiver_kind == 'company' else 1,
            'certType': picking.sf_iuop_receiver_cert_type or '',
            'certCardNo': picking.sf_iuop_receiver_cert_no or '',
            'regionFifth': picking.sf_iuop_receiver_road or '',
            'regionSixth': picking.sf_iuop_receiver_building or '',
        }

    @staticmethod
    def _sf_iuop_party(partner, company, cargo_type, receiver=False):
        # SF is given the address as: state, city, street, street2 (blank parts left out)
        address = " ".join(part for part in (
            partner.state_id.name, partner.city, partner.street, partner.street2) if part)
        # SF requires both region levels. A country Odoo knows no states for (a city state such
        # as Singapore) names its city as the first level as well.
        first_region = partner.state_id.name or (
            partner.city if partner.country_id and not partner.country_id.state_ids else "")
        party = {
            "contact": partner.name or "",
            "company": company or "",
            "country": partner.country_id.code or "",
            "postCode": partner.zip or "",
            "regionFirst": first_region or "",
            "regionSecond": partner.city or "",
            "address": address,
            "phoneNo": partner.phone or partner.mobile or "",
            "email": partner.email or "",
            "cargoType": cargo_type,
        }
        if receiver:
            party.update({
                "certType": partner.sf_iuop_cert_type or "",
                "certCardNo": partner.sf_iuop_cert_no or "",
                "regionFifth": partner.sf_iuop_road or "",
                "regionSixth": partner.sf_iuop_building or "",
            })
        return party

    def _sf_iuop_pickup_time(self):
        """When SF is asked to collect at the door: 'yyyy-MM-dd HH:mm' in the pick-up time zone."""
        _ = self._sf_iuop_text_env()._
        try:
            zone = pytz.timezone(self.sf_iuop_pickup_timezone or "")
        except pytz.UnknownTimeZoneError:
            raise sf_rules.SfRuleError([_(
                "The time zone set for the door pick-up is not valid: %s",
                self.sf_iuop_pickup_timezone or _("(empty)"))]) from None
        if not 0 <= self.sf_iuop_pickup_hour < 24:
            raise sf_rules.SfRuleError([_(
                "The time set for the door pick-up is not valid: %s", self.sf_iuop_pickup_hour)])
        now = pytz.utc.localize(fields.Datetime.now()).astimezone(zone).replace(tzinfo=None)
        return sf_rules.pickup_appointment(now, self.sf_iuop_pickup_hour)

    def _sf_iuop_order_no(self, picking):
        """Unique per delivery. SF refuses a customerOrderNo it has seen before, so booking again
        after a cancellation gets a new number (-R1, -R2 ...)."""
        if picking.sf_iuop_cancel_count:
            return "%s-R%s" % (picking.name, picking.sf_iuop_cancel_count)
        return picking.name

    @staticmethod
    def _sf_iuop_declared_currency(picking):
        """The currency the goods are declared in: the one the customer was charged in."""
        return picking.sale_id.currency_id or picking.company_id.currency_id

    @staticmethod
    def _sf_iuop_shipped_moves(picking):
        """The moves that are going into the parcel: a cancelled move is not shipped."""
        return picking.move_ids_without_package.filtered(lambda move: move.state != 'cancel')

    @staticmethod
    def _sf_iuop_move_units(move):
        """Units of the product going into the parcel: the picked/reserved quantity, else the
        demand - converted from the move's unit of measure (a dozen, say) to the product's."""
        quantity = move.quantity or move.product_uom_qty
        return move.product_uom._compute_quantity(quantity, move.product_id.uom_id, round=False)

    def _sf_iuop_declaration_lines(self, picking):
        """The picking's goods as plain dicts for ``sf_rules.declaration_items``.

        The unit price is what the customer is charged on the sale line (after discount, without
        tax), in the order currency. A move without a sale line, or a line given away, falls back
        to the catalogue price, converted. Quantities, prices and weights are per unit of the
        product."""
        company = picking.company_id
        currency = self._sf_iuop_declared_currency(picking)
        # product weights are in the database's weight unit (kg, or lb when the system says so)
        weight_uom = self.env['product.template']._get_weight_uom_id_from_ir_config_parameter()
        kilogram = self.env.ref('uom.product_uom_kgm')
        lines = []
        for move in self._sf_iuop_shipped_moves(picking):
            product = move.product_id
            sale_line = move.sale_line_id
            unit_price = 0.0
            if sale_line and sale_line.product_uom_qty:
                unit_price = sale_line.product_uom._compute_price(
                    sale_line.price_subtotal / sale_line.product_uom_qty, product.uom_id)
            if unit_price <= 0:
                # customs still needs a value: the catalogue price
                unit_price = company.currency_id._convert(
                    product.list_price, currency, company, fields.Date.context_today(self))
            lines.append({
                "name": product.name,
                "ename": product.sf_iuop_ename,
                "quantity": self._sf_iuop_move_units(move),
                "unit_price": currency.round(unit_price),
                "origin_country": product.country_of_origin.code,
                "hs_code": product.hs_code,
                "unit_weight_kg": weight_uom._compute_quantity(product.weight, kilogram, round=False),
            })
        return lines

    def _sf_iuop_parcel_size(self, picking):
        """Parcel length, width, height in cm from the product dimensions (entered in cm)."""
        return sf_rules.parcel_dimensions_cm([{
            "length_cm": move.product_id.sf_iuop_length,
            "width_cm": move.product_id.sf_iuop_width,
            "height_cm": move.product_id.sf_iuop_height,
            "quantity": self._sf_iuop_move_units(move),
        } for move in self._sf_iuop_shipped_moves(picking)])

    # ------------------------------------------------------------------------------------------
    # After SF answered
    # ------------------------------------------------------------------------------------------

    def _sf_iuop_find_waybill(self, client, order_no):
        """Ask SF for the waybill of an order it may already hold; None when it cannot be found."""
        try:
            result = client.query_order(order_no, self.sf_iuop_customer_code)
        except Exception as error:  # noqa: BLE001
            _logger.warning("[SF IUOP] Lookup of order %s failed: %s", order_no,
                            self._sf_iuop_scrub(error))
            return None
        return sf_rules.find_waybill(result)

    def _sf_iuop_store_shipment(self, picking, order_no, outcome):
        """Keep what SF returned on the picking and tell the chatter."""
        _ = self._sf_iuop_text_env()._
        parts = [Markup("<b>%s:</b> %s") % (_("Tracking Number"), outcome.waybill)]
        if outcome.route_label:
            parts.append(Markup("<b>%s:</b> %s") % (_("Route Label"), outcome.route_label))
        if outcome.coding:
            parts.append(Markup("<b>%s:</b> %s") % (_("Coding"), outcome.coding))
        if outcome.label_url:
            parts.append(Markup("<b>%s:</b> <a href='%s'>%s</a>") % (
                _("Label URL"), outcome.label_url, _("Print Label")))
        if outcome.invoice_url:
            parts.append(Markup("<b>%s:</b> <a href='%s'>%s</a>") % (
                _("Invoice URL"), outcome.invoice_url, _("Print Invoice")))
        if not outcome.label_url:
            parts.append(Markup("<i>%s</i>") % _(
                "SF returned no label link (for instance when an order was recovered after a "
                "timeout): print the label from the SF portal."))
        picking.write({
            'sf_iuop_order_no': order_no,
            'sf_iuop_label_url': outcome.label_url or False,
            'sf_iuop_invoice_url': outcome.invoice_url or False,
        })
        picking.message_post(body=Markup("%s<br/>%s") % (
            _("Shipment created via SF IUOP"), Markup("<br/>").join(parts)))

    def _sf_iuop_cancel(self, picking):
        _ = self._sf_iuop_text_env()._
        waybill_no = picking.carrier_tracking_ref
        if not waybill_no:
            # Nothing was recorded, so there is nothing to cancel
            picking.message_post(body=_("SF shipment cancelled (no waybill assigned)"))
            return
        if not self.sf_iuop_customer_code:
            raise UserError(_("SF Customer Code is required for cancellation. Please configure it "
                              "on the carrier."))

        # The number the order was booked under, as stored; a delivery booked before it was
        # stored falls back to the derived number.
        order_no = picking.sf_iuop_order_no or self._sf_iuop_order_no(picking)
        client = self._sf_iuop_client()
        try:
            result = client.cancel_order(order_no, self.sf_iuop_customer_code, waybill_no)
        except Exception as error:  # noqa: BLE001
            reason = self._sf_iuop_scrub(error)
            _logger.error("[SF IUOP] Cancel of %s failed: %s", order_no, reason)
            raise UserError(_("SF IUOP cancel failed: %s") % reason) from None

        confirmed, detail = sf_rules.cancel_outcome(result, _=_)
        if not confirmed:
            _logger.error("[SF IUOP] Cancel of %s not confirmed: %s", order_no, detail)
            raise UserError(detail)

        picking.write({
            'carrier_tracking_ref': '',
            'carrier_price': 0.0,
            'sf_iuop_cancel_count': (picking.sf_iuop_cancel_count or 0) + 1,
            'sf_iuop_order_no': False,
            'sf_iuop_label_url': False,
            'sf_iuop_invoice_url': False,
        })
        picking.message_post(body=_("SF IUOP shipment cancelled: %s") % waybill_no)
