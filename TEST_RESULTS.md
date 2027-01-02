# ShopEase Full-Stack Backend — Test Results

**Date:** 2026-10-31 (IST)
**Command:** `python3 backend/app.py --port 8123` (from repo root) + `bash /tmp/shopease_test.sh`
**Python:** stdlib only — no packages installed.

## Summary

**39 passed, 0 failed.** Every required endpoint was exercised end-to-end with
curl: health, products (list/filter/search/single/404), admin product creation
(403 without key, 201 with key), register (duplicate → 409), login (wrong
password → 401, malformed JSON → 400), full cart flow (add/update/delete,
stock limits, unauthenticated → 401), checkout (order creation, price snapshot,
stock decrement, cart clear, empty-cart → 400), orders (list/detail,
cross-user isolation → 404), static file serving, and CORS headers.

## Full log

```
=== health ===
PASS: health ok
=== products ===
PASS: 12 products seeded
PASS: product 3 name
PASS: product 999 -> 404
PASS: category filter electronics
PASS: search filter
=== auth ===
PASS: register ok
PASS: no plaintext password in response
PASS: duplicate register -> 409
token format: 2:<hash>  (user_id:hash)
PASS: token starts with user id
PASS: login wrong password -> 401
PASS: login bad json -> 400
PASS: password stored as salt$hash, not plaintext
PASS: login ok
PASS: cart without auth -> 401
=== cart ===
PASS: add to cart
PASS: cart has 2 lines
PASS: cart total
PASS: update qty to 3
PASS: add over stock -> 400
PASS: add missing product -> 404
=== checkout & orders ===
PASS: checkout ok
PASS: second checkout on empty cart -> 400
PASS: order total
PASS: order status
PASS: cart cleared after checkout
PASS: stock decremented (1: 120-3=117)
PASS: order detail items
PASS: orders list has 1
PASS: other user cannot see order -> 404
PASS: other user sees 0 orders
PASS: delete missing cart item -> 404
=== admin product create ===
PASS: no admin key -> 403
PASS: admin create 201
PASS: new product name
=== static serving ===
PASS: index.html served
PASS: js/api.js served
PASS: missing page -> 404
PASS: CORS header present

RESULT: 39 passed, 0 failed
```

## Verified request/response samples

**`GET /api/health`**
```json
{"ok": true, "data": {"status": "ok", "time": "2026-10-31T01:32:18Z"}}
```

**`GET /api/products/3`**
```json
{"ok": true, "data": {"id": 3, "name": "Slim Fit Casual Shirt",
 "description": "Comfortable slim-fit shirt suitable for casual and semi-formal looks. Soft-touch cotton blend.",
 "price": 1199.0, "category": "fashion",
 "image_url": "assets/images/products/slim-fit-shirt.jpg", "stock": 95,
 "created_at": "2026-10-31 01:32:10"}}
```

**`POST /api/register`** → `{"ok": true, "data": {"user": {"id": 2, "name": "QA Bot",
"email": "qa@example.com", "created_at": "..."}, "token": "2:<64-hex-chars>"}}`

**Checkout flow:** added product 1 ×3 (₹899) + product 9 ×1 (₹1799) →
order total ₹4496.0, status `placed`, 2 order items with price snapshots;
cart emptied; product 1 stock 120 → 117.

**Error format:** `{"ok": false, "error": "message"}` with correct HTTP codes
(400/401/403/404/409 verified).

## Notes

- Passwords verified in SQLite as `salt$sha256(salt+password)` — no plaintext.
- Sessions are in-memory (`token = user_id:hash`); server restart invalidates them.
- After testing, the database was reset: `backend/shopease.db` deleted and
  re-seeded with the clean 12 products (0 users, 0 orders).
- `js/api.js` passed a Node syntax check; browser behaviour not tested here
  (no live-browser access in this environment).

## Re-test — 2026-11-10 (IST)

Admin-endpoint batch (`GET /api/admin/orders/:id`,
`GET /api/admin/customers`, `GET /api/admin/revenue`,
`DELETE /api/admin/promo-codes/:id`) tested on a scratch DB from this
commit's `backend/app.py` (port 8131, seeded 70 products).
**31 checks, all passing.**

- Register → checkout with a server promo code (TEST10, 10% off) → order
  placed with the discount stored; admin order detail returns items, the
  customer (name/email) and the timeline (placed); 404 for an unknown id,
  403 without a key or with a wrong key.
- Admin customers lists the buyer with `order_count` 1 and `total_spent`
  above 0; `?q=` filters by email; 403 without a key.
- Admin revenue returns `by_day` (zero-filled), `by_category`, and
  `today`/`week` as `{revenue, orders}`; `?days=7` returns 7 rows;
  403 without a key.
- Deleting the promo code returns 200; checkout with it then fails 400;
  deleting it again or an unknown id returns 404; 403 without a key.
- Regressions: `/api/admin/stats`, `/api/admin/orders`, `/api/orders`
  and order cancel still pass.

---

## Daily upgrade — 2026-11-11 (IST): compare button on every page

`js/products.js` gains the Compare button on product cards (was local-only
since the redesign) and `js/compare.js` is now loaded on all 7 pages that
load `products.js` (categories, checkout, index, my-orders, profile, shop
+ product-details, which already had it), so `CompareTool.toggle` can no
longer throw on a page without the script.

Tested statically on the snapshot files: `js/products.js` passes
`node --check` and carries the Compare button; each of the 6 pages has
exactly one `compare.js` tag placed right after the `products.js` tag;
`product-details.html` was left untouched (it already loaded compare.js).
**17 checks, all passing.**

---

## Daily upgrade — 2026-11-11 (IST): meta copy + design-system sweep

`profile.html`, `checkout.html`, `my-orders.html`, `index.html` and
`categories.html` now say "70 hand-picked products" (the live catalog grew
62 → 70 on 8 Nov; only shop + product-details were updated then) and link
`css/design-system.css` right after `css/style.css`, matching shop.html and
product-details.html.

Tested statically on the snapshot files: each of the 5 pages has exactly
one `design-system.css` link placed right after the `style.css` link,
says "70 hand-picked" in the meta description, og:description (and, on
index.html, the body copy), and has no remaining "62 hand-picked".
**20 checks, all passing.**


---

## Daily upgrade — 2026-11-13 (IST): search suggestions

`GET /api/products/suggest` returns up to 8 `{id, name, price, image_url,
category, stock}` matches ranked name-prefix → name-contains →
description, in-stock first; `ShopEaseAPI.suggestProducts()` wraps it and
`js/search.js` shows a debounced (200 ms) dropdown under the header search
box (click a suggestion to open the product; Escape / click-outside closes;
offline, plain search still works).

Tested 2026-11-13 on a scratch DB from this commit's `backend/app.py`
(port 8141, seeded 70 products): suggest returns ranked matches
(name-prefix first, case-insensitive, `[]` for empty/missing/no-match
queries, `limit` 1–8 ok with 400s for 0/9/non-integer), in-stock matches
rank before out-of-stock ones at the same relevance, and health, products
list/get/search, register, cart add, checkout and order get still pass.
**35 checks, all passing.**


---

## Daily upgrade — 2026-11-13 (IST): related products

`GET /api/products/:id/related` returns up to 8 same-category products
(excluding the product itself), in-stock first, then rating desc, then
name; `?limit=` 1–8 (default 4), 404 for an unknown product.
`ShopEaseAPI.relatedProducts()` wraps it; `js/main.js` feeds the
"You May Also Like" grid on product-details.html from the endpoint first
(`js/api.js` is now loaded on that page) and falls back to the local
catalog when the backend is down.

Tested 2026-11-13 on a scratch DB from this commit's `backend/app.py`
(port 8142, seeded 70 products): related returns same-category only,
excludes self, defaults to 4, `limit` 1–8 ok with 400s for 0/9/non-integer,
404 for an unknown product; in-stock beats a higher rating, in-stock items
rank by rating desc; health, products list/get still pass.
**29 checks, all passing.**


---

## Daily upgrade — 2026-11-13 (IST): order-tracking timeline on My Orders

My Orders now shows a per-order stage timeline (placed → shipped →
delivered, or placed → cancelled) under each order header, fetched from
the existing `GET /api/orders/:id/timeline` via a new
`ShopEaseAPI.getOrderTimeline()` helper; reached stages are green, the
last reached stage is the current one, cancelled shows red, and each
reached stage shows its timestamp. Backend orders only — localStorage
orders keep no timeline and their placeholder stays hidden; a failed
fetch hides that order's timeline instead of breaking the page.

Tested 2026-11-13 on a scratch DB from the live `backend/app.py` (port
8143, seeded 70 products): timeline stages arrive in order with correct
reached flags for a fresh order and after cancelling (placed →
cancelled), 401 unauthenticated, 403 for another user's order, 404 for
an unknown order; the page's own renderOrderTimeline() was executed in
Node for placed/delivered/cancelled payloads (step order, reached/current
classes, dates); orders list and cancel still pass.
**30 checks, all passing.**


---

## Daily upgrade — 2026-11-14 (IST): DB performance indexes

`backend/schema.sql` gains three indexes that were missing live
(`idx_products_category`, `idx_cart_user`, `idx_orders_user`,
`idx_reviews_product` and `idx_wishlist_user` already existed):
`idx_products_price` on `products(price)`, `idx_products_stock` on
`products(stock)` and `idx_orders_created_at` on `orders(created_at)`.
`init_db()` re-runs `schema.sql` on every startup, so the indexes are
also created on databases built from the older schema — no separate
migration step is needed. README documents the full index list.

Tested 2026-11-14 on a scratch DB (port 8151): a database seeded from
the OLD schema had none of the three indexes; after starting the app
with the new `schema.sql` all three appear in `sqlite_master` on the
right columns, the five pre-existing indexes are untouched, and health,
product list (including a price-sorted list), register, cart, checkout
and orders list still pass.
**32 checks, all passing.**


---

## Daily upgrade — 2026-11-14 (IST): low-stock admin endpoint

`GET /api/admin/low-stock?threshold=` (default 5, 1–100, admin-key auth
like the other admin endpoints) returns `{threshold, count, items}` —
products with `stock <= threshold`, lowest stock first.
`ShopEaseAPI.adminLowStock()` wraps it, and the admin dashboard's Low
stock panel now calls the endpoint (with a threshold input + Refresh
button) instead of paging the whole catalogue and filtering in the
browser; a failed fetch shows an inline note and the rest of the
dashboard still loads. README documents the endpoint.

Tested 2026-11-14 on a scratch DB from this commit's `backend/app.py`
(port 8152, seeded 70 products with five pinned stocks 0/2/5/6/100):
no key → 403, wrong key → 403, `?key=` query auth works; default
returns exactly the products with stock ≤ 5, sorted ascending, stock 6
excluded; `?threshold=1` matches the DB count; 0/101/non-integer → 400;
health, products list and admin stats still pass.
**34 checks, all passing.**


---

## Daily upgrade — 2026-11-14 (IST): recently viewed products

New `js/recently-viewed.js` (localStorage only, no API calls): every
product-details visit is recorded by `loadProductDetails()` in
`js/main.js` (guarded, so the page works if the script is absent) and a
"Recently viewed" strip renders into `#recentlyViewedGrid` on shop.html
and product-details.html — at most 8 products, most recent first,
re-viewing moves a product to the front instead of duplicating it, the
product being viewed is excluded from its own strip, and the section
hides itself when the list is empty. Cards reuse
`createHomepageProductCard`, so the strip matches "You May Also Like".
README documents the feature. (This replaces the planned orders
filter + pagination frontend wiring: `GET /api/orders?status=&page=&per_page=`
already exists live, backend and `ShopEaseAPI.getOrders()` included.)

Tested 2026-11-14: the module was executed in Node with localStorage /
document stubs — empty storage → `[]`, 3 records in most-recent-first
order, re-visit dedupes and moves to front, 11 records keep the newest
8, corrupt stored JSON → `[]`, bad `record()` calls are no-ops, empty
render returns 0 and hides the section, render returns the count and
excludes the `?id=` product; both pages pass `node --check` and serve
200 with the strip from the live backend on a scratch DB (port 8153),
health and products list still pass.
**42 checks, all passing.**


---

## Daily upgrade — 2026-11-15 (IST): My Orders status filter

`my-orders.html` gains a Status filter (All statuses / Placed /
Shipped / Delivered / Cancelled) in the page header. Signed in, the
selection is passed to `ShopEaseAPI.getOrders({status})` so the live
backend filters (`GET /api/orders?status=`); signed out, the same
filter runs client-side over the device-only orders, where a missing
or "Confirmed" status counts as "placed". The empty state names the
selected status when a filter yields nothing, and the order count
reflects the filtered list.

Tested locally (test_shopease_2026-11-15_item1.py, port 8161, scratch
DB, live `backend/app.py`): 19 checks, all passing — select options,
normalizer mappings (missing/"Confirmed" -> placed), diff discipline,
plus a live register -> cart -> checkout flow proving
`?status=placed` returns the order, `?status=delivered` returns none,
an invalid status is a 400, and plain `/api/orders` still returns the
array.


---

## Daily upgrade — 2026-11-15 (IST): Low-stock badges

`stockBadgeHtml(product)` in `js/products.js` renders "Only N left"
(0 < stock ≤ 5) or "Out of stock" (stock 0) and nothing when stock is
unknown, so the offline fallback catalog never shows a wrong badge.
The badge appears under the price on shop-grid cards
(`createProductCard`) and the `filters.js` fallback card, and as a
stock line under the price on product-details.html
(`renderProductDetails` in `js/main.js`); styles live in
`css/components.css` (`.low-stock-badge`, `.out-of-stock-badge`,
`.product-stock-line`). Seed data: four products now have genuinely
low stock (cargo pants 3, running shoes 2, noise buds 4, yoga mat 0)
— previously all 70 were 44–159, so the badge could never appear on a
fresh database. Existing live databases are untouched (seed.py only
runs on fresh setup).

Tested locally (test_shopease_2026-11-15_item2.py, port 8162, scratch
DB, live `backend/app.py`): 24 checks, all passing — the real
`stockBadgeHtml` executed in Node over the boundary cases (1–5 low,
0 out, 6+ and unknown hidden), diff discipline (additive everywhere
except the 4 intended seed stock changes), plus a live flow: the API
reports the seeded low stocks (3/2/4/0), checkout decrements the
low-stock product 3 -> 2, and the out-of-stock product still lists
with stock 0.


---

## Daily upgrade — 2026-11-15 (IST): Price-range filter that works

Bug: the shop page's maximum-price slider did nothing — `js/filters.js`
looked for an element id `maxPrice` that `shop.html` never had, so
`applyShopFilters()` always fell back to a hard ₹5000 cap and the 4
products priced above ₹5000 were silently hidden from the shop grid.
Fixed by wiring the real `#priceFilter` slider (its top end is set
from the catalog max on load, so nothing is hidden by default) and
adding a minimum-price input (`#minPrice`); the ₹ labels update live
and both reset in "Clear filters". `GET /api/products` also gained
`?min_price=` / `?max_price=` (numbers ≥ 0, min ≤ max, else 400).

Tested locally (test_shopease_2026-11-15_item3.py, port 8163, scratch
DB, snapshot `backend/app.py`): 20 checks, all passing — the real
`js/filters.js` executed in a Node VM against a stub DOM (slider top
end becomes the ₹70,000 catalog max, the ₹69,999 product is visible
again, min/max filtering and Clear-filters reset all work), plus live
API checks: range 1000–2000 returns only in-range products, min > max
/ negative / non-numeric are 400s, and the range composes with
category + sort.

## Daily upgrade — 2026-11-18 (IST)

### 1. Coupon validation wired end-to-end (backend + checkout)

`POST /api/promo-codes/validate` (new, auth required) checks a code against
a cart subtotal without consuming a use; `js/checkout.js` Apply now calls
it for a pre-check before the order is placed (the checkout page already
sent `promo_code` to `POST /api/checkout`, which validates server-side —
now shoppers see the confirmed discount, or the exact rejection reason,
up front instead of only at order time). `backend/seed.py` seeds
`WELCOME10` (10%, no minimum), `FESTIVE15` (15%, min ₹999) and `MEGA20`
(20%, min ₹1,999); re-seeding refreshes the offer but never resets `uses`.

Test: `test_shopease_2026-11-18_item1.py` — rebased backend on port 8131,
fresh DB seeded (70 products, 3 promo codes). **39/39 passed**, including:
validate returns 200 + discount 89.9 for `WELCOME10` on ₹899 and does not
consume a use; case-insensitive codes; `FESTIVE15` 400 below ₹999 and 225
off on ₹1,500; `MEGA20` 399.8 off on ₹1,999; unknown/missing code and
non-numeric subtotal → 400; no auth → 401; expired code → 400; `max_uses=1`
code validates, then a checkout consumes its one use and it stops
validating; checkout with `WELCOME10` → 201, order stores `promo_code` +
`discount_amount` 89.9, total 809.1, product 1 stock 47 → 46; checkout with
a bad code → 400 and no order; checkout without a promo still works;
products/search/reviews/orders/admin promo-codes endpoints still healthy;
re-seed keeps `WELCOME10` uses at 1.

Rebase note: the 2026-11-17 staging was built on a pre-13-Nov base, so
this item was re-transplanted onto the live head (`85ac5560`, 2026-11-19) — the checkout Apply pre-check now uses the live `getShopEaseApiBase()` helper instead of the old inline localhost pattern, so validation reaches the PythonAnywhere backend from GitHub Pages too. Only the
validate route + method, the promo-code seed data, the checkout Apply
pre-check, the coupon-hint paragraph and its style, and the README /
TEST_RESULTS entries were carried over. Live features that a wholesale
push would have reverted are preserved: notify-me endpoint + `stock_alerts`
table, product suggest / related endpoints, admin low-stock endpoint,
price-range filter, order search + status filter, saved addresses, and
`compare.js`. (The staged copy's footer "Contact Us" column is not on
live — verified against the live file — so it was not carried over.)

JS pre-check: `test_shopease_2026-11-19_item1_js.js` — Node VM harness, real live `getShopEaseApiBase()` from `js/products.js` + the rebased `applyCoupon()` — **8/8 passed**: on `siddartha-jamandla.github.io` the validate call goes to `https://siddarthashopease.pythonanywhere.com/api/promo-codes/validate`; on localhost to `http://localhost:8000`; no token shows "Sign in to use a coupon code." with no fetch; a rejected code shows the server error and stores nothing. Backend re-run on the 2026-11-19 tree: `test_shopease_2026-11-19_item1.py` **39/39 passed**.
Deploy note: the live site needs one `python3 backend/seed.py` run (or a
fresh deploy) before `WELCOME10` / `FESTIVE15` / `MEGA20` exist in the
production database.

### 2. Recently viewed strip on the home page

`index.html` now renders the live "Recently viewed" strip (the same
section markup shop.html uses: `section.related-products` +
`#recentlyViewedGrid`, filled by the existing `js/recently-viewed.js`
from localStorage, hidden when the list is empty), placed after Featured
Products and before the promo banner, with the script included after
`js/main.js` in the same order as shop.html. The strip's
`.related-products` styles were copied verbatim from live
`css/product.css` into `css/style.css` — index.html never loaded
product.css, and neither does shop.html, so the strip was unstyled on
every page that renders it; it is now styled everywhere. No backend
change; no new API — the live `RecentlyViewed` object
(`record`/`render`, max 8, deduped, most recent first) is reused as-is.

Note: the 2026-11-17 staging for this item was a conflicting duplicate
implementation (its own storage key, its own render function and a Clear
button) — it was not pushed. Only the home-page strip, using the live
implementation, is in this item.

Test: `test_shopease_2026-11-18_item2.js` — Node VM harness, real live
`js/products.js` + `js/recently-viewed.js`, stub DOM/localStorage.
**16/16 passed**, including: one `#recently-viewed-section` with shop
markup and the live grid id; script after `main.js`; strip after Featured
Products and before the promo banner; `.related-products` rules in
`style.css`; empty list hides the section and leaves the grid empty;
seeded 3 products render as cards most-recent-first with INR prices;
`record()` moves a re-viewed product to the front without duplicating
and caps the list at 8; corrupt stored value hides the section; the
product in `?id=` is excluded from the strip.

### 3. Buy Again from My Orders (frontend)

`my-orders.html`: a "Buy Again" button on each order card and a
`buyAgain()` that re-adds the order's still-buyable items to the cart
(skips missing / out-of-stock items, clamps quantities to stock on hand,
merges with the existing cart), toasts what was added/skipped, then opens
`cart.html`. Unknown stock (offline fallback catalog) means buyable,
unclamped.

Rebase note: the 2026-11-17 staging was built on a pre-13-Nov base, so
only the button and the function were transplanted onto the live head
(`db0b6a75`) — the live order-search + status-filter CSS/JS, status
timeline, Cancel button and saved-address handling are untouched. One
adaptation: the staged lookup used `getOrders()` (device-only orders),
but live orders can also come from the backend, so the rebased lookup
follows the live pattern used by `viewOrder`/`printOrder`:
`backendOrders || getOrders()` (backend items are normalised so `id` is
the product id, which `buyAgain()` already accepts).

Test: `test_shopease_2026-11-18_item3.js` — Node VM harness, real live
`js/products.js` + the rebased `my-orders.html` inline script, stub
DOM/localStorage. **8/8 scenarios passed**, including: 6 local orders
render with a Buy Again button calling `buyAgain('501')`; all in stock
→ both items in the cart + redirect to `cart.html`; merge with an
existing cart (1 → 3); out-of-stock item skipped with a "1 unavailable
skipped" toast; all out of stock / unknown product → nothing added, no
redirect; quantity clamped to stock on hand (99 wanted, 5 in stock → 5);
empty order and unknown order id toast correctly; unknown stock means
buyable, unclamped.

### 4. Server-side shipping fee at checkout (backend + My Orders)

The checkout page already showed a ₹99 delivery fee below ₹999 (FREE
at/above), but the backend never charged it: `POST /api/checkout`
stored `total = subtotal − discount`, so a ₹500 order showed ₹599 on
the page and was charged ₹500. The server now computes the fee itself
(`FREE_SHIPPING_THRESHOLD = 999`, `SHIPPING_FEE = 99` in `backend/app.py`),
stores it as `orders.shipping_fee` (added to `schema.sql` + an
`_ensure_column` migration for existing databases), and `summary`
reports `subtotal` (before fee and discount), `discount_amount` and
`shipping_fee`. `js/checkout.js` takes the fee from the checkout
response, so the order-success page shows the server’s figure, and
`my-orders.html` renders `summary.shipping_fee` instead of a hardcoded
FREE. The client-sent `shipping`/`total` are still ignored — the
server remains the authority on every money figure.

Test: `test_shopease_2026-11-20_item1.py` — live backend on a scratch DB.
**16/16** backend checks passed, including: checkout
below ₹999 charges subtotal + ₹99; checkout at/above ₹999 charges no fee;
promo discount + fee compose (fee on the pre-discount subtotal); the
stored order carries `shipping_fee` and `summary` reports it; an old
database without the column is migrated on startup. JS:
`test_shopease_2026-11-20_item1_js.js` — Node harness, real live
`my-orders.html` inline script. **6/6** scenarios passed,
including: a backend order with `summary.shipping_fee` 99 renders
shipping ₹99 (not FREE), fee 0 renders FREE, and an order without the
field (old server) falls back to FREE.

### 5. Delivery instructions at checkout (backend + checkout + My Orders)

There was nowhere to tell the courier anything: checkout had no
instructions field and the order carried none. `checkout.html` now
has an optional "Delivery instructions" box (500 chars) in the
address section; `js/checkout.js` sends it as `delivery_notes` when
filled in, keeps it on the local order for the success page, and
`POST /api/checkout` validates it (string, at most 500 chars) and
stores it as `orders.delivery_notes` (added to `schema.sql` + an
`_ensure_column` migration). The order view exposes it, the
order-success page shows it under the delivery address, and My Orders
shows it in the order detail (HTML-escaped on both pages).

Test: `test_shopease_2026-11-20_item2.py` — live backend on a scratch DB.
**16/16** backend checks passed, including: notes are
stored and returned on the order; absent notes store as empty;
501 characters are rejected with 400; a non-string value is rejected
with 400; whitespace-only notes store as empty. JS:
`test_shopease_2026-11-20_item2_js.js` — Node harness, real live
`my-orders.html` inline script. **7/7** scenarios passed,
including: a backend order with notes carries them through
`normalizeBackendOrder`, an order without notes carries an empty
string, and a note containing markup is escaped in the detail view.

### 6. Customer reviews on the product page (frontend)

The reviews API existed (table, POST/GET endpoints, average rating on
the product page) but no page ever called it — a shopper could neither
read nor write a review. `product-details.html` now has a "Customer
reviews" section (list + write-a-review form) before Related Products,
and `js/main.js` loads it on every product page: the list renders from
`GET /api/products/:id/reviews` (stars, title, comment, reviewer, date,
live average, header rating refreshed from the same figures), and
signed-in shoppers get the form (rating 1–5, title, comment). A second
submit updates the existing review — the API returns 409 for a
duplicate, the form retries with PUT — and the shopper’s own review
is prefilled in the form with an "Update review" button. Guests see a
log-in prompt instead of the form; all review text is HTML-escaped
before rendering. No backend change: the endpoints already existed.

Test: `test_shopease_2026-11-20_item3.js` — Node VM harness, real
live `js/main.js` reviews block + `product-details.html` section, stub
DOM + `ShopEaseAPI`. **15/15** scenarios passed, including:
two reviews render with stars, title, comment, reviewer and date; the
summary shows the live average and count; an empty list shows the
"be the first" message; a guest sees the log-in prompt and no form;
a signed-in shopper sees the form; the shopper’s own review is
prefilled with an "Update review" button; submitting posts the review
and reloads the list; a 409 duplicate retries with PUT; markup in a
review is escaped, not rendered.

---

## Daily upgrade — 2026-11-23 (IST): estimated delivery date at checkout

Checkout now stores `orders.estimated_delivery` — the order date + 4 days
(`YYYY-MM-DD`, `ESTIMATED_DELIVERY_DAYS = 4`), computed server-side from
UTC, never trusted from the client. Added to `schema.sql` + an
`_ensure_column` migration (old orders backfill to `""`), exposed by the
order view on create/get/list, copied by `js/checkout.js` onto the local
order for the success page, and shown as "Expected delivery by 27 November
2026" in the order-success Delivery box (existing `formatDate`) and as
"Expected delivery: 27 Nov 2026" in the My Orders detail (existing
`formatOrderDate`, carried through `normalizeBackendOrder`). Orders placed
before this field existed show the old "Estimated within 3–7 business days"
fallback on the success page and nothing in My Orders.

Test: `test_se4.py` — live backend on a scratch DB. **11/11** backend
checks passed, including: checkout sets the date to today + 4 days
(2026-11-27), fee + notes still work, order detail and list carry the
date, free-shipping orders get it too, and the old-DB migration (LIVE
schema with no `estimated_delivery`) gains the column on startup with
pre-existing orders defaulting to `""`. JS: `test_se4_js.js` — Node
harness, real live `my-orders.html` / `order-success.html` inline scripts.
**8/8** scenarios passed, including: the date carries through
`normalizeBackendOrder`, a missing date becomes `""`, fee + notes still
carried, both date formatters render 2026-11-27, both detail templates show
the date, and `checkout.js` copies it from the checkout payload.
`node --check` clean on `js/checkout.js` and both pages' inline scripts.


## Daily upgrade — 2026-11-29 (IST): timing-safe admin-key comparison

Every admin-key check in `backend/app.py` used plain `!= ADMIN_KEY`, which
short-circuits on the first mismatching character and leaks, through timing,
how many leading characters of a guessed key are right. All seven sites now
go through one helper, `_admin_key_ok(key)` (`secrets.compare_digest`,
same pattern as the existing `verify_password`): `/api/errors` (query/header),
product create/update/delete (`X-Admin-Key` header), admin order-status move,
`/api/admin/stats`, and `_require_admin_key` itself (which covers the promo-code
admin endpoints). Non-string keys return `False` instead of raising.

Test: `test_shopease_2026-11-29_item1.py` — live backend on a scratch DB with
`SHOPEASE_ADMIN_KEY=test-admin-key-123`. **15/15** checks passed, including:
wrong key (query and header) → 403 on `/api/errors`, `/api/admin/stats`,
product create and the admin order-status move; correct key → 200/201 on all
four; empty key → 403; a key sharing the correct prefix but a wrong suffix →
403; the promo-code list (via `_require_admin_key`) → 403 wrong / 200 right;
and a source check that no `!= ADMIN_KEY` comparison remains in `app.py`.


---

## Daily upgrade — 2026-11-30 (IST): literal product search (SE1)

Public product search treated `%` and `_` as LIKE wildcards, so searching
`100%` matched every product containing `100` plus anything, and a bare `%`
matched everything. A `_like_escape` helper (helpers section, mirroring
LearnHub's) now escapes backslash, `%` and `_`, and both public search sites
use it with `ESCAPE '\'`: `GET /api/products?q=` (`_api_products_list`)
and the ranked `GET /api/products/suggest` (`_api_products_suggest`,
prefix/contains patterns plus all four LIKEs in the ranked query). Search
terms now match literally; normal search and suggestion ranking are
unchanged.

Test: `test_shopease_2026-12-01_item1.py` — live backend on a scratch DB (rebuilt 2026-11-30, rebased onto live head cf4ea875 and re-run 2026-12-01). **16/16** checks passed: health 200; `_like_escape` present and used with `ESCAPE` in both the list and suggest queries; seeded `100%`/`Under_score` products; literal `100%`/`Under_score` searches find them; a bare `%`/`_` returns only literal matches, not the whole catalog; plain `cotton` search and suggest ranking still work.


---

## Daily upgrade — 2026-11-30 (IST): estimated delivery on checkout (SE2)

The checkout page only showed the delivery estimate after the order was
placed (order-success page / My Orders). The order summary now shows
"Estimated delivery: <date>" before placing the order: `checkout.html`
gains the row (after Shipping), and `js/checkout.js` fills it on load
via `showEstimatedDeliveryDate()` with today + 4 days — the same rule
the server uses for the order's `estimated_delivery` (order date + 4
days). Frontend only; `backend/app.py` untouched.

Test: `test_shopease_2026-11-30_item2.py` — snapshot files served by the
live backend on a scratch DB, plus `node --check` on `js/checkout.js`.
**11/11** checks passed, including: `node --check` clean; the real
`showEstimatedDeliveryDate()` run in Node against a stubbed document
fills "4 Dec 2026" (today + 4 days); the served `/checkout.html` (200)
contains the Estimated delivery row; a real order through the live
backend gets `estimated_delivery` 2026-12-04, the same day the JS shows.


---

## Daily upgrade — 2026-12-01 (IST): literal admin customer search (SE3)

The admin customer search (`GET /api/admin/customers?q=`,
`_api_admin_customers`) had the same LIKE-wildcard hole as the public
search: a `%` in the query matched every customer. It now reuses SE1's
`_like_escape` helper with `ESCAPE '\'` on both the name and email
clauses, so admin searches match literally. (Built 2026-11-30, rebased
onto live head cf4ea875 + SE1 and pushed 2026-12-01; push order SE1
then SE3.)

Test: `test_shopease_2026-12-01_item3.py` — live backend on a scratch DB (re-run 2026-12-01). **15/15** checks passed: health 200; SE1's helper still present; admin-customers search uses `ESCAPE`; registered `Perc%ent`/`Under_score`/`Plain` users; admin list returns all users; bare `%`/`_` find only the matching user; literal `Perc%ent`/`Under_score` searches work; plain search still works; no-match search returns empty; public bare-`%` search still literal in this snapshot.


---

## Daily upgrade — 2026-12-01 (IST): out-of-stock products cannot be added to the cart (SE4)

Product cards showed an "Out of stock" badge but the Add to Cart button
stayed enabled, so an out-of-stock item could enter the localStorage
cart and only fail at checkout. `createProductCard` in
`js/products.js` now renders the button `disabled` with the label "Out
of Stock" when `isOutOfStock(product)` is true (known stock <= 0;
unknown stock never counts as out), the click handler in
`initializeProductButtons` returns early for the same check, and
`.add-to-cart-btn:disabled` in `css/components.css` greys the button
out. The product-details page already hid its buttons when out of
stock, so this closes the same hole on the shop grid.

Test: `test_shopease_2026-12-01_item4.py` — `node --check` on the
changed JS, the real card template rendered in Node for stock 0 / 3 /
null / -1, and a live-backend scratch-DB check. **13/13** checks
passed: `node --check` clean; `isOutOfStock` helper + disabled/label
template + click guard present; the `:disabled` style present and
`css/components.css` still CRLF; rendered cards: stock 0 and -1 show
a disabled "Out of Stock" button, stock 3 and null show an enabled
"Add to Cart" button with the right badge; the live server still
rejects a stock-0 cart add (400 "Only 0 in stock") and accepts a
stock-5 add (201).
---

## Daily upgrade — 2026-12-04 (IST): security headers on every response (SE1)

`backend/app.py` had CORS headers but no security headers at all. A
new `_security_headers()` helper now sends `X-Content-Type-Options:
nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy:
strict-origin-when-cross-origin`, and `Permissions-Policy:
camera=(), microphone=(), geolocation=()` alongside `_cors_headers()`
at all five response sites (`_send_json`, `do_OPTIONS`, and the three
`_serve_static` paths), so API JSON, preflight, static pages, and 404s
are all covered.

Test: `test_shopease_2026-12-04_item1.py` — item1 snapshot backend on
a scratch DB, header checks on `/api/health`, `/api/products`, a 401
login failure, an OPTIONS preflight, a static page, and a 404, plus
regression checks that health/products still respond normally.
**18/18** checks passed.
---

## Daily upgrade — 2026-12-04 (IST): keyboard navigation + ARIA for search suggestions (SE2)

Search suggestions could only be clicked. `js/search.js` now tracks
an `activeSuggestion` index: ArrowDown/ArrowUp move it with
wrap-around via the pure `nextSuggestionIndex` helper, the highlighted
link gets an `.active` style plus `aria-selected`, the input mirrors
it through `aria-activedescendant`, and Enter opens the highlighted
product instead of searching. The input is a combobox
(`aria-expanded`/`aria-controls`/`aria-autocomplete`) and the
dropdown a listbox of options; closing the list resets the highlight
and the ARIA state.

Test: `test_shopease_2026-12-04_item2.py` — `node --check` on the
changed JS, the real `nextSuggestionIndex` extracted and exercised in
Node (first/last/wrap/empty cases), static wiring checks for the
arrow-key handler, Enter branch, listbox/option/combobox attributes
and CRLF preservation, and a live-backend health check on the
cumulative snapshot. **22/22** checks passed.
---

## Daily upgrade — 2026-12-04 (IST): dynamic sitemap.xml + robots.txt (SE3)

Neither file existed. `backend/app.py` now answers `GET
/sitemap.xml` with a database-generated sitemap (static pages,
distinct categories as `shop.html?category=...`, every product as
`product-details.html?id=...` with `lastmod` from `created_at`),
building absolute URLs from the Host header and
`X-Forwarded-Proto`, XML-escaping every location. A new root
`robots.txt` allows public pages, disallows admin/API/account/
checkout paths, and references the sitemap; the existing static
server serves it as `text/plain`.

Test: `test_shopease_2026-12-04_item3.py` — item3 snapshot backend on
a scratch DB: sitemap status/content-type, XML well-formedness,
static/category/product URL coverage against the seeded catalogue,
Host and forwarded-proto handling, `POST /sitemap.xml` rejected with
405, robots.txt served with the expected rules, and health/products
regression checks. **18/18** checks passed.


---
## Daily upgrade — 2026-12-05 (IST): cache headers + ETag conditional GET (SE1)

No `Cache-Control`/`ETag` existed anywhere. `_serve_static` now sends
`ETag` + `Last-Modified` with `no-cache` for HTML and
`public, max-age=3600` for CSS/JS/images/fonts, answering matching
`If-None-Match` / `If-Modified-Since` with a bodyless 304 via a new
`_not_modified()` helper; `_send_json` adds `Cache-Control: no-store`,
the sitemap `no-cache`, and both 404 paths `no-store`.

Test: `test_shopease_2026-12-05_item1.py` — item1 snapshot backend on
a scratch DB. **22/22** checks passed, including: health/products 200
with `no-store`; HTML ETag/Last-Modified/`no-cache`; matching, weak
and `*` `If-None-Match` → 304 with empty body and security headers
kept; stale tag → 200; current/old/garbled `If-Modified-Since` →
304/200/200; CSS `max-age=3600` + conditional 304; sitemap `no-cache`;
branded 404 `no-store`; HEAD still 200 with ETag and no body.


---
## Daily upgrade — 2026-12-05 (IST): JSON request-body hardening (SE2)

`_read_json()` read an unbounded body, `int()`-crashed on a garbled
`Content-Length`, and let non-object JSON reach `body.get(...)`
callers — all 500s or worse. It now enforces
`MAX_JSON_BODY_BYTES = 64 * 1024` (413 over), 400s on garbled/negative
lengths, invalid/non-UTF8 JSON, and non-object JSON, and keeps
empty-body-as-`{}`.

Test: `test_shopease_2026-12-05_item2.py` — cumulative item2 backend
on a scratch DB. **18/18** checks passed, including: register 201 /
login 200 unchanged; ~70 KiB body → 413 with a clear message, ~60 KiB
body accepted (201); list/string/number/null/bool JSON → 400 "must be
an object"; invalid JSON and non-UTF8 → 400; empty body → field
validation 400; raw-socket garbled and negative `Content-Length` →
400; server healthy afterwards; item1 static serving intact.


---
## Daily upgrade — 2026-12-05 (IST): reduced-motion support + accessible toast (SE3)

No `prefers-reduced-motion` handling existed despite 38
animation/transition rules and smooth scrolling; the toast div had
`aria-live` only on cart.html. `css/style.css` gains a reduced-motion
block (scroll-behavior auto, animation/transition durations
collapsed), and `showToast()` in `js/main.js` sets
`role="status"`/`aria-live="polite"` when missing and resets the hide
timer on repeat toasts (`toastHideTimer`).

Test: `test_shopease_2026-12-05_item3.py` — Node VM harness running
the real `showToast` against a stub DOM with fake timers, static CSS
checks, CRLF preservation, and the cumulative snapshot served by the
live backend. **23/23** checks passed, including: aria-live/role set,
message + visibility, 2500 ms timer, second toast clears the first
timer and replaces the message, hide/reshow, existing cart.html
markup untouched, missing toast element safe, `node --check` clean,
style.css pure CRLF, main.js CRLF preserved. Existing
`tests/api-base.test.js` is unchanged from live head: 4 pass / 1
pre-existing fail (expects 2 `getShopEaseApiBase()` calls in
checkout.js, actual 3) — not touched by this item.

- 2026-12-06: skip-link on all 20 pages (href=#main-content, main landmark id + tabindex=-1; shop.html gained a <main> wrapper), focus-visible styling in css/style.css.

- 2026-12-06: canonical link added to the 7 public pages that lacked one (shop, categories, about, contact, faq, terms, privacy-policy), matching index.html; stops query-string variants being indexed as duplicates.

- 2026-12-06: gzip compression for JSON API responses and static text assets (html/css/js/json/xml/txt/svg/md) when the client sends Accept-Encoding: gzip and the body is over 512 bytes; Content-Encoding + Vary headers set, identity otherwise.

- 2026-12-28: noindex/nofollow meta added to the 404 page and the 10 private pages (admin, cart, checkout, login, register, profile, my-orders, wishlist, forgot-password, order-success), matching the robots.txt Disallow list.

- 2026-12-28: og:image + Twitter summary_large_image card meta added to the 8 public pages (hero-fashion.jpg, the homepage hero image), so shared links show a preview.

- 2026-12-28: login-lock 429 now sends Retry-After: 900 (LOGIN_LOCK_SECONDS) via ApiError.retry_after, so clients know exactly when to retry instead of guessing.
- 2026-12-28: fixed stale tests/api-base.test.js assertion — checkout.js now has 3 getShopEaseApiBase() call sites (was 2 when the test was written), so the suite passes again.

- 2026-12-30: shared `escapeHtml()` helper in js/main.js; homepage
  product card (badge, image, alt, icon, category, name) and hero
  bestseller card now escape catalog fields before innerHTML, so
  admin-entered markup renders as text (stored-XSS guard).
- 2026-12-30: cart (items + saved-for-later) and checkout summary
  escape product name/category/brand/icon/image and the shopper's
  size/color options before innerHTML (escapeHtml fallback guard
  for pages without main.js).
- 2026-12-30: wishlist cards and the compare modal (image, name,
  category, brand, description) escape catalog fields before
  innerHTML — completing the storefront escaping pass.

- 2026-12-31: shop product cards (js/products.js) escape badge,
  name, brand and image before innerHTML, numeric id/rating/reviews
  coerced (escapeHtml fallback guard) — stored-XSS guard.
- 2026-12-31: category sections/cards (js/categories.js) escape
  config title/description/icon, product badge/name/category/icon/
  image; slug attribute-escaped and URL-encoded in shop links.
- 2026-12-31: filtered product cards (js/filters.js) escape badge,
  name, category, icon and image before innerHTML — finishing the
  catalog escaping pass across shop/category/filter views.

- 2027-01-01: added tests/escape-html.test.js — unit tests for the
  shared escapeHtml() helper (markup, quotes/attribute context,
  null/undefined/number inputs), so the storefront stored-XSS guard
  cannot silently regress. Run: node --test tests/escape-html.test.js

- 2027-01-02: README API reference now documents the three live
  endpoints it was missing — POST /api/newsletter/subscribe,
  POST /api/contact and GET /api/errors (admin) — with request
  fields, validation limits and status codes checked against
  backend/app.py handlers.
