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

	"github.com/XSAM/otelsql"
	_ "github.com/jackc/pgx/v5/stdlib"
	"go.opentelemetry.io/otel/attribute"
)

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

	b, err := newBroker(os.Getenv("AMQP_URL"))
	if err != nil {
		log.Fatalf("broker: %v", err)
	}
	if err := b.consume(assigner(db, b)); err != nil {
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
	if err := shutdown(shutdownCtx); err != nil {
		log.Printf("tracing shutdown: %v", err)
	}
}
