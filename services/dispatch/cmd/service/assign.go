package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"time"

	availabilitypb "dispatch/courier-availability/proto"
	routingpb "dispatch/routing/proto"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

const (
	assignedSQL = `SELECT courier_id FROM assignments WHERE order_id = $1`
	busySQL     = `SELECT courier_id FROM assignments WHERE courier_id = ANY($1) AND closed_at IS NULL`
	assignSQL   = `INSERT INTO assignments (order_id, courier_id) VALUES ($1, $2)`
	closeSQL    = `UPDATE assignments SET closed_at = now() WHERE order_id = $1 AND closed_at IS NULL`

	callTimeout = 5 * time.Second
)

var errNoCourier = errors.New("no courier available")

type acceptedEvent struct {
	OrderID      string `json:"order_id"`
	RestaurantID string `json:"restaurant_id"`
}

type assignedEvent struct {
	OrderID   string `json:"order_id"`
	CourierID string `json:"courier_id"`
}

type finishedEvent struct {
	OrderID string `json:"order_id"`
}

func assigner(db *sql.DB, b *broker, deps dependencies) handler {
	return func(ctx context.Context, body []byte) error {
		var accepted acceptedEvent
		if err := json.Unmarshal(body, &accepted); err != nil || accepted.OrderID == "" || accepted.RestaurantID == "" {
			return fmt.Errorf("%w: malformed body", errDropped)
		}

		// A redelivery after a failed publish republishes the stored courier instead of assigning again.
		assigned := assignedEvent{OrderID: accepted.OrderID}
		err := db.QueryRowContext(ctx, assignedSQL, accepted.OrderID).Scan(&assigned.CourierID)
		if errors.Is(err, sql.ErrNoRows) {
			assigned.CourierID, err = pick(ctx, db, deps, accepted.RestaurantID)
			if err == nil {
				_, err = db.ExecContext(ctx, assignSQL, accepted.OrderID, assigned.CourierID)
			}
		}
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

func pick(ctx context.Context, db *sql.DB, deps dependencies, restaurantID string) (string, error) {
	ctx, cancel := context.WithTimeout(ctx, callTimeout)
	defer cancel()

	available, err := deps.availability.Available(ctx, &availabilitypb.AvailableRequest{RestaurantId: restaurantID})
	if status.Code(err) == codes.NotFound {
		return "", fmt.Errorf("%w: restaurant has no address", errDropped)
	}
	if err != nil {
		return "", err
	}
	busy, err := busyCouriers(ctx, db, available.GetCouriers())
	if err != nil {
		return "", err
	}

	restaurant := &routingpb.Location{Kind: &routingpb.Location_Owner{Owner: &routingpb.Owner{Type: "restaurant", Id: restaurantID}}}
	best, bestDuration := "", math.Inf(1)
	for _, courier := range available.GetCouriers() {
		if busy[courier.GetCourierId()] {
			continue
		}
		position := &routingpb.Coordinates{Lat: courier.GetPosition().GetLat(), Lon: courier.GetPosition().GetLon()}
		route, err := deps.routing.Route(ctx, &routingpb.RouteRequest{
			Origin:      &routingpb.Location{Kind: &routingpb.Location_Coordinates{Coordinates: position}},
			Destination: restaurant,
		})
		if err != nil {
			return "", err
		}
		if route.GetDurationS() < bestDuration {
			best, bestDuration = courier.GetCourierId(), route.GetDurationS()
		}
	}
	if best == "" {
		return "", errNoCourier
	}
	return best, nil
}

func busyCouriers(ctx context.Context, db *sql.DB, couriers []*availabilitypb.AvailableCourier) (map[string]bool, error) {
	busy := map[string]bool{}
	if len(couriers) == 0 {
		return busy, nil
	}
	ids := make([]string, len(couriers))
	for i, courier := range couriers {
		ids[i] = courier.GetCourierId()
	}
	rows, err := db.QueryContext(ctx, busySQL, ids)
	if err != nil {
		return nil, err
	}
	defer func() { _ = rows.Close() }()
	for rows.Next() {
		var id string
		if err := rows.Scan(&id); err != nil {
			return nil, err
		}
		busy[id] = true
	}
	return busy, rows.Err()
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
