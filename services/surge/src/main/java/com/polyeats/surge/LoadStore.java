package com.polyeats.surge;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import io.quarkus.redis.datasource.RedisDataSource;
import io.quarkus.redis.datasource.hash.HashCommands;

import jakarta.enterprise.context.ApplicationScoped;
import jakarta.inject.Inject;

import java.io.IOException;
import java.util.Map;

@ApplicationScoped
public class LoadStore {

    public static class Dropped extends RuntimeException {
        public Dropped(String reason) {
            super(reason);
        }

        public Dropped(String reason, Throwable cause) {
            super(reason, cause);
        }
    }

    public record Load(int activeOrders, int waitingOrders) {}

    private static final String PREFIX = "load:";
    private static final String ACTIVE = "active_orders";
    private static final String WAITING = "waiting_orders";

    private final HashCommands<String, String, Integer> loads;

    @Inject ObjectMapper json;

    public LoadStore(RedisDataSource valkey) {
        loads = valkey.hash(Integer.class);
    }

    public void handle(String routingKey, byte[] raw) {
        JsonNode body = parse(raw);
        switch (routingKey) {
            case "capacity.restaurant_load" -> store(body, ACTIVE);
            case "capacity.courier_backlog" -> store(body, WAITING);
            default -> throw new Dropped("unknown routing key");
        }
    }

    public Load find(String restaurantId) {
        Map<String, Integer> counts = loads.hgetall(PREFIX + restaurantId);
        return new Load(counts.getOrDefault(ACTIVE, 0), counts.getOrDefault(WAITING, 0));
    }

    private void store(JsonNode body, String field) {
        JsonNode restaurantId = body.get("restaurant_id");
        JsonNode count = body.get(field);
        if (restaurantId == null || !restaurantId.isTextual() || count == null || !count.isInt()) {
            throw new Dropped("malformed body");
        }
        loads.hset(PREFIX + restaurantId.asText(), field, count.asInt());
    }

    private JsonNode parse(byte[] raw) {
        try {
            return json.readTree(raw);
        } catch (IOException e) {
            throw new Dropped("malformed body", e);
        }
    }
}
