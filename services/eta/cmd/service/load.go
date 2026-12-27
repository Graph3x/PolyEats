package main

import (
	"context"
	"encoding/json"
	"errors"
	"log"
	"net/http"
	"sync"
	"sync/atomic"
	"time"

	amqp "github.com/rabbitmq/amqp091-go"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/trace"
)

const (
	eventsExchange = "events"
	loadKey        = "capacity.restaurant_load"
	reconnectDelay = 2 * time.Second

	durable    = true
	autoDelete = true
	internal   = true
	exclusive  = true
	noWait     = true
	noLocal    = true
	autoAck    = true
)

type loadEvent struct {
	RestaurantID string `json:"restaurant_id"`
	ActiveOrders int    `json:"active_orders"`
}

type headerCarrier amqp.Table

func (c headerCarrier) Get(key string) string {
	value, _ := c[key].(string)
	return value
}

func (c headerCarrier) Set(key, value string) {
	c[key] = value
}

func (c headerCarrier) Keys() []string {
	keys := make([]string, 0, len(c))
	for key := range c {
		keys = append(keys, key)
	}
	return keys
}

type loadTracker struct {
	url    string
	conn   atomic.Pointer[amqp.Connection]
	tracer trace.Tracer

	mu     sync.RWMutex
	active map[string]int
}

func newLoadTracker(url string) (*loadTracker, error) {
	t := &loadTracker{url: url, tracer: otel.Tracer("eta"), active: map[string]int{}}
	closed, err := t.connect()
	if err != nil {
		return nil, err
	}
	go t.supervise(closed)
	return t, nil
}

func (t *loadTracker) connect() (chan *amqp.Error, error) {
	conn, err := amqp.Dial(t.url)
	if err != nil {
		return nil, err
	}
	closed := conn.NotifyClose(make(chan *amqp.Error, 1))
	if err := t.consume(conn); err != nil {
		_ = conn.Close()
		return nil, err
	}
	t.conn.Store(conn)
	return closed, nil
}

// A graceful close sends no error, so only a lost connection is redialled.
func (t *loadTracker) supervise(closed chan *amqp.Error) {
	for lost := range closed {
		log.Printf("broker connection lost: %v", lost)
		for {
			time.Sleep(reconnectDelay)
			next, err := t.connect()
			if err == nil {
				go t.supervise(next)
				return
			}
			log.Printf("broker reconnect: %v", err)
		}
	}
}

func (t *loadTracker) consume(conn *amqp.Connection) error {
	channel, err := conn.Channel()
	if err != nil {
		return err
	}
	if err = channel.ExchangeDeclare(eventsExchange, amqp.ExchangeTopic, durable, !autoDelete, !internal, !noWait, nil); err != nil {
		return err
	}
	queue, err := channel.QueueDeclare("", !durable, !autoDelete, exclusive, !noWait, nil)
	if err != nil {
		return err
	}
	if err = channel.QueueBind(queue.Name, loadKey, eventsExchange, !noWait, nil); err != nil {
		return err
	}
	deliveries, err := channel.Consume(queue.Name, "", autoAck, exclusive, !noLocal, !noWait, nil)
	if err != nil {
		return err
	}
	go func() {
		for delivery := range deliveries {
			t.deliver(delivery)
		}
	}()
	return nil
}

func (t *loadTracker) deliver(delivery amqp.Delivery) {
	ctx := otel.GetTextMapPropagator().Extract(context.Background(), headerCarrier(delivery.Headers))
	_, span := t.tracer.Start(ctx, "eta process",
		trace.WithSpanKind(trace.SpanKindConsumer),
		trace.WithAttributes(
			attribute.String("messaging.system", "rabbitmq"),
			attribute.String("messaging.destination.name", delivery.Exchange),
			attribute.String("messaging.rabbitmq.destination.routing_key", delivery.RoutingKey),
			attribute.String("messaging.operation", "process"),
			attribute.Int("messaging.message.body.size", len(delivery.Body)),
		))
	defer span.End()

	var load loadEvent
	err := json.Unmarshal(delivery.Body, &load)
	if err == nil && load.RestaurantID == "" {
		err = errors.New("missing restaurant_id")
	}
	if err != nil {
		log.Printf("dropped %s: %v", delivery.RoutingKey, err)
		span.RecordError(err)
		span.SetStatus(codes.Error, err.Error())
		return
	}

	t.mu.Lock()
	defer t.mu.Unlock()
	t.active[load.RestaurantID] = load.ActiveOrders
}

func (t *loadTracker) activeOrders(restaurantID string) int {
	t.mu.RLock()
	defer t.mu.RUnlock()
	return t.active[restaurantID]
}

func (t *loadTracker) health(w http.ResponseWriter, r *http.Request) {
	if t.conn.Load().IsClosed() {
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	}
	w.WriteHeader(http.StatusOK)
}

func (t *loadTracker) close() error {
	return t.conn.Load().Close()
}
