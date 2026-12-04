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

type acceptedEvent struct {
	OrderID      string `json:"order_id"`
	RestaurantID string `json:"restaurant_id"`
}

type assignedEvent struct {
	OrderID   string `json:"order_id"`
	CourierID string `json:"courier_id"`
}

func assigner(db *sql.DB, b *broker) handler {
	return func(ctx context.Context, body []byte) error {
		var accepted acceptedEvent
		if err := json.Unmarshal(body, &accepted); err != nil || accepted.OrderID == "" || accepted.RestaurantID == "" {
			return fmt.Errorf("%w: malformed body", errDropped)
		}

		// Until courier-availability exists, every restaurant delivers its own orders.
		assigned := assignedEvent{OrderID: accepted.OrderID}
		err := db.QueryRowContext(ctx, assignSQL, accepted.OrderID, accepted.RestaurantID).Scan(&assigned.CourierID)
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
