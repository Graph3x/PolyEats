package main

import (
	"context"
	"errors"
	"fmt"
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
	queueName      = "dispatch"
	acceptedKey    = "order.accepted"
	deliveredKey   = "order.delivered"
	cancelledKey   = "order.cancelled"
	assignedKey    = "courier.assigned"
	prefetch       = 10
	deliveryLimit  = 5
	reconnectDelay = 2 * time.Second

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

type session struct {
	conn      *amqp.Connection
	publisher *amqp.Channel
	consumer  *amqp.Channel
	closed    chan *amqp.Error
}

type broker struct {
	url      string
	current  atomic.Pointer[session]
	handlers map[string]handler
	tracer   trace.Tracer
}

func newBroker(url string) (*broker, error) {
	s, err := connect(url)
	if err != nil {
		return nil, err
	}
	b := &broker{url: url, tracer: otel.Tracer("dispatch")}
	b.current.Store(s)
	return b, nil
}

func connect(url string) (*session, error) {
	conn, err := amqp.Dial(url)
	if err != nil {
		return nil, err
	}
	s := &session{conn: conn, closed: conn.NotifyClose(make(chan *amqp.Error, 1))}
	if err := s.declare(); err != nil {
		_ = conn.Close()
		return nil, err
	}
	return s, nil
}

func (s *session) declare() error {
	var err error
	if s.publisher, err = s.conn.Channel(); err != nil {
		return err
	}
	if err = s.publisher.ExchangeDeclare(eventsExchange, amqp.ExchangeTopic, durable, !autoDelete, !internal, !noWait, nil); err != nil {
		return err
	}
	if err = s.publisher.Confirm(!noWait); err != nil {
		return err
	}
	if s.consumer, err = s.conn.Channel(); err != nil {
		return err
	}
	arguments := amqp.Table{"x-queue-type": "quorum", "x-delivery-limit": deliveryLimit}
	if _, err = s.consumer.QueueDeclare(queueName, durable, !autoDelete, !exclusive, !noWait, arguments); err != nil {
		return err
	}
	return s.consumer.Qos(prefetch, 0, !global)
}

func (b *broker) health(w http.ResponseWriter, r *http.Request) {
	if b.current.Load().conn.IsClosed() {
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	}
	w.WriteHeader(http.StatusOK)
}

func (b *broker) consume(handlers map[string]handler) error {
	b.handlers = handlers
	s := b.current.Load()
	if err := b.subscribe(s); err != nil {
		return err
	}
	go b.supervise(s)
	return nil
}

func (b *broker) subscribe(s *session) error {
	for key := range b.handlers {
		if err := s.consumer.QueueBind(queueName, key, eventsExchange, !noWait, nil); err != nil {
			return err
		}
	}
	deliveries, err := s.consumer.Consume(queueName, "", !autoAck, !exclusive, !noLocal, !noWait, nil)
	if err != nil {
		return err
	}
	go func() {
		for delivery := range deliveries {
			b.deliver(delivery, b.handlers[delivery.RoutingKey])
		}
	}()
	return nil
}

// A graceful close sends no error, so only a lost connection is redialled.
func (b *broker) supervise(s *session) {
	for lost := range s.closed {
		log.Printf("broker connection lost: %v", lost)
		for {
			time.Sleep(reconnectDelay)
			next, err := connect(b.url)
			if err == nil {
				b.current.Store(next)
				if err = b.subscribe(next); err == nil {
					go b.supervise(next)
					return
				}
				_ = next.conn.Close()
			}
			log.Printf("broker reconnect: %v", err)
		}
	}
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

	confirmation, err := b.current.Load().publisher.PublishWithDeferredConfirmWithContext(ctx, eventsExchange, key, !mandatory, !immediate, message)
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
