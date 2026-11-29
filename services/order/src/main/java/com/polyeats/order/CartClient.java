package com.polyeats.order;

import jakarta.ws.rs.DELETE;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.PathParam;

import org.eclipse.microprofile.rest.client.annotation.RegisterClientHeaders;
import org.eclipse.microprofile.rest.client.inject.RegisterRestClient;

@Path("/carts")
@RegisterRestClient(configKey = "cart")
@RegisterClientHeaders
public interface CartClient {

    @GET
    @Path("/{accountId}")
    Cart get(@PathParam("accountId") String accountId);

    @DELETE
    @Path("/{accountId}")
    void clear(@PathParam("accountId") String accountId);
}
