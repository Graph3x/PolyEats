package com.polyeats.courierprofile;

import jakarta.ws.rs.GET;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.Produces;
import jakarta.ws.rs.QueryParam;
import jakarta.ws.rs.core.MediaType;

import org.eclipse.microprofile.rest.client.annotation.RegisterClientHeaders;
import org.eclipse.microprofile.rest.client.inject.RegisterRestClient;

@Path("/orders")
@RegisterRestClient(configKey = "order-state")
@RegisterClientHeaders
public interface OrderStateClient {

    @GET
    @Path("/open")
    @Produces(MediaType.TEXT_PLAIN)
    long open(@QueryParam("courierId") String courierId);
}
