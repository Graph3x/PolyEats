package main

import (
	"context"
	"errors"
	"net/http"

	amqp "github.com/rabbitmq/amqp091-go"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/trace"
)

const (
	eventsExchange = "events"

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

type broker struct {
	conn    *amqp.Connection
	channel *amqp.Channel
	tracer  trace.Tracer
}

func newBroker(url string) (*broker, error) {
	conn, err := amqp.Dial(url)
	if err != nil {
		return nil, err
	}
	channel, err := conn.Channel()
	if err == nil {
		err = channel.ExchangeDeclare(eventsExchange, amqp.ExchangeTopic, durable, !autoDelete, !internal, !noWait, nil)
	}
	if err == nil {
		err = channel.Confirm(!noWait)
	}
	if err != nil {
		_ = conn.Close()
		return nil, err
	}
	return &broker{conn: conn, channel: channel, tracer: otel.Tracer("order-event-ingress")}, nil
}

func (b *broker) health(w http.ResponseWriter, r *http.Request) {
	if b.conn.IsClosed() {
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

	confirmation, err := b.channel.PublishWithDeferredConfirmWithContext(ctx, eventsExchange, key, !mandatory, !immediate, message)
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
	return b.conn.Close()
}
