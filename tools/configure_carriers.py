#!/usr/bin/env python3
"""Set up the SF Express (IUOP) delivery methods on an Odoo database, over XML-RPC.

Every password and key is asked for at run time; nothing is stored and nothing is printed back.
A dry run (the default) only reads: it shows what would change and what data is still missing.

    python3 tools/configure_carriers.py --url https://aiot.woowtech.io --db <database> --login you@woowtech.com \
        --customer-code ICRM-XXXXXXXXXX                                 # dry run: read only
    python3 tools/configure_carriers.py ... --apply                # write the settings (sandbox)
    python3 tools/configure_carriers.py ... --apply --production   # use SF's production gateway

Two delivery methods are set up, because SF's product depends on the destination
(appendix '國際件產品映射碼'):

  SF Express        Taiwan to Taiwan (INT0005 順豐特快) and abroad with 國際標快 (INT0008) to
                    CN, JP, KR, SG, MY, TH, VN, ID, AU, KH, MM, MN
  SF Express 標快+  the other destinations WoowTech ships to (HK, MO, PH) with 國際標快+ (INT0139)

Both: SF collects at the door, WoowTech pays the freight and the duties on the monthly account
(decided 2026-11-27); Integration Level stays "Get Rate" until --auto-ship is given.
Only Python 3's standard library is needed.
"""
import argparse
import getpass
import sys
import xmlrpc.client

STANDARD = ["TW", "CN", "JP", "KR", "SG", "MY", "TH", "VN", "ID", "AU", "KH", "MM", "MN"]
STANDARD_PLUS = ["HK", "MO", "PH"]
POLICY = {
    "sf_iuop_pickup_type": "1",          # 上門收件
    "sf_iuop_pickup_hour": 15.0,
    "sf_iuop_pickup_timezone": "Asia/Taipei",
    "sf_iuop_freight_payment": "monthly",
    "sf_iuop_tax_payer": "sender",
    "sf_iuop_domestic_product_code": "INT0005",
}
SECRET_FIELDS = [            # (field, prompt) - asked for with getpass; an empty answer keeps the value
    ("sf_iuop_app_key", "SF APP Key"),
    ("sf_iuop_app_secret", "SF APP Secret (production)"),
    ("sf_iuop_sandbox_app_secret", "SF APP Secret (sandbox)"),
    ("sf_iuop_aes_key", "SF AES Key"),
    ("sf_iuop_monthly_card", "SF monthly account (月結卡號)"),
]
PRODUCT_FIELDS = ["display_name", "hs_code", "country_of_origin", "sf_iuop_ename", "weight",
                  "sf_iuop_length", "sf_iuop_width", "sf_iuop_height"]


class Odoo:
    def __init__(self, url, db, login, password):
        self.url, self.db, self.password = url.rstrip("/"), db, password
        common = xmlrpc.client.ServerProxy("%s/xmlrpc/2/common" % self.url, allow_none=True)
        self.uid = common.authenticate(db, login, password, {})
        if not self.uid:
            sys.exit("Login refused for %s on %s" % (login, db))
        self.models = xmlrpc.client.ServerProxy("%s/xmlrpc/2/object" % self.url, allow_none=True)

    def call(self, model, method, *args, **kwargs):
        return self.models.execute_kw(self.db, self.uid, self.password, model, method, list(args), kwargs)

    def xmlid(self, module, name):
        found = self.call("ir.model.data", "search_read",
                          [("module", "=", module), ("name", "=", name)], fields=["res_id"])
        return found[0]["res_id"] if found else None


def ask(prompt):
    return getpass.getpass("%s (empty = keep): " % prompt).strip()


def country_ids(odoo, codes):
    found = odoo.call("res.country", "search_read", [("code", "in", codes)], fields=["code"])
    missing = sorted(set(codes) - {row["code"] for row in found})
    if missing:
        print("  ! countries not found in Odoo: %s" % ", ".join(missing))
    return [row["id"] for row in found]


def report(odoo):
    """Read-only: what is still missing before SF will accept orders."""
    print("\n== readiness (read only)")
    module = odoo.call("ir.module.module", "search_read", [("name", "=", "delivery_sf_iuop")],
                       fields=["state", "installed_version"])
    if not module or module[0]["state"] != "installed":
        sys.exit("  ! delivery_sf_iuop is not installed on this database - install it first")
    print("  delivery_sf_iuop %s installed" % module[0]["installed_version"])
    vendor = odoo.call("ir.module.module", "search_read",
                       [("name", "like", "mommy_"), ("state", "=", "installed")], fields=["name"])
    if vendor:
        print("  (also installed, untouched and independent: %s)" % ", ".join(v["name"] for v in vendor))

    taiwan_states = odoo.call("res.country.state", "search_count", [("country_id.code", "=", "TW")])
    print("  Taiwan counties/cities in Odoo: %d%s" % (
        taiwan_states, "" if taiwan_states else "  ! SF needs them (install l10n_tw)"))

    user = odoo.call("res.users", "read", [odoo.uid], fields=["company_id"])[0]
    company = odoo.call("res.company", "read", [user["company_id"][0]], fields=["partner_id"])[0]
    sender = odoo.call("res.partner", "read", [company["partner_id"][0]],
                       fields=["name", "street", "city", "zip", "state_id", "country_id", "phone",
                               "mobile", "email"])[0]
    lacking = [label for label, value in (
        ("street", sender["street"]), ("city / district", sender["city"]), ("zip", sender["zip"]),
        ("county/city (state)", sender["state_id"]), ("country", sender["country_id"]),
        ("phone", sender["phone"] or sender["mobile"])) if not value]
    print("  sender = company address '%s': %s" % (
        sender["name"], "complete" if not lacking else "MISSING " + ", ".join(lacking)))

    products = odoo.call("product.product", "search_read",
                         [("sale_ok", "=", True), ("type", "=", "consu")], fields=PRODUCT_FIELDS,
                         limit=2000)
    gaps = {"HS code": [], "origin": [], "English name (abroad)": [], "weight": [], "size (cm)": []}
    for product in products:
        name = product["display_name"]
        if not product["hs_code"]:
            gaps["HS code"].append(name)
        if not product["country_of_origin"]:
            gaps["origin"].append(name)
        if not product["sf_iuop_ename"]:
            gaps["English name (abroad)"].append(name)
        if not product["weight"]:
            gaps["weight"].append(name)
        if not (product["sf_iuop_length"] and product["sf_iuop_width"] and product["sf_iuop_height"]):
            gaps["size (cm)"].append(name)
    print("  products for sale (goods): %d" % len(products))
    for what, names in gaps.items():
        if names:
            print("    without %-22s %4d  e.g. %s" % (what + ":", len(names), "; ".join(names[:3])))
    return company["partner_id"][0]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--login", required=True)
    parser.add_argument("--apply", action="store_true", help="write the settings (default: dry run)")
    parser.add_argument("--production", action="store_true", help="SF's production gateway")
    parser.add_argument("--auto-ship", action="store_true",
                        help="book with SF when a delivery is validated (default: only via 'Order SF')")
    parser.add_argument("--customer-code", required=True,
                        help="SF customer code (客戶編號, ICRM-...), as SF issued it")
    options = parser.parse_args()

    odoo = Odoo(options.url, options.db, options.login,
                getpass.getpass("Odoo password or API key for %s: " % options.login))
    sender_id = report(odoo)

    main_id = odoo.xmlid("delivery_sf_iuop", "carrier_sf_iuop")
    if not main_id:
        sys.exit("  ! the module's own SF carrier (delivery_sf_iuop.carrier_sf_iuop) is missing")
    plus = odoo.call("delivery.carrier", "search", [("delivery_type", "=", "sf_iuop"),
                                                    ("sf_iuop_product_code", "=", "INT0139")], limit=1)
    common = dict(POLICY, sf_iuop_customer_code=options.customer_code, sf_iuop_sender_id=sender_id,
                  prod_environment=options.production,
                  integration_level="rate_and_ship" if options.auto_ship else "rate")
    plans = [
        ("SF Express", main_id, dict(common, sf_iuop_product_code="INT0008",
                                     country_ids=[(6, 0, country_ids(odoo, STANDARD))])),
        ("SF Express 標快+", plus[0] if plus else None,
         dict(common, sf_iuop_product_code="INT0139",
              country_ids=[(6, 0, country_ids(odoo, STANDARD_PLUS))])),
    ]

    print("\n== delivery methods (%s)" % ("WRITING" if options.apply else "dry run: nothing written"))
    for name, carrier_id, values in plans:
        shown = {k: v for k, v in values.items() if k != "country_ids"}
        print("  %s %s: %s" % ("update" if carrier_id else "create", name, shown))
    print("  environment: %s; credentials: asked for below, never shown" % (
        "PRODUCTION" if options.production else "sandbox"))
    if not options.apply:
        print("\nDry run only. Add --apply to write.")
        return

    secrets = {field: value for field, value in ((f, ask(p)) for f, p in SECRET_FIELDS) if value}
    for name, carrier_id, values in plans:
        values = dict(values, name=name, **secrets)
        if carrier_id:
            odoo.call("delivery.carrier", "write", [carrier_id], values)
        else:
            # created outright (Odoo's copy() renames to "... (copy)" and answers a list over RPC)
            product = odoo.call("delivery.carrier", "read", [main_id], fields=["product_id"])[0]
            carrier_id = odoo.call("delivery.carrier", "create", dict(
                values, delivery_type="sf_iuop", product_id=product["product_id"][0]))
        print("  done: %s (id %s)" % (name, carrier_id))
    missing = odoo.call("delivery.carrier", "read", [main_id], fields=["sf_iuop_app_key"])[0]
    if not missing["sf_iuop_app_key"]:
        print("  ! no APP Key yet: shipping stays refused until SF's keys are entered")
    print("\nNext: the acceptance steps in docs/上線手冊.md (start in the sandbox).")


if __name__ == "__main__":
    main()
