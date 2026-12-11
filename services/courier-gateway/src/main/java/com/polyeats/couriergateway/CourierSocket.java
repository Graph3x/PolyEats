package com.polyeats.couriergateway;

import com.polyeats.courierlocation.Ack;
import com.polyeats.courierlocation.CourierLocationGrpc;
import com.polyeats.courierlocation.Position;

import io.grpc.Channel;
import io.grpc.Metadata;
import io.grpc.stub.MetadataUtils;
import io.grpc.stub.StreamObserver;
import io.opentelemetry.api.trace.Span;
import io.quarkus.grpc.GrpcClient;
import io.quarkus.security.Authenticated;
import io.quarkus.websockets.next.OnClose;
import io.quarkus.websockets.next.OnOpen;
import io.quarkus.websockets.next.OnTextMessage;
import io.quarkus.websockets.next.WebSocket;
import io.quarkus.websockets.next.WebSocketConnection;

import jakarta.inject.Inject;

import org.eclipse.microprofile.jwt.JsonWebToken;

import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

@WebSocket(path = "/couriers/ws")
@Authenticated
public class CourierSocket {

    private static final Metadata.Key<String> AUTHORIZATION =
            Metadata.Key.of("authorization", Metadata.ASCII_STRING_MARSHALLER);

    @Inject JsonWebToken jwt;

    @GrpcClient("courier-location")
    Channel courierLocation;

    private final Map<String, StreamObserver<Position>> reports = new ConcurrentHashMap<>();

    private final Map<String, Span> upgrades = new ConcurrentHashMap<>();

    @OnOpen
    public void open(WebSocketConnection connection) {
        // The agent never ends the upgrade request's server span; ending it on close makes it
        // span the connection.
        upgrades.put(connection.id(), Span.current());
        Metadata headers = new Metadata();
        headers.put(AUTHORIZATION, "Bearer " + jwt.getRawToken());
        StreamObserver<Position> report =
                CourierLocationGrpc.newStub(courierLocation)
                        .withInterceptors(MetadataUtils.newAttachHeadersInterceptor(headers))
                        .report(new Acks(connection));
        reports.put(connection.id(), report);
    }

    @OnTextMessage
    public void position(Location location, WebSocketConnection connection) {
        StreamObserver<Position> report = reports.get(connection.id());
        if (report != null) {
            report.onNext(
                    Position.newBuilder().setLat(location.lat()).setLon(location.lon()).build());
        }
    }

    @OnClose
    public void close(WebSocketConnection connection) {
        StreamObserver<Position> report = reports.remove(connection.id());
        if (report != null) {
            report.onCompleted();
        }
        Span upgrade = upgrades.remove(connection.id());
        if (upgrade != null) {
            upgrade.end();
        }
    }

    private final class Acks implements StreamObserver<Ack> {

        private final WebSocketConnection connection;

        Acks(WebSocketConnection connection) {
            this.connection = connection;
        }

        @Override
        public void onNext(Ack ack) {
            connection.sendText("{}").subscribe().with(sent -> {}, failed -> {});
        }

        @Override
        public void onError(Throwable error) {
            end();
        }

        @Override
        public void onCompleted() {
            end();
        }

        private void end() {
            reports.remove(connection.id());
            if (!connection.isClosed()) {
                connection.close().subscribe().with(closed -> {}, failed -> {});
            }
        }
    }
}
