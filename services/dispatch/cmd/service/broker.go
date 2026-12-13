package main

import (
	"context"
	"errors"
	"fmt"
	"log"
	"net/http"

	amqp "github.com/rabbitmq/amqp091-go"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/trace"
)

const (
	eventsExchange = "events"
	queueName      = "dispatch"
	acceptedKey    = "order.accepted"
	deliveredKey   = "order.delivered"
	cancelledKey   = "order.cancelled"
	assignedKey    = "courier.assigned"
	prefetch       = 10
	deliveryLimit  = 5

	durable    = true
	autoDelete = true
	internal   = true
	exclusive  = true
	noWait     = true
	noLocal    = true
	autoAck    = true
	global     = true
	mandatory  = true
	immediate  = true
	multiple   = true
	requeue    = true
)

var (
	errNacked  = errors.New("publish nacked by the broker")
	errDropped = errors.New("dropped")
)

type handler func(ctx context.Context, body []byte) error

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
	conn      *amqp.Connection
	publisher *amqp.Channel
	consumer  *amqp.Channel
	tracer    trace.Tracer
}

func newBroker(url string) (*broker, error) {
	conn, err := amqp.Dial(url)
	if err != nil {
		return nil, err
	}
	b := &broker{conn: conn, tracer: otel.Tracer("dispatch")}
	if err := b.declare(); err != nil {
		_ = conn.Close()
		return nil, err
	}
	return b, nil
}

func (b *broker) declare() error {
	var err error
	if b.publisher, err = b.conn.Channel(); err != nil {
		return err
	}
	if err = b.publisher.ExchangeDeclare(eventsExchange, amqp.ExchangeTopic, durable, !autoDelete, !internal, !noWait, nil); err != nil {
		return err
	}
	if err = b.publisher.Confirm(!noWait); err != nil {
		return err
	}
	if b.consumer, err = b.conn.Channel(); err != nil {
		return err
	}
	arguments := amqp.Table{"x-queue-type": "quorum", "x-delivery-limit": deliveryLimit}
	if _, err = b.consumer.QueueDeclare(queueName, durable, !autoDelete, !exclusive, !noWait, arguments); err != nil {
		return err
	}
	return b.consumer.Qos(prefetch, 0, !global)
}

func (b *broker) health(w http.ResponseWriter, r *http.Request) {
	if b.conn.IsClosed() {
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	}
	w.WriteHeader(http.StatusOK)
}

func (b *broker) consume(handlers map[string]handler) error {
	for key := range handlers {
		if err := b.consumer.QueueBind(queueName, key, eventsExchange, !noWait, nil); err != nil {
			return err
		}
	}
	deliveries, err := b.consumer.Consume(queueName, "", !autoAck, !exclusive, !noLocal, !noWait, nil)
	if err != nil {
		return err
	}
	go func() {
		for delivery := range deliveries {
			b.deliver(delivery, handlers[delivery.RoutingKey])
		}
	}()
	return nil
}

func (b *broker) deliver(delivery amqp.Delivery, handle handler) {
	ctx := otel.GetTextMapPropagator().Extract(context.Background(), headerCarrier(delivery.Headers))
	ctx, span := b.tracer.Start(ctx, queueName+" process",
		trace.WithSpanKind(trace.SpanKindConsumer),
		trace.WithAttributes(
			attribute.String("messaging.system", "rabbitmq"),
			attribute.String("messaging.destination.name", delivery.Exchange),
			attribute.String("messaging.rabbitmq.destination.routing_key", delivery.RoutingKey),
			attribute.String("messaging.operation", "process"),
			attribute.Int("messaging.message.body.size", len(delivery.Body)),
		))
	defer span.End()

	err := fmt.Errorf("%w: unbound routing key", errDropped)
	if handle != nil {
		err = handle(ctx, delivery.Body)
	}
	switch {
	case err == nil:
		err = delivery.Ack(!multiple)
	case errors.Is(err, errDropped):
		log.Printf("dropped %s: %v", delivery.RoutingKey, err)
		err = delivery.Ack(!multiple)
	default:
		log.Printf("failed %s: %v", delivery.RoutingKey, err)
		span.RecordError(err)
		span.SetStatus(codes.Error, err.Error())
		err = delivery.Nack(!multiple, requeue)
	}
	if err != nil {
		log.Printf("settle %s: %v", delivery.RoutingKey, err)
	}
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

	confirmation, err := b.publisher.PublishWithDeferredConfirmWithContext(ctx, eventsExchange, key, !mandatory, !immediate, message)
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
