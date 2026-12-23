package com.polyeats.orderstate;

import io.quarkus.security.Authenticated;

import jakarta.inject.Inject;
import jakarta.ws.rs.BadRequestException;
import jakarta.ws.rs.ForbiddenException;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.Produces;
import jakarta.ws.rs.QueryParam;
import jakarta.ws.rs.core.MediaType;

import org.eclipse.microprofile.jwt.JsonWebToken;

import java.util.List;

@Path("/orders")
@Authenticated
public class OrderResource {

    private static final List<Order.Status> CLOSED =
            List.of(Order.Status.DELIVERED, Order.Status.CANCELLED);

    @Inject JsonWebToken jwt;

    @GET
    @Path("/open")
    @Produces(MediaType.TEXT_PLAIN)
    public long open(
            @QueryParam("restaurantId") String restaurantId,
            @QueryParam("courierId") String courierId) {
        if ((restaurantId == null) == (courierId == null)) {
            throw new BadRequestException();
        }

        String field = restaurantId != null ? "restaurantId" : "courierId";
        String ownerId = restaurantId != null ? restaurantId : courierId;

        if (!jwt.getSubject().equals(ownerId)) {
            throw new ForbiddenException();
        }

        return Order.count(field + " = ?1 and status not in ?2", ownerId, CLOSED);
    }
}
