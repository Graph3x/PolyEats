package main

import (
	"context"
	"log"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"syscall"
	"time"

	authpb "dispatch/auth/proto"
	availabilitypb "dispatch/courier-availability/proto"
	routingpb "dispatch/routing/proto"

	"github.com/XSAM/otelsql"
	_ "github.com/jackc/pgx/v5/stdlib"
	"go.opentelemetry.io/contrib/instrumentation/google.golang.org/grpc/otelgrpc"
	"go.opentelemetry.io/otel/attribute"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials/insecure"
)

type dependencies struct {
	routing      routingpb.RoutingClient
	availability availabilitypb.CourierAvailabilityClient
}

func dial(addr string, opts ...grpc.DialOption) (*grpc.ClientConn, error) {
	return grpc.NewClient(addr, append(opts,
		grpc.WithTransportCredentials(insecure.NewCredentials()),
		grpc.WithStatsHandler(otelgrpc.NewClientHandler()))...)
}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	shutdown, err := initTracing(ctx)
	if err != nil {
		log.Fatalf("tracing: %v", err)
	}

	dsn, err := url.Parse(os.Getenv("POSTGRES_URL"))
	if err != nil {
		log.Fatalf("postgres url: %v", err)
	}
	dsn.User = url.UserPassword(os.Getenv("POSTGRES_USER"), os.Getenv("POSTGRES_PASSWORD"))
	db, err := otelsql.Open("pgx", dsn.String(),
		otelsql.WithAttributes(attribute.String("db.system", "postgresql")))
	if err != nil {
		log.Fatalf("postgres: %v", err)
	}

	authConn, err := dial(os.Getenv("AUTH_ADDR"))
	if err != nil {
		log.Fatalf("auth client: %v", err)
	}
	tokens := &tokenSource{auth: authpb.NewAuthClient(authConn), secret: os.Getenv("AUTH_CLIENT_SECRET")}
	routingConn, err := dial(os.Getenv("ROUTING_ADDR"), grpc.WithUnaryInterceptor(tokens.interceptor))
	if err != nil {
		log.Fatalf("routing client: %v", err)
	}
	availabilityConn, err := dial(os.Getenv("COURIER_AVAILABILITY_ADDR"), grpc.WithUnaryInterceptor(tokens.interceptor))
	if err != nil {
		log.Fatalf("courier-availability client: %v", err)
	}
	deps := dependencies{
		routing:      routingpb.NewRoutingClient(routingConn),
		availability: availabilitypb.NewCourierAvailabilityClient(availabilityConn),
	}

	b, err := newBroker(os.Getenv("AMQP_URL"))
	if err != nil {
		log.Fatalf("broker: %v", err)
	}
	handlers := map[string]handler{
		acceptedKey:  assigner(db, b, deps),
		deliveredKey: closer(db),
		cancelledKey: closer(db),
	}
	if err := b.consume(handlers); err != nil {
		log.Fatalf("consume: %v", err)
	}

	mux := http.NewServeMux()
	mux.HandleFunc("/health", b.health)
	httpServer := &http.Server{Addr: ":8080", Handler: mux}

	serveErr := make(chan error, 1)
	go func() {
		log.Println("http listening on :8080")
		serveErr <- httpServer.ListenAndServe()
	}()

	select {
	case <-ctx.Done():
	case err := <-serveErr:
		log.Printf("serve: %v", err)
	}

	shutdownCtx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()

	if err := httpServer.Shutdown(shutdownCtx); err != nil {
		log.Printf("http shutdown: %v", err)
	}
	if err := b.close(); err != nil {
		log.Printf("broker close: %v", err)
	}
	if err := db.Close(); err != nil {
		log.Printf("postgres close: %v", err)
	}
	for _, conn := range []*grpc.ClientConn{routingConn, availabilityConn, authConn} {
		if err := conn.Close(); err != nil {
			log.Printf("grpc close: %v", err)
		}
	}
	if err := shutdown(shutdownCtx); err != nil {
		log.Printf("tracing shutdown: %v", err)
	}
}
