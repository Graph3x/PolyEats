package com.polyeats.orderstate;

import jakarta.inject.Inject;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.core.Response;

@Path("/health")
public class HealthResource {

    @Inject Broker broker;

    @GET
    public Response health() {
        return Response.status(broker.ready() ? 200 : 503).build();
    }
}
