SF Express (IUOP) Delivery — Odoo 18
==================================

Version 18.0.1.2.0 adds per-delivery receiver details to the existing SF module.
Install or upgrade ``delivery_sf_iuop``; no separate address module is needed.

Installation / upgrade
----------------------

* Extract the archive so ``delivery_sf_iuop/__manifest__.py`` is under an Odoo addons path.
* Back up the target database and filestore before an upgrade.
* Restart Odoo so the new Python fields are loaded, refresh the Apps list, then install
  **SF Express (IUOP) Delivery**, or upgrade it if it is already installed.
* CLI equivalent: ``odoo-bin -d <target_database> -u delivery_sf_iuop --stop-after-init``
  using the target instance's normal configuration and addons paths.
* Existing deliveries default to their original recipient. Existing carrier credentials,
  product codes and integration settings are not overwritten.

Usage / 本張送貨單直接填地址
----------------------------

1. 開啟作業類型為交貨／出貨的送貨單，切到「順豐出貨」。草稿階段就看得到此頁。
2. 承運商選 SF Express (IUOP)；收件地址來源選「本張送貨單自訂地址」。
3. 填實際收件人、電話、國家、縣市／省、城市／區、街道、門牌與郵遞區號。
   公司收件另填公司名稱；跨境依目的地補 Email、證件與韓國道路資料。
   也可先按「帶入原收貨地址再修改」，複製成這張單自己的欄位值。
4. 儲存。此操作不建立或更新客戶聯絡人，不改銷售單客戶、發票或原收貨地址。
5. 手動新增的草稿先填出貨商品、數量，再按「標記為待辦」。Order SF 要在
   SF 承運商、非草稿／取消狀態、沒有追蹤號碼時才顯示。
6. 核對「本次順豐收件資料」，再按 Order SF。取得面單後重新核對並貼到包裹。

SF 的收件姓名、電話、地址、國內／跨境判斷、清關及產品碼選擇都以本次自訂資料為準。
Odoo「送貨單」列印的 Delivery Address 也使用本次資料；原銷售單與發票維持原資料。
其他報表及其他承運商不會自動使用順豐自訂欄位。若需改報價／發票地址，另循原流程。

Booking / correction
--------------------

* 尚未建單，可修改本張單的自訂地址；不需要到聯絡人新增案場。
* 已有順豐運單或已完成／取消的庫存作業，收件欄位鎖定；後端寫入也會檢查。
* 未完成出貨且已有運單：先確認順豐取消成功，再改址、重新 Order SF、重印面單。
* 建單逾時或取消結果不明，保留原單與客戶訂單號，先查明順豐狀態，再處理地址。
* 多個目的地需要各自的送貨作業與正確數量；一張送貨單只有一組實際收件資料。

Validation
----------

The original 133 tests plus 24 receiver tests pass (157 total) in isolated Odoo 18.
The receiver tests exercise actual picking/carrier booking, validation, permissions,
cancellation/rebooking and delivery-slip HTML with a fake SF client. A browser check
saves the inline address without a partner, confirms the delivery and checks the report.
No live SF shipment was created. Tests cover both installation and module upgrade.

Dependencies remain Odoo's ``stock_delivery`` and ``sale_stock`` only.
License: LGPL-3.

Customer portal (18.0.1.3.0)
---------------------------

The native customer order page lists all outgoing SF deliveries, including split shipments,
with each delivery's actual receiver, waybill and official SF tracking link. The detail page
shows the shipped goods and an access-controlled Odoo delivery-slip PDF. It reuses sale-order
record/token authorization, verifies delivery membership/company, and never exposes SF labels,
credentials or customs certificates. Browser reads never call SF or write to business records.

``GTS_QUERY_TRACK`` is supported for staff-initiated refresh. Only whitelisted public route
fields are cached, with success time and explicit unavailable/stale states. A changed/cancelled
waybill clears its old events. Optional supplementary polling is disabled per carrier by
default (90-day window, 12-hour interval, 20 records/hour); confirm SF's API permission and
route-notification usage requirements before enabling it. Warehouse completion never implies
carrier collection or delivery. This account returned gateway ``1004 / No permission`` on
2026-12-01; the official tracking link remains usable independently of API permission.
