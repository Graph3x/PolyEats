package com.polyeats.orderstate;

import static com.polyeats.orderstate.Order.Status.AWAITING_RESTAURANT;
import static com.polyeats.orderstate.Order.Status.CANCELLED;
import static com.polyeats.orderstate.Order.Status.DELIVERED;
import static com.polyeats.orderstate.Order.Status.IN_PROGRESS;
import static com.polyeats.orderstate.Order.Status.PENDING_PAYMENT;
import static com.polyeats.orderstate.Order.Status.PICKED_UP;
import static com.polyeats.orderstate.Order.Status.REFUNDING;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import io.quarkus.narayana.jta.QuarkusTransaction;

import jakarta.enterprise.context.ApplicationScoped;
import jakarta.inject.Inject;

import java.io.IOException;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Predicate;

@ApplicationScoped
public class Saga {

    public static class Dropped extends RuntimeException {
        public Dropped(String reason) {
            super(reason);
        }

        public Dropped(String reason, Throwable cause) {
            super(reason, cause);
        }
    }

    private static final List<Order.Status> ASSIGNABLE = List.of(IN_PROGRESS, PICKED_UP, DELIVERED);
    private static final String ADVANCE = "status = ?1 where orderId = ?2 and status = ?3";
    private static final String MARK_READY = "ready = true where orderId = ?1 and status = ?2";
    private static final String PICK_UP =
            "status = ?1 where orderId = ?2 and status = ?3 and ready = true";
    private static final String ASSIGN = "courierId = ?1 where orderId = ?2 and status in ?3";

    @Inject Broker broker;

    @Inject ObjectMapper json;

    public void create(String orderId, String accountId, String restaurantId, long amount) {
        Order order =
                QuarkusTransaction.requiringNew()
                        .call(() -> {
                            Order existing = Order.findById(orderId);
                            if (existing != null) {
                                return existing;
                            }
                            Order created = new Order();
                            created.orderId = orderId;
                            created.accountId = accountId;
                            created.restaurantId = restaurantId;
                            created.amount = amount;
                            created.status = amount == 0 ? AWAITING_RESTAURANT : PENDING_PAYMENT;
                            created.persist();
                            return created;
                        });
        if (order.status == PENDING_PAYMENT) {
            broker.publish(
                    Broker.COMMANDS,
                    "payment.cmd.authorize",
                    Map.of("order_id", orderId, "amount", order.amount));
        } else if (order.status == AWAITING_RESTAURANT && order.amount == 0) {
            announce(order, "order.placed");
        }
    }

    public void handle(String routingKey, byte[] raw) {
        JsonNode body = parse(raw);
        String id = text(body, "order_id");
        switch (routingKey) {
            case "payment.authorized" ->
                    announce(advance(id, PENDING_PAYMENT, AWAITING_RESTAURANT), "order.placed");
            case "payment.declined" ->
                    announce(
                            advance(id, PENDING_PAYMENT, CANCELLED),
                            "order.cancelled",
                            Map.of("reason", "declined"));
            case "payment.refunded" ->
                    announce(
                            advance(id, REFUNDING, CANCELLED),
                            "order.cancelled",
                            Map.of("reason", "rejected"));
            case "order.external.accepted" -> {
                String pickupAt = text(body, "pickup_at");
                announce(
                        advance(id, AWAITING_RESTAURANT, IN_PROGRESS),
                        "order.accepted",
                        Map.of("pickup_at", pickupAt));
            }
            case "order.external.rejected" -> {
                if (find(id).amount == 0) {
                    announce(
                            advance(id, AWAITING_RESTAURANT, CANCELLED),
                            "order.cancelled",
                            Map.of("reason", "rejected"));
                } else {
                    advance(id, AWAITING_RESTAURANT, REFUNDING);
                    broker.publish(Broker.COMMANDS, "payment.cmd.refund", Map.of("order_id", id));
                }
            }
            case "order.external.ready" -> {
                Predicate<Order> done = order -> order.status == IN_PROGRESS && order.ready;
                announce(apply(id, done, MARK_READY, id, IN_PROGRESS), "order.ready");
            }
            case "order.external.picked_up" -> {
                Predicate<Order> done = order -> order.status == PICKED_UP;
                announce(apply(id, done, PICK_UP, PICKED_UP, id, IN_PROGRESS), "order.picked_up");
            }
            case "order.external.delivered" ->
                    announce(advance(id, PICKED_UP, DELIVERED), "order.delivered");
            case "courier.assigned" -> {
                String courierId = text(body, "courier_id");
                Predicate<Order> done =
                        order ->
                                ASSIGNABLE.contains(order.status)
                                        && courierId.equals(order.courierId);
                apply(id, done, ASSIGN, courierId, id, ASSIGNABLE);
            }
            default -> throw new Dropped("unknown routing key");
        }
    }

    private Order advance(String id, Order.Status from, Order.Status to) {
        return apply(id, order -> order.status == to, ADVANCE, to, id, from);
    }

    // A redelivery whose update already applied passes `done` again, so its event is re-emitted.
    private Order apply(String id, Predicate<Order> done, String update, Object... params) {
        Order order =
                present(
                        id,
                        QuarkusTransaction.requiringNew()
                                .call(() -> {
                                    Order.update(update, params);
                                    return Order.<Order>findById(id);
                                }));
        if (!done.test(order)) {
            throw new Dropped("order " + id + " is " + order.status);
        }
        return order;
    }

    private Order find(String id) {
        return present(id, QuarkusTransaction.requiringNew().call(() -> Order.<Order>findById(id)));
    }

    private static Order present(String id, Order order) {
        if (order == null) {
            throw new Dropped("unknown order " + id);
        }
        return order;
    }

    private void announce(Order order, String routingKey) {
        announce(order, routingKey, Map.of());
    }

    private void announce(Order order, String routingKey, Map<String, Object> extra) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("order_id", order.orderId);
        body.put("account_id", order.accountId);
        body.put("restaurant_id", order.restaurantId);
        body.putAll(extra);
        broker.publish(Broker.EVENTS, routingKey, body);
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
