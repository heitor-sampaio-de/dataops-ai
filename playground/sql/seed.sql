CREATE SCHEMA IF NOT EXISTS source;
CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS analytics;
CREATE SCHEMA IF NOT EXISTS control;

CREATE TABLE IF NOT EXISTS control.failures (dag_id text PRIMARY KEY, failure_type text NOT NULL);
CREATE TABLE IF NOT EXISTS control.incident_evidence (
    dag_id text NOT NULL, run_id text NOT NULL, failure_type text NOT NULL,
    detected_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (dag_id, run_id)
);
CREATE TABLE IF NOT EXISTS source.customers (
    customer_id integer PRIMARY KEY, name text NOT NULL, email text NOT NULL,
    country text NOT NULL, created_at date NOT NULL
);
CREATE TABLE IF NOT EXISTS source.products (
    product_id integer PRIMARY KEY, name text NOT NULL, sku text NOT NULL, unit_price numeric(12,2)
);
CREATE TABLE IF NOT EXISTS source.orders (
    order_id integer PRIMARY KEY, customer_id integer NOT NULL, status text NOT NULL,
    order_date date NOT NULL, total_amount numeric(12,2) NOT NULL, currency text NOT NULL
);
CREATE TABLE IF NOT EXISTS source.order_items (
    order_id integer NOT NULL, product_id integer NOT NULL, quantity integer NOT NULL,
    unit_price numeric(12,2) NOT NULL, PRIMARY KEY (order_id, product_id)
);
CREATE TABLE IF NOT EXISTS source.payments (
    payment_id integer PRIMARY KEY, order_id integer NOT NULL, status text NOT NULL,
    payment_method text NOT NULL, amount numeric(12,2) NOT NULL, created_at date NOT NULL
);
CREATE TABLE IF NOT EXISTS source.inventory (
    product_id integer PRIMARY KEY, on_hand integer NOT NULL, warehouse text NOT NULL
);
CREATE TABLE IF NOT EXISTS raw.customers (LIKE source.customers);
CREATE TABLE IF NOT EXISTS raw.orders (
    order_id integer, customer_id integer, status text, order_date date,
    total_amount numeric(12,2), currency text
);
CREATE TABLE IF NOT EXISTS raw.inventory (LIKE source.inventory);
CREATE TABLE IF NOT EXISTS staging.customers_clean (LIKE source.customers INCLUDING ALL);
CREATE TABLE IF NOT EXISTS staging.orders_clean (LIKE source.orders INCLUDING ALL);
CREATE TABLE IF NOT EXISTS analytics.daily_sales (
    order_date date PRIMARY KEY, order_count bigint NOT NULL, gross_sales numeric(16,2) NOT NULL
);
CREATE TABLE IF NOT EXISTS analytics.inventory_snapshot (
    product_id integer PRIMARY KEY, on_hand integer NOT NULL, warehouse text NOT NULL
);
CREATE TABLE IF NOT EXISTS staging.daily_sales (LIKE analytics.daily_sales INCLUDING ALL);
ALTER TABLE source.orders DROP COLUMN IF EXISTS payment_method;
ALTER TABLE raw.orders DROP COLUMN IF EXISTS payment_method;
TRUNCATE control.failures, control.incident_evidence, source.customers, source.products,
    source.orders, source.order_items, source.payments, source.inventory, raw.customers,
    raw.orders, raw.inventory, staging.customers_clean, staging.orders_clean,
    analytics.daily_sales, analytics.inventory_snapshot, staging.daily_sales;
INSERT INTO source.customers
SELECT n, 'Customer ' || n, 'customer' || n || '@example.invalid',
       (ARRAY['BR','US','PT','GB','CA'])[1+n%5], DATE '2024-01-01' + n%365
FROM generate_series(1,10000) n;
INSERT INTO source.products
SELECT n, 'Product ' || n, 'SKU-' || lpad(n::text, 5, '0'), (199 + n%150 * 37) / 100.0
FROM generate_series(1,1000) n;
INSERT INTO source.order_items
SELECT n, 1+(n+line*137)%1000, 1+(n+line)%4, p.unit_price
FROM generate_series(1,50000) n CROSS JOIN generate_series(1,2) line
JOIN source.products p ON p.product_id=1+(n+line*137)%1000;
INSERT INTO source.orders
SELECT order_id, 1+order_id%10000, (ARRAY['paid','shipped','delivered'])[1+order_id%3],
       DATE '2025-01-01'+order_id%30, sum(quantity*unit_price), 'USD'
FROM source.order_items GROUP BY order_id;
INSERT INTO source.payments
SELECT order_id, order_id, 'captured', (ARRAY['card','pix','transfer'])[1+order_id%3],
       total_amount, order_date FROM source.orders;
INSERT INTO source.inventory
SELECT product_id, product_id%250, (ARRAY['GRU','LIS','EWR'])[1+product_id%3]
FROM source.products;
