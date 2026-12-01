# Woow_odoo_delivery_sf

WoowTech 的 Odoo 18 ↔ 順豐速運（SF Express）出貨整合：模組 **`delivery_sf_iuop`**。

從台灣出貨，經順豐推薦的 **IUOP_CREATE_ORDER（國際快遞業務場景接口）** 建單、取消、取得面單與報關發票連結。
授權 **LGPL-3**，授權全文已附於倉庫與模組內。

## 18.0.1.2.0：送貨單直接填本次順豐收件資料

此功能已併入同一個 `delivery_sf_iuop` 模組，安裝或升級順豐套件就有，不需額外地址模組。
出貨送貨單新增「順豐出貨」頁籤，草稿也可見；可切換沿用原收貨地址或直接填本張單的
收件人、電話、國家與詳細地址，不建立／修改客戶聯絡人。原生送貨單列印也採本次地址。
已建運單會鎖定收件資料，先確認物流取消成功，再改址重訂。

**正式站已於 2026-11-30 22:13（台灣時間）升級至 18.0.1.2.0。** 重新整理瀏覽器後，從庫存的出貨送貨單開啟「順豐出貨」。
操作方式見 [本單收件地址說明](docs/本單順豐收件地址_18.0.1.2.0.md)，部署與驗證範圍見 [正式站升級紀錄](docs/正式站升級_2026-11-30.md)。

**2026-12-01（台灣時間）已補測正式面單下載及地址儲存。** 從 S00975／WH/OUT/00832 建立順豐運單，取消前成功下載並核對 PDF，隨後確認取消；正式 API 的 16 個收件欄位、22 次儲存／讀取通過。此輪為 API 驗收；各國實際運送仍待驗收，詳見 [補測紀錄](docs/正式站補測_2026-12-01.md)。

**2026-12-01 已完成正式站逐欄瀏覽器驗收。** 在 S00979／WH/OUT/00835 實際確認銷售單，修改 16 個欄位並完成 20 次儲存／重開；9 張正式站實拍與[完整驗收紀錄](docs/正式站瀏覽器驗收_2026-12-01.md)已補入教學。測試單已取消、臨時帳號停用。

[公開操作教學](https://woowtech-odoo-sf-guide-20261130.toypark1234.chatgpt.site/#production-browser) 與 [完整教學原始檔](docs/guide/index.html) 包含 40 張 Odoo 介面實拍（31 張隔離環境、9 張正式站）、1 張已遮蔽的正式順豐面單預覽及驗收證據；本庫與 Gitea main 同步維護。

## 與 `mommy_delivery_sf` 的關係

這是**獨立重寫**的模組，不依賴、也不包含任何 `mommy_*`（Qingdao Ohm，OPL-1）廠商程式碼：

- `depends` 只有 Odoo 自己的 `stock_delivery`、`sale_stock`；Python 套件只有 Odoo 本來就必備的 `requests`、`cryptography`。
- 運送類型是 `sf_iuop`、欄位前綴 `sf_iuop_`，與廠商模組**不衝突，可並存**。
- 連線與 AES 加密是 WoowTech 自己的程式；訊息格式與在順豐正式環境驗證過的舊實作位元組層級相容
  （2026-11-27 以新舊客戶端互相加解密、比對簽章確認）。
- 本專案的測試用 `tools/odoo.sh`，它的 addons 路徑**只有 Odoo 本身與本專案**：能安裝並通過測試，就證明不需要其他模組。

## 已決定的做法（2026-11-27）

| 項目 | 決定 |
|---|---|
| 取件 | 上門收件（`pickupType=1`） |
| 運費 | 我們付，寄付月結（`payMethod=1` ＋ 月結卡） |
| 關稅 | 我們付，寄方付（`taxPayMethod=1` ＋ 月結卡） |
| 授權 | 獨立 WoowTech 模組，LGPL-3 |
| 目標站 | `aiot.woowtech.io`（WoowTech 正式站，Odoo 18.0-20250807） |
| 順豐帳號 | 已在 IUOP 註冊（客戶編號由順豐提供）；路線：台灣寄台灣、台灣寄國外 |
| 產品碼 | 境內 `INT0005` 順豐特快；跨境 `INT0008` 國際標快（包裹）；港澳菲 `INT0139` 國際標快＋ |

這些是模組的**預設值**，仍可在運送方式上逐一更改。程式依順豐官方規格 `IUOP_CREATE_ORDER`（2026-11-27 讀取）修正，差異見 `docs/上線手冊.md` 第 5 節。

## 目錄

```
addons/delivery_sf_iuop/     模組本體
  models/sf_rules.py         申報與付款規則（純 Python）
  models/sf_client.py        順豐連線、加密、簽章（純 Python）
  models/sf_order.py         訂單訊息組裝（純 Python）
  models/delivery_carrier.py 運送方式：建單、取消、報價
  tests/                     自動測試（見下）
docs/上線手冊.md              安裝、設定、驗收、回滾
docs/SF_索取資料清單.md        要向順豐索取／確認的資料
tools/configure_carriers.py  一次設定好正式站的兩個順豐運送方式（金鑰執行時才輸入，預設只預覽）
tools/                       測試執行腳本
```

## 測試

```bash
tools/run_pure_tests.sh      # 不需要 Odoo：規則 58 項＋連線層 15 項（對假的順豐閘道）
tools/run_odoo_tests.sh      # 隔離 Odoo 18＋內嵌 PostgreSQL，全部 157 項（預設資料庫 dsi_dev）
SF_TEST_DB=dsi_x tools/run_odoo_tests.sh   # 資料庫不存在就「全新安裝」，存在就「升級」
```

測試分六個接縫：① 申報與付款規則 ② 建單 ③ 取消 ④ 運費報價 ⑤ 安裝與權限 ⑥ 連線層（加密、簽章、token、錯誤、日誌）。
**沒有任何測試會連到順豐**：順豐在 ②–⑤ 是假的客戶端，在 ⑥ 是假的閘道（用另一個 AES 函式庫獨立解密）。
測試用的憑證都是明顯的假值（`TEST-…`）。

測試共用 `~/work/odoo-sf-recovery-20261127/runtime/` 的 Odoo 原始碼、虛擬環境與內嵌資料庫
（可用環境變數 `SF_RUNTIME` 指向別處）。

## 還沒做、或要順豐回答的事

見 `docs/上線手冊.md` 第 8 節與 `docs/SF_索取資料清單.md`。
