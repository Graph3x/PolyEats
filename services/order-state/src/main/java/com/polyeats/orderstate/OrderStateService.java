package com.polyeats.orderstate;

import io.grpc.Status;
import io.grpc.stub.StreamObserver;
import io.quarkus.grpc.GrpcService;
import io.quarkus.security.Authenticated;
import io.smallrye.common.annotation.Blocking;

import jakarta.inject.Inject;

@GrpcService
@Authenticated
public class OrderStateService extends OrderStateGrpc.OrderStateImplBase {

    @Inject Saga saga;

    @Override
    @Blocking
    public void create(CreateRequest request, StreamObserver<CreateResponse> response) {
        if (request.getOrderId().isEmpty()
                || request.getAccountId().isEmpty()
                || request.getRestaurantId().isEmpty()
                || request.getAmount() < 0) {
            response.onError(Status.INVALID_ARGUMENT.asRuntimeException());
            return;
        }
        saga.create(
                request.getOrderId(),
                request.getAccountId(),
                request.getRestaurantId(),
                request.getAmount());
        response.onNext(CreateResponse.getDefaultInstance());
        response.onCompleted();
    }
}
