CREATE TABLE charges (
  order_id  TEXT PRIMARY KEY,
  charge_id TEXT NOT NULL,
  amount    BIGINT NOT NULL CHECK (amount > 0),
  status    TEXT NOT NULL CHECK (status IN ('authorized', 'declined', 'refunded'))
);
