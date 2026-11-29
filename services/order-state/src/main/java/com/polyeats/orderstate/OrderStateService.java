package com.polyeats.orderstate;

import io.grpc.stub.StreamObserver;
import io.quarkus.grpc.GrpcService;
import io.quarkus.security.Authenticated;
import io.smallrye.common.annotation.Blocking;

@GrpcService
@Authenticated
public class OrderStateService extends OrderStateGrpc.OrderStateImplBase {

    @Override
    @Blocking
    public void create(CreateRequest request, StreamObserver<CreateResponse> response) {
        response.onNext(CreateResponse.getDefaultInstance());
        response.onCompleted();
    }
}
