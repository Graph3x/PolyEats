package com.polyeats.capacity;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import io.quarkus.narayana.jta.QuarkusTransaction;

import jakarta.enterprise.context.ApplicationScoped;
import jakarta.inject.Inject;

import java.io.IOException;
import java.util.Map;

@ApplicationScoped
public class LoadTracker {

    public static class Dropped extends RuntimeException {
        public Dropped(String reason) {
            super(reason);
        }

        public Dropped(String reason, Throwable cause) {
            super(reason, cause);
        }
    }

    private static final String MARK_READY = "ready = true where orderId = ?1";
    private static final String MARK_ASSIGNED = "assigned = true where orderId = ?1";

    @Inject Broker broker;

    @Inject ObjectMapper json;

    public void handle(String routingKey, byte[] raw) {
        JsonNode body = parse(raw);
        String id = text(body, "order_id");
        switch (routingKey) {
            case "order.accepted" -> {
                String restaurantId = text(body, "restaurant_id");
                accept(id, restaurantId);
                publishLoad(restaurantId);
                publishBacklog(restaurantId);
            }
            case "order.ready" -> publishLoad(mark(id, MARK_READY));
            case "courier.assigned" -> publishBacklog(mark(id, MARK_ASSIGNED));
            default -> throw new Dropped("unknown routing key");
        }
    }

    private void accept(String id, String restaurantId) {
        QuarkusTransaction.requiringNew()
                .run(() -> {
                    if (Order.findById(id) == null) {
                        Order order = new Order();
                        order.orderId = id;
                        order.restaurantId = restaurantId;
                        order.persist();
                    }
                });
    }

    private String mark(String id, String update) {
        return QuarkusTransaction.requiringNew()
                .call(() -> {
                    // Requeued, not dropped: order.accepted may itself still be requeued.
                    if (Order.update(update, id) == 0) {
                        throw new IllegalStateException("unknown order " + id);
                    }
                    return Order.<Order>findById(id).restaurantId;
                });
    }

    private void publishLoad(String restaurantId) {
        long active = QuarkusTransaction.requiringNew().call(() -> Order.countActive(restaurantId));
        broker.publish(
                "capacity.restaurant_load",
                Map.of("restaurant_id", restaurantId, "active_orders", active));
    }

    private void publishBacklog(String restaurantId) {
        long waiting =
                QuarkusTransaction.requiringNew().call(() -> Order.countWaiting(restaurantId));
        broker.publish(
                "capacity.courier_backlog",
                Map.of("restaurant_id", restaurantId, "waiting_orders", waiting));
    }

    private JsonNode parse(byte[] raw) {
        try {
            return json.readTree(raw);
        } catch (IOException e) {
            throw new Dropped("malformed body", e);
        }
    }

    private static String text(JsonNode body, String field) {
        JsonNode value = body.get(field);
        if (value == null || !value.isTextual() || value.asText().isEmpty()) {
            throw new Dropped("missing " + field);
        }
        return value.asText();
    }
}
