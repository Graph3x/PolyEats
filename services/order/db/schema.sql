CREATE TABLE orders (
  order_id      TEXT PRIMARY KEY,
  account_id    TEXT NOT NULL,
  restaurant_id TEXT NOT NULL,
  total         BIGINT NOT NULL CHECK (total >= 0),
  saga_started  BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE UNIQUE INDEX orders_unstarted ON orders (account_id, restaurant_id) WHERE NOT saga_started;

CREATE TABLE order_lines (
  order_id   TEXT NOT NULL REFERENCES orders (order_id) ON DELETE CASCADE,
  item_id    TEXT NOT NULL,
  name       TEXT NOT NULL,
  unit_price BIGINT NOT NULL,
  quantity   INTEGER NOT NULL CHECK (quantity > 0),
  line_total BIGINT NOT NULL,
  PRIMARY KEY (order_id, item_id)
);
