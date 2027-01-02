# ShopEase E-Commerce — Full-Stack Edition

A complete e-commerce web app: storefront (HTML/CSS/JS) + **Python REST API**
(standard library only) + **SQLite** database.

> Built with the skills on my resume: **Python, JavaScript, SQL, HTML/CSS** —
> no frameworks, no paid services, everything runs with a plain `python3`.

## Live Demo

**[https://siddarthashopease.pythonanywhere.com/](https://siddarthashopease.pythonanywhere.com/)** — the full app running live: storefront, REST API, and database.

---

## Architecture

```
┌─────────────────────────────┐
│  Frontend (browser)         │
│  *.html + css/ + js/        │
│  js/api.js  →  ShopEaseAPI  │──┐
└─────────────────────────────┘  │  HTTP/JSON
                                 │  (CORS enabled)
┌─────────────────────────────┐  │
│  Backend  backend/app.py    │◄─┘
│  http.server (stdlib)       │
│  ├─ REST API  (/api/...)   │
│  ├─ auth: token = user_id:hash (in-memory sessions)
│  ├─ passwords: sha256(salt + password)
│  └─ static file server (serves the frontend for local dev)
└──────────────┬──────────────┘
               │ sqlite3 (stdlib)
┌──────────────▼──────────────┐
│  backend/shopease.db        │
│  users · products           │
│  cart_items · orders        │
│  order_items                │
└─────────────────────────────┘
```

**Offline mode:** `js/api.js` automatically falls back to a `localStorage`
store when the backend is unreachable, so every page keeps working on
GitHub Pages or when opened as plain files.

---

## Quick start

Requirements: Python 3.8+ (no packages to install).

```bash
# Linux / macOS
./run.sh

# Windows
run.bat

# ...or manually, from the repo root:
python3 backend/seed.py      # create DB + upsert the 70-product catalog (idempotent)
python3 backend/app.py       # start API + frontend server
```

Then open **http://localhost:8000/** in your browser.

Optional configuration — copy `backend/.env.example` to `backend/.env`:

```bash
cp backend/.env.example backend/.env
# then edit SHOPEASE_PORT and SHOPEASE_ADMIN_KEY
```

---

## API reference

Base URL (local dev): `http://localhost:8000`
All responses are JSON: success → `{ "ok": true, "data": ... }`,
error → `{ "ok": false, "error": "message" }` with the HTTP status code.

Auth: send `Authorization: Bearer <token>` (token returned by register/login).

| Method | Endpoint              | Auth | Description |
|--------|-----------------------|------|-------------|
| GET    | `/api/health`         | –    | Liveness check → `{status:"ok", time}` |
| GET    | `/api/products`       | –    | List products. Filters: `?category=`, `?q=` (alias `?search=`), `?min_price=` / `?max_price=` (numbers ≥ 0, min ≤ max, else 400). Search terms match literally: `%` and `_` in `?q=` match themselves, not as wildcards. Sort: `?sort=newest\|price_asc\|price_desc\|name_asc\|name_desc\|rating_asc\|rating_desc` (unrated products sort last). Pagination: `?page=&per_page=` (1–100, default 20) → `{items, page, per_page, total, total_pages}`; plain array otherwise |
| GET    | `/api/products/:id`   | –    | Single product (404 if missing); includes `average_rating` and `review_count` |
| GET    | `/api/products/suggest` | –    | Search suggestions for the header autocomplete: `?q=` (empty query → `[]`), `?limit=` (1–8, default 5) → `[{id, name, price, image_url, category, stock}]`, name-prefix first, then name-contains, then description; in-stock first. Search terms match literally (`%` and `_` match themselves, not as wildcards). |
| GET    | `/api/products/:id/related` | – | Related products: same category, excludes the product itself, in-stock first, then rating desc, then name; `?limit=` (1–8, default 4); 404 if the product is missing |
| POST   | `/api/products/:id/notify-me` | – | Back-in-stock alert: `{email}` (no login needed) → `{subscribed, already_registered, product_id, email}`. 404 if the product is missing; 400 for a missing/invalid email, and 400 when the product is in stock (there is nothing to wait for). Re-registering the same email+product returns 200 without a duplicate row. The alert list is never exposed by any endpoint |
| GET    | `/api/products/:id/reviews` | – | Reviews for a product (paginated, newest first) → `{items, page, per_page, total, total_pages, average_rating}`; each item has `user_name` |
| POST   | `/api/products/:id/reviews` | user | Add a review: `{rating}` (int 1–5, required), `{title?, comment?}`; 409 if you already reviewed (use PUT) |
| PUT    | `/api/products/:id/reviews` | user | Update your own review (404 if you haven't reviewed) |
| DELETE | `/api/products/:id/reviews` | user | Delete your own review (404 if you haven't reviewed) |
| POST   | `/api/products`       | admin key (`X-Admin-Key`) | Create product: `name`, `price`, `category?`, `description?`, `image_url?`, `stock?` |
| PUT    | `/api/products/:id`   | admin key (`X-Admin-Key`) | Partial update of any product field (validated like create); 404 if missing |
| DELETE | `/api/products/:id`   | admin key (`X-Admin-Key`) | Delete product; carts cascade automatically; 409 if referenced in past orders |
| GET    | `/api/wishlist`         | user | Your wishlist with product details (each item has `average_rating`/`review_count`), newest first |
| POST   | `/api/wishlist`         | user | `{product_id}` — idempotent add: 201 when added, 200 when already present |
| DELETE | `/api/wishlist/:productId` | user | Remove from wishlist (404 if not in your wishlist) |
| POST   | `/api/register`       | –    | `{name, email, password}` (≥6 chars) → `{user, token}` |
| POST   | `/api/login`          | –    | `{email, password}` → `{user, token}`. Brute-force protection: 5 failed attempts within 15 minutes lock the email for 15 minutes (429); a successful login resets the counter. Wrong email and wrong password both return the same generic 401, so the lockout never reveals whether an email is registered |
| GET    | `/api/me`             | user | Your profile: `{id, name, email, created_at}` (401 without a token) |
| PUT    | `/api/me`             | user | Update your name/email: `{name, email}` — email must be valid and unique (409 if taken) |
| POST   | `/api/me/change-password` | user | `{current_password, new_password}` (new password 6–128 chars; 401 if the current password is wrong) |
| GET    | `/api/cart`           | user | Cart with product details → `{items, total, count}` |
| POST   | `/api/cart`           | user | `{product_id, quantity?}` — adds or increments (checks stock) |
| PUT    | `/api/cart/:id`       | user | `{quantity}` — update; `0` removes the item |
| DELETE | `/api/cart/:id`       | user | Remove item (404 if not yours) |
| POST   | `/api/checkout`       | user | Creates an order: optional `{shipping: {name, address, city, state, pincode, phone}}` (validated, persisted on the order), optional `{address_id}` (one of your saved addresses — its snapshot becomes the shipping address; an explicit `shipping` object wins when both are sent; 403 for someone else's address, 404 if missing) and optional `{items: [{product_id, quantity}]}` — the storefront cart lives in localStorage, so the page sends its items explicitly; without `items` the server-side cart is used. Optional `{promo_code}` applies a percentage discount (400 when the code is unknown, expired, fully used, or the subtotal is below its minimum); the order stores `promo_code` + `discount_amount` and `summary` reports `subtotal` (before discount) and `discount_amount`. The server also charges the delivery fee — ₹99 when the subtotal is below ₹999, FREE at/above — stores it as `shipping_fee` on the order, and `summary` reports `shipping_fee` too. Optional `{delivery_notes}` (up to 500 characters) stores delivery instructions for the courier on the order. The server also sets `estimated_delivery` to the order date + 4 days (`YYYY-MM-DD`), shown on the order-success page and in My Orders. Prices are snapshotted from the DB, stock decremented, server cart cleared → order with `items`, `shipping` and `summary` |
| GET    | `/api/orders`         | user | Your orders, newest first — each with `shipping` and `summary` (`items_count`, `subtotal`, `shipping_fee`). Filter: `?status=placed\|shipped\|delivered\|cancelled` (400 otherwise). Pagination: `?page=&per_page=` (`per_page` capped at 50) → `{items, page, per_page, total, total_pages}`; a plain request still returns the plain order array |
| GET    | `/api/orders/:id`     | user | One order with items, `shipping`, `summary` (now including `shipping_fee`) and `delivery_notes` and `estimated_delivery` (404 if not yours) |
| POST   | `/api/orders/:id/cancel` | user | Cancel your own order while `placed`: restores stock, records a `cancelled` status event. 403 for others' orders, 404 missing, 409 if already shipped/delivered/cancelled |
| GET    | `/api/orders/:id/timeline` | user | Status timeline: `current_status`, `events` (oldest first) and `stages` (placed → shipped → delivered, or placed → cancelled) with reached flags + timestamps; my-orders.html renders it as a per-order stage timeline |
| PUT    | `/api/admin/orders/:id/status` | admin key (`?key=` or `X-Admin-Key`) | Move an order to its next status: `{status}` — allowed moves are placed → shipped → delivered and placed → cancelled (a cancel restores product stock, like a customer cancel). 400 unknown status, 404 missing order, 409 illegal transition; every move records a status-history event and stamps `updated_at` |
| GET    | `/api/admin/orders` | admin key (`?key=` or `X-Admin-Key`) | All orders, newest first — always `{items, page, per_page, total, total_pages}`. Filter: `?status=placed\|shipped\|delivered\|cancelled` (400 otherwise). Pagination: `?page=&per_page=` (`per_page` capped at 50). Each item has `user_email`, `items_count`, `total` and the `shipping` snapshot (plus `summary`) |
| POST   | `/api/admin/promo-codes` | admin key (`?key=` or `X-Admin-Key`) | Create a promo code: `{code}` (3–30 chars, letters/digits/hyphen/underscore, stored upper-case), `{discount_percent}` (1–90), `{min_order_amount?}` (₹ subtotal, default 0), `{expires_at?}` (`YYYY-MM-DD` = end of that day, or full ISO timestamp; null = never expires), `{max_uses?}` (null = unlimited). 400 bad fields, 409 when the code already exists |
| GET    | `/api/admin/promo-codes` | admin key (`?key=` or `X-Admin-Key`) | List all promo codes, newest first (each with `uses` so far) |
| DELETE | `/api/admin/promo-codes/:id` | admin key (`?key=` or `X-Admin-Key`) | Deactivate (delete) a promo code by id. 404 if missing; deleted codes can no longer be used at checkout |
| POST   | `/api/promo-codes/validate` | user | Check a promo code against a cart subtotal *without* using it up: `{code, subtotal}` → `{code, discount_percent, min_order_amount, subtotal, discount_amount}`. 400 when the code is unknown, expired, fully used, or the subtotal is below its minimum. Validating never increments `uses` — only a completed checkout does, so shoppers can check a code freely before ordering |
| GET    | `/api/admin/orders/:id` | admin key (`?key=` or `X-Admin-Key`) | One order in full: items (with product name/image), customer `{id, name, email}`, shipping snapshot, totals and status timeline. 404 if missing |
| GET    | `/api/admin/customers` | admin key (`?key=` or `X-Admin-Key`) | Every customer with `order_count`, `total_spent` (non-cancelled orders) and `last_order_at`, highest spend first. Filter: `?q=` (name/email). Pagination: `?page=&per_page=` (capped at 50) `?q=` matches literally (`%` and `_` match themselves, not as wildcards). |
| GET    | `/api/admin/revenue` | admin key (`?key=` or `X-Admin-Key`) | Revenue breakdown: `by_day` (each of the last N days, zero-filled), `by_category`, plus `today` and `week` totals. `?days=` (default 30, 1–90). Non-cancelled orders only |
| GET    | `/api/addresses`    | user | Your saved shipping addresses, default first then newest first |
| POST   | `/api/addresses`    | user | Save an address: `{label, full_name, address_line1, address_line2?, city, state, pincode, is_default?}` (pincode must be 6 digits). Setting `is_default` clears your other defaults; your first address becomes the default automatically |
| DELETE | `/api/addresses/:id` | user | Delete one of your addresses (403 for someone else's, 404 if missing). Deleting the default promotes your oldest remaining address to default |
| GET    | `/api/admin/stats`    | admin key (`?key=` or `X-Admin-Key`) | Store stats: `total_revenue` (non-cancelled orders), `orders_by_status`, `top_products` (top 10 by units sold + gross revenue), `user_count` |
| GET    | `/api/admin/low-stock` | admin key (`?key=` or `X-Admin-Key`) | Products with `stock <= threshold`, lowest stock first → `{threshold, count, items: [{id, name, price, category, stock, image_url}]}`. `?threshold=` (default 5, 1–100); 400 outside that range |
| POST   | `/api/newsletter/subscribe` | – | Newsletter signup: `{email}` (valid email, ≤254 chars, stored lower-case) → 201 `{subscribed, email}`; re-subscribing the same address is duplicate-safe and returns the same 201; 400 for a missing/invalid email |
| POST   | `/api/contact`        | –    | Contact form: `{name, email, subject, message}` (name 2–100 chars, valid email, subject 3–160, message 10–5000) → 201 `{submitted, id}`; 400 naming the first invalid field |
| GET    | `/api/errors`         | admin key (`?key=` or `X-Admin-Key`) | 20 most recent error-bot entries → `{errors}`; 403 without a valid admin key |

Any other `GET` path serves the frontend static files from the repo root.

`admin.html` is the full admin dashboard: enter the admin key (kept only for
the browser session, verified against `GET /api/admin/stats`), then use the
sidebar sections — Dashboard (revenue/orders/customers totals, today + this
week, low-stock alerts from `GET /api/admin/low-stock` with an adjustable
threshold, top sellers, recent orders), Products (search, category
and stock filters, pagination, add/edit/delete with brand, old price and badge),
Orders (status filter, pagination, full order detail with items/customer/address,
mark shipped/delivered or cancel), Customers (search, order counts, total spent),
Promotions (create/list/deactivate promo codes) and Revenue (by-day and
by-category bars for the last 7/30/90 days). Wrong or missing keys get a 403.

### Input validation

Write endpoints reject bad input with 400 before touching the database:
product names ≤200 chars, descriptions ≤10000, categories ≤60, image URLs
≤2000; register names ≤100 chars and passwords 6–128 chars; cart quantities
1–99; cart/wishlist `product_id` must be a positive integer; review ratings
1–5 with titles ≤120 and comments ≤2000 chars. Prices must be numbers ≥0 and
stock an integer ≥0. Checkout shipping: name ≤100 chars, address 5–500 chars,
city/state ≤60 chars, pincode exactly 6 digits, phone a valid 10-digit Indian
mobile (an optional `+91`/`91` prefix is accepted). Delivery is ₹99 when the subtotal is below ₹999 and FREE at/above — the server charges it, the client never sends it; an explicit checkout
`items` list needs a positive `product_id` and quantity 1–99 per line. Optional `delivery_notes` (delivery instructions) may be at most 500 characters.

### Example session (curl)

```bash
# health + products
curl http://localhost:8000/api/health
curl http://localhost:8000/api/products | head -c 300

# register & login
curl -X POST http://localhost:8000/api/register \
  -H 'Content-Type: application/json' \
  -d '{"name":"Test User","email":"test@example.com","password":"secret123"}'
# → {"ok":true,"data":{"user":{...},"token":"1:abc..."}}
TOKEN="<paste token>"

# cart → checkout → orders
curl -X POST http://localhost:8000/api/cart -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"product_id":1,"quantity":2}'
curl http://localhost:8000/api/cart -H "Authorization: Bearer $TOKEN"
curl -X POST http://localhost:8000/api/checkout -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"shipping":{"name":"Test User","address":"1-2-3 Main Road","city":"Warangal","state":"Telangana","pincode":"506002","phone":"9876543210"},"items":[{"product_id":1,"quantity":2}]}'
curl http://localhost:8000/api/orders -H "Authorization: Bearer $TOKEN"
```

---

## Database schema

Defined in `backend/schema.sql` (auto-applied on startup). SQLite file:
`backend/shopease.db` (git-ignored).

```
users(id, name, email UNIQUE, password_hash, created_at)
products(id, name, description, price, category, image_url, stock, created_at)
cart_items(id, user_id → users, product_id → products, quantity, UNIQUE(user_id, product_id))
orders(id, user_id → users, total, status, shipping_name, shipping_address, shipping_city, shipping_state, shipping_pincode, shipping_phone, shipping_fee, delivery_notes, estimated_delivery, created_at, updated_at)
order_items(id, order_id → orders, product_id → products, quantity, price)
order_status_history(id, order_id → orders, status, changed_at)
stock_alerts(id, product_id → products, email, created_at, UNIQUE(product_id, email))
```

- `password_hash` = `salt$sha256(salt + password)` (hashlib, per-user salt)
- `order_items.price` snapshots the unit price at checkout
- Foreign keys with `ON DELETE CASCADE`; indexes on products (category,
  price, stock), cart user, orders (user, created_at), order items, reviews,
  wishlist, promo codes and addresses — `schema.sql` is re-applied on every
  startup, so `CREATE INDEX IF NOT EXISTS` also upgrades existing databases

Seed data: `python3 backend/seed.py` upserts the 70-product catalog
(men, women, shoes, accessories, electronics, appliances, home, beauty,
fitness — INR prices, real local photos). Safe to re-run: products are
matched by id and updated in place. It also seeds three promo codes
(`WELCOME10` 10% off any order, `FESTIVE15` 15% off orders ₹999+,
`MEGA20` 20% off orders ₹1,999+); re-seeding refreshes the offer but
never resets a code's `uses` count.

---

## Project layout

```
ShopEase-ECommerce/
├── index.html, shop.html, cart.html, checkout.html, ...   # storefront (existing)
├── css/  js/  assets/                                     # frontend (existing)
├── js/api.js               # NEW: API client + offline localStorage fallback + auth UI helpers
├── backend/
│   ├── app.py              # NEW: REST API + static server (stdlib only)
│   ├── schema.sql          # NEW: SQLite schema
│   ├── seed.py             # NEW: 70-product catalog seed (idempotent upsert)
│   ├── requirements.txt    # empty - stdlib only
│   ├── .env.example        # config template
│   └── shopease.db         # created at runtime (git-ignored)
├── run.sh / run.bat        # NEW: one-command launchers
├── INTEGRATION.md          # NEW: how to wire js/api.js into the HTML pages
├── TEST_RESULTS.md         # NEW: backend test log
└── .gitignore              # NEW
```

## Frontend integration

No HTML file was modified in this upgrade. To connect the pages to the
backend, add one script tag per page as described in **[INTEGRATION.md](INTEGRATION.md)**:

```html
<script src="js/api.js"></script>
```

- `profile.html` loads `js/api.js`: name + email come from `GET /api/me`
  (server wins), saving writes `PUT /api/me`, and the Change Password card
  calls `POST /api/me/change-password`. Phone/address stay local-only — the
  API stores name/email only. Offline, the page falls back to localStorage.
- `checkout.html` + `js/checkout.js`: the coupon box sends the code as
  `promo_code` to `POST /api/checkout` (no hardcoded demo codes — the server
  validates it and the order stores the server-confirmed discount); a
  rejected code stops the order instead of saving it locally. A
  delivery-instructions box (optional, 500 chars) is sent as
  `delivery_notes` and the server-set `estimated_delivery` (order date + 4 days) are shown on the order-success page and in My Orders.
  The checkout summary also shows the estimated delivery date (today + 4 days) before the order is placed, matching the server rule.
  Signed-in
  shoppers can pick a saved address (`GET /api/addresses`) to fill the form.

- `my-orders.html` loads `js/api.js` and reads `GET /api/orders` first
  (with the persisted shipping snapshot, promo code, discount and the
  server-charged delivery fee per order)
  — device-only localStorage orders are the offline fallback. Placed orders
  get a Cancel button (`POST /api/orders/:id/cancel`, stock restored).
  Every order card also has a Buy Again button: it re-adds the
  order's still-buyable items to the cart (skips missing / out-of-stock
  items, clamps quantities to stock on hand, merges with the existing
  cart), toasts what was added or skipped, then opens `cart.html`.
  A Status filter (All / Placed / Shipped / Delivered / Cancelled) filters signed-in orders server-side via `GET /api/orders?status=` and device-only orders client-side the same way.
- Product cards carry a Compare button (`js/products.js` →
  `CompareTool.toggle`, `js/compare.js`): every page that loads
  `products.js` also loads `compare.js`, so the button works on
  shop, categories, home, product details, checkout, profile and
  my-orders — not just product details.
- Price-range filter that works: the shop page's maximum-price slider was unwired (`filters.js` looked for an id `maxPrice` that never existed), so every shop view silently capped at ₹5000 and hid the 4 products above that price. The slider is now wired with its top end set from the catalog, a minimum-price input was added, and `GET /api/products` accepts `?min_price=` / `?max_price=`.
- Low-stock badges: product cards (shop grid via `createProductCard`, plus the `filters.js` fallback card) and the product-details page show "Only N left" when 0 < stock ≤ 5 and "Out of stock" at 0; nothing is shown when stock is unknown (offline fallback data carries no stock). Seed data now has four genuinely low-stock products so the badge is visible on a fresh database (cargo pants 3, running shoes 2, noise buds 4, yoga mat 0).
- Notify me when back in stock: on `product-details.html`, an out-of-stock product (stock 0) hides the Add to Cart / Buy Now buttons and shows a "Notify me" email form instead (`POST /api/products/:id/notify-me`, no login needed). After subscribing — or if this browser already subscribed — the page shows "You're on the list — we'll email you as soon as it's back in stock." Alerts live in the `stock_alerts` table (one row per product+email, `UNIQUE (product_id, email)`), and the list is never exposed by any endpoint.
- Recently viewed products (`js/recently-viewed.js`): every
  product-details visit is recorded in localStorage (max 8, deduped,
  most recent first) and a "Recently viewed" strip renders from that
  list on shop.html, product-details.html and index.html (the product
  being viewed is excluded; the section hides itself when the list is
  empty). The strip's `.related-products` styles live in
  `css/style.css`, so it is styled on every page that renders it. No
  API calls — it works fully offline.
- Customer reviews on the product page (`product-details.html` +
  `js/main.js`): the page now renders the review list from
  `GET /api/products/:id/reviews` (stars, title, comment, reviewer, date)
  with the live average, and signed-in shoppers can write a review
  (rating 1–5, title, comment). Posting a second review updates the
  existing one instead of failing (the API returns 409 for a duplicate,
  the form retries with PUT), and the shopper’s own review is prefilled
  in the form. Guests see a log-in prompt instead of the form.

## Deployment notes

- **Local / VPS:** `python3 backend/app.py` (set `SHOPEASE_ADMIN_KEY` in the
  environment; use a process manager for production).
- **GitHub Pages / static hosts:** the site works offline via the
  `localStorage` fallback in `js/api.js` — no backend needed.
- **Same-origin API:** `js/api.js` uses relative URLs when not on localhost,
  so a reverse proxy serving the API at `/api/` on the same domain works
  with zero frontend changes.
- Sessions are in-memory (a server restart logs users out); the SQLite file
  persists users, products, carts and orders.

## Security notes

- Passwords are salted + SHA-256 hashed; plaintext passwords are never stored.
- Login is brute-force protected: 5 failed attempts within 15 minutes lock
  the email for 15 minutes (HTTP 429); a successful login resets the
  counter. The tracker is in-memory, so a server restart clears it.
- Product creation requires the `X-Admin-Key` header — change the default key
  before any public deployment (`SHOPEASE_ADMIN_KEY`).
- Admin-key checks are timing-safe (`secrets.compare_digest` via `_admin_key_ok`)
  on every admin endpoint — a wrong key takes the same time whatever its prefix.
- Keep `backend/.env` out of git (see `.gitignore`).

## Daily upgrade — 2026-12-01 (IST): out-of-stock products cannot be added to the cart (SE4)

Product cards already showed an "Out of stock" badge, but the Add to
Cart button stayed live — clicking it put an out-of-stock item into the
cart and it only failed later at checkout. The grid now renders the
button `disabled` with the label "Out of Stock" (`isOutOfStock()` in
`js/products.js`, the same known-stock rule as the badge; unknown stock
never counts as out), the click handler guards the same check, and
`css/components.css` styles the disabled button grey and flat. The
product-details page already hid its buttons when out of stock.
## Daily upgrade — 2026-12-04 (IST): security headers on every response (SE1)

Every response the backend sends — JSON API, OPTIONS preflight, static
files, and the branded 404 page — now carries `X-Content-Type-Options:
nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy:
strict-origin-when-cross-origin`, and a `Permissions-Policy` that
switches off camera/microphone/geolocation. One `_security_headers()`
helper sits next to `_cors_headers()` and is called at the same five
response sites, so no path can forget it. No Content-Security-Policy
yet: the pages rely on inline scripts and styles, and a strict policy
would break them.
## Daily upgrade — 2026-12-04 (IST): keyboard navigation + ARIA for search suggestions (SE2)

The search-suggestion dropdown was mouse-only: Enter always ran a
plain search and there was no way to pick a suggestion from the
keyboard. `js/search.js` now supports ArrowDown/ArrowUp to move a
highlight through the suggestions (wrapping at both ends), Enter
opens the highlighted product (plain search when nothing is
highlighted), and Escape still closes the list. The input carries
combobox semantics (`role="combobox"`, `aria-expanded`,
`aria-controls`, `aria-activedescendant`) and the dropdown is a
`listbox` of `option`s with `aria-selected`, so screen readers follow
the same highlight sighted keyboard users see.
## Daily upgrade — 2026-12-04 (IST): dynamic sitemap.xml + robots.txt (SE3)

ShopEase had neither a sitemap nor a robots file, so search engines
had to discover product pages by crawling links. `GET /sitemap.xml`
now generates the sitemap from the database on every request: the
static pages, one `shop.html?category=...` URL per distinct product
category, and one `product-details.html?id=...` URL per product with
its creation date as `lastmod`. Absolute URLs are built from the
request Host (and `X-Forwarded-Proto` behind a proxy), so the output
is correct on localhost and on the live domain alike, and new
products appear in the sitemap the moment they are added. A
`robots.txt` at the repo root allows the public storefront, keeps
crawlers out of the admin page, the API, and account/checkout pages,
and points at the sitemap.

## Daily upgrade — 2026-12-05 (IST): cache headers + ETag conditional GET (SE1)

The backend sent no cache headers at all, so browsers re-downloaded
every page, stylesheet and product photo on every visit. Static files
now carry an `ETag` (mtime + size) and `Last-Modified`: HTML gets
`Cache-Control: no-cache` (always revalidate, so deploys show at
once), CSS/JS/images/fonts get `public, max-age=3600`, and a repeat
request whose `If-None-Match` (exact, weak, or `*`) or
`If-Modified-Since` still matches gets a bodyless `304 Not Modified`
instead of the whole file. API JSON is `no-store` (per-user/live
data), the sitemap is `no-cache`, and the 404 page is `no-store`.

## Daily upgrade — 2026-12-05 (IST): JSON request-body hardening (SE2)

`_read_json()` trusted the client completely: it buffered whatever
`Content-Length` claimed (unbounded), crashed into a 500 on a garbled
length, and handed non-object JSON (a list, a string) to callers that
do `body.get(...)`, which also 500'd. It now caps bodies at 64 KiB
(`MAX_JSON_BODY_BYTES`, `413` over the cap — the biggest legitimate
payload, an admin product write, is far smaller), rejects garbled or
negative lengths and non-object JSON with a clean `400`, and still
treats an empty body as `{}`.

## Daily upgrade — 2026-12-05 (IST): reduced-motion support + accessible toast (SE3)

The storefront animates everywhere (38 animation/transition rules,
smooth scrolling) but ignored `prefers-reduced-motion`, and the toast
was a plain div on most pages, so screen readers never announced
"Added to cart". `css/style.css` (loaded on all 20 pages) now ends
with a reduced-motion block: no smooth scrolling, and
animations/transitions collapse to instant for shoppers who ask their
OS for less motion. `showToast()` in `js/main.js` marks the toast
`role="status"` / `aria-live="polite"` when the page markup lacks it
(cart.html already has it), and a second toast now restarts the
2.5-second hide timer instead of being cut short by the first one's.
