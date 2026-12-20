CREATE TABLE orders (
  order_id      TEXT PRIMARY KEY,
  restaurant_id TEXT NOT NULL,
  ready         BOOLEAN NOT NULL DEFAULT FALSE,
  assigned      BOOLEAN NOT NULL DEFAULT FALSE
);
