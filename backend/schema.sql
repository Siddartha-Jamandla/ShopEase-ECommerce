-- ============================================================
-- ShopEase E-Commerce - SQLite Database Schema
-- ============================================================
-- Tables: users, products, cart_items, orders, order_items, reviews, wishlist,
--         order_status_history
-- Run with: sqlite3 shopease.db < schema.sql
-- (backend/app.py applies this automatically on startup)
-- ============================================================

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL,
    email         TEXT    NOT NULL UNIQUE,
    password_hash TEXT    NOT NULL,          -- format: salt$sha256_hex
    created_at    TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS products (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,
    description TEXT    NOT NULL DEFAULT '',
    price       REAL    NOT NULL CHECK (price >= 0),   -- INR
    category    TEXT    NOT NULL DEFAULT 'general',
    image_url   TEXT    NOT NULL DEFAULT '',
    stock       INTEGER NOT NULL DEFAULT 0 CHECK (stock >= 0),
    brand       TEXT    NOT NULL DEFAULT '',
    old_price   REAL,                                  -- original price (for discounts)
    rating      REAL    NOT NULL DEFAULT 0,            -- average star rating 0-5
    reviews_count INTEGER NOT NULL DEFAULT 0,
    badge       TEXT    NOT NULL DEFAULT '',          -- e.g. "Best Seller", "Hot"
    created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS cart_items (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    quantity   INTEGER NOT NULL DEFAULT 1 CHECK (quantity > 0),
    UNIQUE (user_id, product_id)
);

CREATE TABLE IF NOT EXISTS orders (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    total      REAL    NOT NULL CHECK (total >= 0),    -- INR, price snapshot total
    status     TEXT    NOT NULL DEFAULT 'placed',      -- placed | shipped | delivered | cancelled
    shipping_name    TEXT NOT NULL DEFAULT '',         -- delivery name (checkout)
    shipping_address TEXT NOT NULL DEFAULT '',         -- street address
    shipping_city    TEXT NOT NULL DEFAULT '',
    shipping_state   TEXT NOT NULL DEFAULT '',
    shipping_pincode TEXT NOT NULL DEFAULT '',         -- 6-digit Indian PIN
    shipping_phone   TEXT NOT NULL DEFAULT '',         -- 10-digit Indian mobile
    promo_code       TEXT NOT NULL DEFAULT '',         -- applied promo code ('' = none)
    discount_amount  REAL    NOT NULL DEFAULT 0,      -- INR saved via the promo code
    shipping_fee     REAL    NOT NULL DEFAULT 0,      -- INR delivery fee charged at checkout (0 = free shipping)
    delivery_notes   TEXT    NOT NULL DEFAULT '',     -- optional courier instructions from checkout
    estimated_delivery TEXT    NOT NULL DEFAULT '',     -- expected delivery date (YYYY-MM-DD, order date + 4 days)
    created_at TEXT    NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS order_items (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id   INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity   INTEGER NOT NULL CHECK (quantity > 0),
    price      REAL    NOT NULL CHECK (price >= 0)     -- unit price snapshot at checkout (INR)
);

-- Helpful indexes
CREATE INDEX IF NOT EXISTS idx_products_category ON products(category);
CREATE INDEX IF NOT EXISTS idx_products_price ON products(price);
CREATE INDEX IF NOT EXISTS idx_products_stock ON products(stock);
CREATE INDEX IF NOT EXISTS idx_cart_user ON cart_items(user_id);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id);
CREATE INDEX IF NOT EXISTS idx_orders_created_at ON orders(created_at);
CREATE INDEX IF NOT EXISTS idx_order_items_order ON order_items(order_id);

-- Order status history: one row per status transition (placed → shipped →
-- delivered, or placed → cancelled). Written by checkout / cancellation;
-- backfilled for pre-existing orders on startup (see app.py).
CREATE TABLE IF NOT EXISTS order_status_history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id   INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    status     TEXT    NOT NULL,                       -- placed | shipped | delivered | cancelled
    changed_at TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_status_history_order ON order_status_history(order_id);

-- Product reviews: one review per user per product, rating 1-5.
CREATE TABLE IF NOT EXISTS reviews (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    rating     INTEGER NOT NULL CHECK (rating >= 1 AND rating <= 5),
    title      TEXT    NOT NULL DEFAULT '',
    comment    TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE (user_id, product_id)
);

CREATE INDEX IF NOT EXISTS idx_reviews_product ON reviews(product_id);
CREATE INDEX IF NOT EXISTS idx_reviews_user ON reviews(user_id);

-- Wishlist: one row per user per product (idempotent add).
CREATE TABLE IF NOT EXISTS wishlist (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    created_at TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE (user_id, product_id)
);

CREATE INDEX IF NOT EXISTS idx_wishlist_user ON wishlist(user_id);

-- Promo codes: percentage discounts applied at checkout.
-- code is stored upper-case and unique; expires_at is an ISO timestamp
-- (or NULL = never expires); max_uses NULL = unlimited.
CREATE TABLE IF NOT EXISTS promo_codes (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    code             TEXT    NOT NULL UNIQUE,          -- e.g. "WELCOME10"
    discount_percent REAL    NOT NULL CHECK (discount_percent >= 1 AND discount_percent <= 90),
    min_order_amount REAL    NOT NULL DEFAULT 0 CHECK (min_order_amount >= 0),  -- INR subtotal
    expires_at       TEXT,                             -- ISO timestamp, NULL = never expires
    max_uses         INTEGER CHECK (max_uses IS NULL OR max_uses >= 1),
    uses             INTEGER NOT NULL DEFAULT 0 CHECK (uses >= 0),
    created_at       TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_promo_codes_code ON promo_codes(code);

-- Saved shipping addresses: one user can keep several; at most one is
-- the default (is_default = 1). Checkout can take an address_id and
-- snapshots the address onto the order.
CREATE TABLE IF NOT EXISTS addresses (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    label         TEXT    NOT NULL,                   -- e.g. "Home", "Office"
    full_name     TEXT    NOT NULL,                   -- delivery name
    address_line1 TEXT    NOT NULL,                   -- street address
    address_line2 TEXT,                               -- optional (flat, landmark)
    city          TEXT    NOT NULL,
    state         TEXT    NOT NULL,
    pincode       TEXT    NOT NULL,                   -- 6-digit Indian PIN
    is_default    INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_addresses_user ON addresses(user_id);

-- Marketing subscriptions are intentionally minimal: the storefront only
-- collects a verified-looking email address and never exposes this list.
CREATE TABLE IF NOT EXISTS newsletter_subscribers (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    email      TEXT    NOT NULL UNIQUE,
    created_at TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_newsletter_email ON newsletter_subscribers(email);

-- Customer support requests submitted from contact.html.  Keeping these in
-- the store database makes the public form useful even without a third-party
-- email provider; staff can retrieve them directly from SQLite or a future
-- admin inbox.
CREATE TABLE IF NOT EXISTS contact_messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL,
    email      TEXT    NOT NULL,
    subject    TEXT    NOT NULL,
    message    TEXT    NOT NULL,
    status     TEXT    NOT NULL DEFAULT 'new',
    created_at TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_contact_messages_status ON contact_messages(status, created_at DESC);

-- Back-in-stock alerts: a shopper leaves an email for an out-of-stock
-- product and is notified when it is restocked. One row per
-- (product, email) — re-registering the same pair is a no-op (the API
-- uses INSERT OR IGNORE and reports already_registered). The list is
-- never exposed by any public endpoint; staff read it from SQLite or a
-- future admin view.
CREATE TABLE IF NOT EXISTS stock_alerts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    email      TEXT    NOT NULL,
    created_at TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE (product_id, email)
);

CREATE INDEX IF NOT EXISTS idx_stock_alerts_product ON stock_alerts(product_id);
CREATE INDEX IF NOT EXISTS idx_stock_alerts_email ON stock_alerts(email);

