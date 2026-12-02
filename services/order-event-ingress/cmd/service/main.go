package main

import (
	"context"
	"log"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	shutdown, err := initTracing(ctx)
	if err != nil {
		log.Fatalf("tracing: %v", err)
	}

	b, err := newBroker(os.Getenv("AMQP_URL"))
	if err != nil {
		log.Fatalf("broker: %v", err)
	}
	auth := newVerifier(os.Getenv("JWKS_URL"))

	mux := http.NewServeMux()
	mux.HandleFunc("/health", b.health)
	mux.Handle("POST /orders/{order_id}/events", auth.middleware(eventsHandler(b)))
	httpServer := &http.Server{Addr: ":8080", Handler: otelhttp.NewHandler(mux, "order-event-ingress")}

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
	if err := shutdown(shutdownCtx); err != nil {
		log.Printf("tracing shutdown: %v", err)
	}
}
