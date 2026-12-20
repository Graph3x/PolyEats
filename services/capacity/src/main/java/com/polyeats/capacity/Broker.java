package com.polyeats.capacity;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.rabbitmq.client.AMQP;
import com.rabbitmq.client.BuiltinExchangeType;
import com.rabbitmq.client.Channel;
import com.rabbitmq.client.Connection;
import com.rabbitmq.client.ConnectionFactory;
import com.rabbitmq.client.DefaultConsumer;
import com.rabbitmq.client.Envelope;

import io.quarkus.logging.Log;
import io.quarkus.runtime.StartupEvent;

import jakarta.annotation.PreDestroy;
import jakarta.enterprise.context.ApplicationScoped;
import jakarta.enterprise.event.Observes;
import jakarta.inject.Inject;

import org.eclipse.microprofile.config.inject.ConfigProperty;

import java.io.IOException;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;

@ApplicationScoped
public class Broker {

    private static final String EVENTS = "events";
    private static final String QUEUE = "capacity";
    private static final List<String> BINDINGS =
            List.of("order.accepted", "order.ready", "courier.assigned");
    private static final Map<String, Object> QUEUE_ARGUMENTS =
            Map.of("x-queue-type", "quorum", "x-delivery-limit", 5);
    private static final int PREFETCH = 10;
    private static final int PERSISTENT = 2;
    private static final boolean DURABLE = true;
    private static final boolean EXCLUSIVE = true;
    private static final boolean AUTO_DELETE = true;
    private static final boolean AUTO_ACK = true;
    private static final boolean MULTIPLE = true;
    private static final boolean REQUEUE = true;
    private static final long CONFIRM_TIMEOUT_MS = 5000;

    @ConfigProperty(name = "amqp.url")
    String url;

    @Inject ObjectMapper json;

    @Inject LoadTracker tracker;

    private final AtomicBoolean ready = new AtomicBoolean();
    private Connection connection;
    private Channel publisher;

    void start(@Observes StartupEvent event) throws Exception {
        ConnectionFactory factory = new ConnectionFactory();
        factory.setUri(url);
        connection = factory.newConnection("capacity");

        Channel setup = connection.createChannel();
        setup.exchangeDeclare(EVENTS, BuiltinExchangeType.TOPIC, DURABLE);
        setup.queueDeclare(QUEUE, DURABLE, !EXCLUSIVE, !AUTO_DELETE, QUEUE_ARGUMENTS);
        for (String binding : BINDINGS) {
            setup.queueBind(QUEUE, EVENTS, binding);
        }
        setup.close();

        publisher = connection.createChannel();
        publisher.confirmSelect();

        Channel consumer = connection.createChannel();
        consumer.basicQos(PREFETCH);
        consumer.basicConsume(
                QUEUE,
                !AUTO_ACK,
                new DefaultConsumer(consumer) {
                    @Override
                    public void handleDelivery(
                            String tag,
                            Envelope envelope,
                            AMQP.BasicProperties properties,
                            byte[] body)
                            throws IOException {
                        deliver(getChannel(), envelope, body);
                    }
                });

        ready.set(true);
    }

    @PreDestroy
    void stop() throws IOException {
        if (connection != null) {
            connection.close();
        }
    }

    public boolean ready() {
        return ready.get();
    }

    public void publish(String routingKey, Object body) {
        try {
            publisher.basicPublish(
                    EVENTS,
                    routingKey,
                    new AMQP.BasicProperties.Builder()
                            .contentType("application/json")
                            .deliveryMode(PERSISTENT)
                            .build(),
                    json.writeValueAsBytes(body));
            publisher.waitForConfirmsOrDie(CONFIRM_TIMEOUT_MS);
        } catch (IOException | InterruptedException | TimeoutException e) {
            throw new IllegalStateException("publish of " + routingKey + " not confirmed", e);
        }
    }

    private void deliver(Channel channel, Envelope envelope, byte[] body) throws IOException {
        String key = envelope.getRoutingKey();
        long tag = envelope.getDeliveryTag();
        try {
            tracker.handle(key, body);
            channel.basicAck(tag, !MULTIPLE);
        } catch (LoadTracker.Dropped e) {
            Log.warnf("dropped %s: %s", key, e.getMessage());
            channel.basicAck(tag, !MULTIPLE);
        } catch (RuntimeException e) {
            Log.errorf(e, "requeued %s", key);
            channel.basicNack(tag, !MULTIPLE, REQUEUE);
        }
    }
}
