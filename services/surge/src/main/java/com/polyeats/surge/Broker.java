package com.polyeats.surge;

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
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;

@ApplicationScoped
public class Broker {

    private static final String EVENTS = "events";
    private static final String QUEUE = "surge";
    private static final String BINDING = "capacity.*";
    private static final Map<String, Object> QUEUE_ARGUMENTS =
            Map.of("x-queue-type", "quorum", "x-delivery-limit", 5);
    private static final int PREFETCH = 10;
    private static final boolean DURABLE = true;
    private static final boolean EXCLUSIVE = true;
    private static final boolean AUTO_DELETE = true;
    private static final boolean AUTO_ACK = true;
    private static final boolean MULTIPLE = true;
    private static final boolean REQUEUE = true;

    @ConfigProperty(name = "amqp.url")
    String url;

    @Inject LoadStore loads;

    private final AtomicBoolean ready = new AtomicBoolean();
    private Connection connection;

    void start(@Observes StartupEvent event) throws Exception {
        ConnectionFactory factory = new ConnectionFactory();
        factory.setUri(url);
        connection = factory.newConnection("surge");

        Channel channel = connection.createChannel();
        channel.exchangeDeclare(EVENTS, BuiltinExchangeType.TOPIC, DURABLE);
        channel.queueDeclare(QUEUE, DURABLE, !EXCLUSIVE, !AUTO_DELETE, QUEUE_ARGUMENTS);
        channel.queueBind(QUEUE, EVENTS, BINDING);
        channel.basicQos(PREFETCH);
        channel.basicConsume(
                QUEUE,
                !AUTO_ACK,
                new DefaultConsumer(channel) {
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

    private void deliver(Channel channel, Envelope envelope, byte[] body) throws IOException {
        String key = envelope.getRoutingKey();
        long tag = envelope.getDeliveryTag();
        try {
            loads.handle(key, body);
            channel.basicAck(tag, !MULTIPLE);
        } catch (LoadStore.Dropped e) {
            Log.warnf("dropped %s: %s", key, e.getMessage());
            channel.basicAck(tag, !MULTIPLE);
        } catch (RuntimeException e) {
            Log.errorf(e, "requeued %s", key);
            channel.basicNack(tag, !MULTIPLE, REQUEUE);
        }
    }
}
