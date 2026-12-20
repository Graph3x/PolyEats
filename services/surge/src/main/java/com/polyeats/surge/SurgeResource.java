package com.polyeats.surge;

import io.quarkus.security.Authenticated;

import jakarta.inject.Inject;
import jakarta.ws.rs.BadRequestException;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.QueryParam;

@Path("/surge")
@Authenticated
public class SurgeResource {

    public record Surge(int percent) {}

    private static final int WAITING_WEIGHT = 2;
    private static final int FREE_PRESSURE = 5;
    private static final int PERCENT_PER_PRESSURE = 5;
    private static final int MAX_PERCENT = 50;

    @Inject LoadStore loads;

    @GET
    public Surge surge(@QueryParam("restaurantId") String restaurantId) {
        if (restaurantId == null || restaurantId.isEmpty()) {
            throw new BadRequestException();
        }
        LoadStore.Load load = loads.find(restaurantId);
        int pressure = load.activeOrders() + WAITING_WEIGHT * load.waitingOrders();
        int percent = PERCENT_PER_PRESSURE * Math.max(0, pressure - FREE_PRESSURE);
        return new Surge(Math.min(MAX_PERCENT, percent));
    }
}
