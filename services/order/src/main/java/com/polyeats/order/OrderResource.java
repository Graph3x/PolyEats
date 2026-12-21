package com.polyeats.order;

import com.polyeats.orderstate.CreateRequest;
import com.polyeats.orderstate.OrderStateGrpc;

import io.grpc.StatusRuntimeException;
import io.quarkus.grpc.GrpcClient;
import io.quarkus.grpc.RegisterClientInterceptor;
import io.quarkus.narayana.jta.QuarkusTransaction;
import io.quarkus.security.Authenticated;

import jakarta.inject.Inject;
import jakarta.ws.rs.ClientErrorException;
import jakarta.ws.rs.ForbiddenException;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.NotFoundException;
import jakarta.ws.rs.POST;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.PathParam;
import jakarta.ws.rs.ProcessingException;
import jakarta.ws.rs.core.Response;

import org.eclipse.microprofile.jwt.JsonWebToken;
import org.eclipse.microprofile.rest.client.inject.RestClient;
import org.hibernate.exception.ConstraintViolationException;
import org.jboss.resteasy.reactive.ClientWebApplicationException;
import org.jboss.resteasy.reactive.server.ServerExceptionMapper;

import java.util.List;
import java.util.UUID;
import java.util.concurrent.TimeUnit;

@Path("/orders")
@Authenticated
public class OrderResource {

    private static final long DEADLINE_SECONDS = 5;

    @Inject JsonWebToken jwt;

    @Inject @RestClient CartClient carts;

    @GrpcClient("order-state")
    @RegisterClientInterceptor(BearerForwarder.class)
    OrderStateGrpc.OrderStateBlockingStub orderState;

    @POST
    public Response checkout() {
        String accountId = jwt.getSubject();
        List<Order> orders = Order.list("accountId = ?1 and sagaStarted = false", accountId);
        if (orders.isEmpty()) {
            orders = place(accountId);
        }
        orders.forEach(this::start);
        return Response.status(Response.Status.CREATED).entity(orders).build();
    }

    @GET
    @Path("/{id}")
    public Order byId(@PathParam("id") String id) {
        Order order = Order.<Order>findByIdOptional(id).orElseThrow(NotFoundException::new);
        if (!order.accountId.equals(jwt.getSubject())) {
            throw new ForbiddenException();
        }
        return order;
    }

    private List<Order> place(String accountId) {
        List<Cart.Group> groups = carts.get(accountId).restaurants();
        boolean unavailable =
                groups.stream()
                        .flatMap(group -> group.lines().stream())
                        .anyMatch(line -> !line.available());
        if (groups.isEmpty() || unavailable) {
            throw new ClientErrorException(Response.Status.CONFLICT);
        }

        List<Order> orders =
                QuarkusTransaction.requiringNew()
                        .call(() -> groups.stream().map(group -> store(accountId, group)).toList());
        try {
            carts.clear(accountId);
        } catch (RuntimeException e) {
            List<String> ids = orders.stream().map(order -> order.orderId).toList();
            QuarkusTransaction.requiringNew().run(() -> Order.delete("orderId in ?1", ids));
            throw e;
        }
        return orders;
    }

    private static Order store(String accountId, Cart.Group group) {
        Order order = new Order();
        order.orderId = UUID.randomUUID().toString();
        order.accountId = accountId;
        order.restaurantId = group.restaurantId();
        order.total = group.total();
        for (Cart.Line line : group.lines()) {
            Order.Line stored = new Order.Line();
            stored.itemId = line.itemId();
            stored.name = line.name();
            stored.unitPrice = line.unitPrice();
            stored.quantity = line.quantity();
            stored.lineTotal = line.lineTotal();
            order.lines.add(stored);
        }
        order.persistAndFlush();
        return order;
    }

    private void start(Order order) {
        orderState
                .withDeadlineAfter(DEADLINE_SECONDS, TimeUnit.SECONDS)
                .create(
                        CreateRequest.newBuilder()
                                .setOrderId(order.orderId)
                                .setAccountId(order.accountId)
                                .setRestaurantId(order.restaurantId)
                                .setAmount(order.total)
                                .build());
        QuarkusTransaction.requiringNew()
                .run(() -> Order.update("sagaStarted = true where orderId = ?1", order.orderId));
    }

    @ServerExceptionMapper
    public Response checkoutInProgress(ConstraintViolationException e) {
        return Response.status("23505".equals(e.getSQLState()) ? 409 : 500).build();
    }

    @ServerExceptionMapper
    public Response dependencyRejected(ClientWebApplicationException e) {
        return Response.status(502).build();
    }

    @ServerExceptionMapper
    public Response dependencyUnavailable(ProcessingException e) {
        return Response.status(502).build();
    }

    @ServerExceptionMapper
    public Response orderStateFailed(StatusRuntimeException e) {
        return Response.status(502).build();
    }
}
