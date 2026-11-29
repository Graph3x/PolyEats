CREATE TABLE orders (
  order_id      TEXT PRIMARY KEY,
  account_id    TEXT NOT NULL,
  restaurant_id TEXT NOT NULL,
  amount        BIGINT NOT NULL CHECK (amount >= 0),
  status        TEXT NOT NULL CHECK (status IN (
                  'PENDING_PAYMENT', 'AWAITING_RESTAURANT', 'IN_PROGRESS',
                  'PICKED_UP', 'DELIVERED', 'REFUNDING', 'CANCELLED')),
  ready         BOOLEAN NOT NULL DEFAULT FALSE,
  courier_id    TEXT
);
