# -*- coding: utf-8 -*-
{
    'name': "SF Express (IUOP) Delivery",
    'summary': "Ship from Taiwan with SF Express through its IUOP international express API",
    'description': """
SF Express (IUOP) Delivery
==========================

A delivery method that books, cancels and tracks shipments with SF Express through the
IUOP_CREATE_ORDER interface (國際快遞業務場景接口), for parcels sent from Taiwan to Taiwan and the
regions SF serves.

* Declares what the customer paid, per unit, in the order currency; weight in kg, size in cm.
* Never invents data: anything SF would reject is listed in one message before anything is sent.
* Freight and duties can be paid by the sender on the monthly account, or by the receiver.
* A cancellation only counts when SF confirms it.
* The SF credentials are visible to stock managers only; warehouse users still ship and cancel.
* Per-delivery receiver details can be entered without creating a customer contact.
* The receiver workspace is visible on outgoing drafts; delivery slips use the actual address.

Independent of any other SF module: it depends on Odoo's own delivery modules only.
""",
    'author': "WoowTech",
    'website': "https://woowtech.com",
    'category': 'Inventory/Delivery',
    'version': '18.0.1.3.0',
    'license': 'LGPL-3',
    'depends': ['stock_delivery', 'sale_stock'],
    'data': [
        'views/delivery_carrier_views.xml',
        'views/stock_picking_views.xml',
        'views/portal_templates.xml',
        'views/tracking_views.xml',
        'data/tracking_cron.xml',
        'views/report_deliveryslip.xml',
        'views/product_template_views.xml',
        'views/res_partner_views.xml',
        'data/delivery_carrier_data.xml',
    ],
    # both are Odoo's own requirements: nothing extra to install on the server
    'external_dependencies': {'python': ['requests', 'cryptography']},
    'installable': True,
    'application': False,
}
