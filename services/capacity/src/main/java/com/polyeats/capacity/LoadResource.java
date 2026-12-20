package com.polyeats.capacity;

import io.quarkus.security.Authenticated;

import jakarta.inject.Inject;
import jakarta.ws.rs.ForbiddenException;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.PathParam;

import org.eclipse.microprofile.jwt.JsonWebToken;

@Path("/restaurants")
@Authenticated
public class LoadResource {

    public record Load(long activeOrders, long waitingOrders) {}

    @Inject JsonWebToken jwt;

    @GET
    @Path("/{id}/load")
    public Load load(@PathParam("id") String id) {
        if (!id.equals(jwt.getSubject())) {
            throw new ForbiddenException();
        }
        return new Load(Order.countActive(id), Order.countWaiting(id));
    }
}
