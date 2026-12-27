package main

import (
	"context"
	"errors"
	"log"
	"net/http"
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
	reconnectDelay = 2 * time.Second

	durable    = true
	autoDelete = true
	internal   = true
	noWait     = true
	mandatory  = true
	immediate  = true
)

var errNacked = errors.New("publish nacked by the broker")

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

type session struct {
	conn    *amqp.Connection
	channel *amqp.Channel
	closed  chan *amqp.Error
}

type broker struct {
	url     string
	current atomic.Pointer[session]
	tracer  trace.Tracer
}

func newBroker(url string) (*broker, error) {
	s, err := dial(url)
	if err != nil {
		return nil, err
	}
	b := &broker{url: url, tracer: otel.Tracer("order-event-ingress")}
	b.current.Store(s)
	go b.supervise(s)
	return b, nil
}

func dial(url string) (*session, error) {
	conn, err := amqp.Dial(url)
	if err != nil {
		return nil, err
	}
	s := &session{conn: conn, closed: conn.NotifyClose(make(chan *amqp.Error, 1))}
	s.channel, err = conn.Channel()
	if err == nil {
		err = s.channel.ExchangeDeclare(eventsExchange, amqp.ExchangeTopic, durable, !autoDelete, !internal, !noWait, nil)
	}
	if err == nil {
		err = s.channel.Confirm(!noWait)
	}
	if err != nil {
		_ = conn.Close()
		return nil, err
	}
	return s, nil
}

// A graceful close sends no error, so only a lost connection is redialled.
func (b *broker) supervise(s *session) {
	for lost := range s.closed {
		log.Printf("broker connection lost: %v", lost)
		for {
			time.Sleep(reconnectDelay)
			next, err := dial(b.url)
			if err == nil {
				b.current.Store(next)
				go b.supervise(next)
				return
			}
			log.Printf("broker reconnect: %v", err)
		}
	}
}

func (b *broker) health(w http.ResponseWriter, r *http.Request) {
	if b.current.Load().conn.IsClosed() {
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	}
	w.WriteHeader(http.StatusOK)
}

func (b *broker) publish(ctx context.Context, key string, body []byte) error {
	ctx, span := b.tracer.Start(ctx, eventsExchange+" publish",
		trace.WithSpanKind(trace.SpanKindProducer),
		trace.WithAttributes(
			attribute.String("messaging.system", "rabbitmq"),
			attribute.String("messaging.destination.name", eventsExchange),
			attribute.String("messaging.rabbitmq.destination.routing_key", key),
			attribute.String("messaging.operation", "publish"),
			attribute.Int("messaging.message.body.size", len(body)),
		))
	defer span.End()

	headers := amqp.Table{}
	otel.GetTextMapPropagator().Inject(ctx, headerCarrier(headers))
	message := amqp.Publishing{
		Headers:      headers,
		ContentType:  "application/json",
		DeliveryMode: amqp.Persistent,
		Body:         body,
	}

	confirmation, err := b.current.Load().channel.PublishWithDeferredConfirmWithContext(ctx, eventsExchange, key, !mandatory, !immediate, message)
	if err == nil {
		var acked bool
		acked, err = confirmation.WaitContext(ctx)
		if err == nil && !acked {
			err = errNacked
		}
	}
	if err != nil {
		span.RecordError(err)
		span.SetStatus(codes.Error, err.Error())
	}
	return err
}

func (b *broker) close() error {
	return b.current.Load().conn.Close()
}
