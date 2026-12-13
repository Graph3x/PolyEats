package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
)

// The no-op DO UPDATE makes RETURNING yield the stored courier when a redelivery hits the conflict.
const assignSQL = `INSERT INTO assignments (order_id, courier_id) VALUES ($1, $2)
ON CONFLICT (order_id) DO UPDATE SET courier_id = assignments.courier_id
RETURNING courier_id`

const closeSQL = `UPDATE assignments SET closed_at = now() WHERE order_id = $1 AND closed_at IS NULL`

type finishedEvent struct {
	OrderID string `json:"order_id"`
}

type acceptedEvent struct {
	OrderID   string `json:"order_id"`
	AccountID string `json:"account_id"`
}

type assignedEvent struct {
	OrderID   string `json:"order_id"`
	CourierID string `json:"courier_id"`
}

func assigner(db *sql.DB, b *broker, deps dependencies) handler {
	return func(ctx context.Context, body []byte) error {
		var accepted acceptedEvent
		if err := json.Unmarshal(body, &accepted); err != nil || accepted.OrderID == "" || accepted.AccountID == "" {
			return fmt.Errorf("%w: malformed body", errDropped)
		}

		// Until courier-availability exists, the customer delivers their own order, so the workload's one account can play the courier.
		assigned := assignedEvent{OrderID: accepted.OrderID}
		err := db.QueryRowContext(ctx, assignSQL, accepted.OrderID, accepted.AccountID).Scan(&assigned.CourierID)
		if err != nil {
			return err
		}
		payload, err := json.Marshal(assigned)
		if err != nil {
			return err
		}
		return b.publish(ctx, assignedKey, payload)
	}
}

func closer(db *sql.DB) handler {
	return func(ctx context.Context, body []byte) error {
		var finished finishedEvent
		if err := json.Unmarshal(body, &finished); err != nil || finished.OrderID == "" {
			return fmt.Errorf("%w: malformed body", errDropped)
		}
		_, err := db.ExecContext(ctx, closeSQL, finished.OrderID)
		return err
	}
}
