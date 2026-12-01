# SF customer tracking implementation plan

**Goal:** Customers can inspect their order's SF deliveries, delivery slips, receiver address, waybill and tracking events from the Odoo portal.

**Architecture:** Extend the existing SF addon and native sale portal. Every detail route authorizes the sale order before selecting its outgoing SF picking; expose a small presentation dictionary, never labels, credentials or customs certificates. Store only public route fields from the documented GTS_QUERY_TRACK API, show source timestamps, preserve old events on API failure and invalidate them when the waybill changes. Portal page reads never call SF.

**Tech Stack:** Odoo 18 Python/QWeb/HttpCase; SF global encrypted client; isolated PostgreSQL/Odoo in k3s; existing Sites tutorial.

1. Inspect native portal controllers/templates and current SF API contract; probe existing owned shipment read-only.
2. Add pure tracking parser tests for gateway/business errors, matching waybill, empty events, chronological ordering with time zones and untrusted descriptions. Implement in models/sf_tracking.py and client query_tracking.
3. Extend models/stock_picking.py (via a separate tracking model extension) with private cache, staff refresh action and opt-in scheduled refresh; invalidate on tracking/carrier/receiver changes. Add integration tests for cache, cancellation/rebooking, no portal RPC mutation and throttle.
4. Add controllers/portal.py and views/portal_templates.xml. Reuse native sale authorization for order detail; only outgoing SF pickings from that order/company. Display all split deliveries, details, safe PDF link and SF official links. Test two portal customers, anonymous valid/invalid tokens, swapped picking IDs, non-SF/returns and escaped text.
5. Run full addon tests in a fresh isolated database with network denied; capture customer order, tracking detail, pending/unavailable state and mobile view. Do not send mail, create SF orders or charge money.
6. Review changed code, sync GitHub and Gitea main, build the official addon image, deploy through the current production upgrade/backup gate. Re-read current release state before changing it to avoid concurrent-release overwrite.
7. Verify installed version and portal behavior against authorized existing records without modifying business documents. Document exact live API capability/limitations. Add screenshots and customer instructions to the existing public tutorial and publish it.

Official contract: https://openapi-portal.sf.global/document?firstMenu=API&secondMenu=145
The documentation describes query as a supplement to route notifications; do not enable periodic polling by default or claim it is instantaneous. Enable only with account permission and an agreed usage pattern; the official tracking link remains available.
