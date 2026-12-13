CREATE TABLE assignments (
  order_id   TEXT PRIMARY KEY,
  courier_id TEXT NOT NULL,
  closed_at  TIMESTAMPTZ
);

CREATE UNIQUE INDEX assignments_open_courier ON assignments (courier_id) WHERE closed_at IS NULL;
