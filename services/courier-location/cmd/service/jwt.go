package main

import (
	"context"
	"crypto/rsa"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"math/big"
	"net/http"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/golang-jwt/jwt/v5"
	"go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
)

const (
	jwtIssuer       = "auth"
	jwksCacheTTL    = time.Hour
	jwksRefetchWait = 10 * time.Second
	jwksStaleGrace  = 5 * time.Minute
)

var (
	errMissingToken    = errors.New("missing bearer token")
	errUnknownKid      = errors.New("unknown kid")
	errJWKSUnavailable = errors.New("jwks unavailable")
)

type claims struct {
	Role string `json:"role"`
	jwt.RegisteredClaims
}

type keySet struct {
	keys      map[string]*rsa.PublicKey
	fetchedAt time.Time
}

type verifier struct {
	jwksURL string
	client  *http.Client
	set     atomic.Pointer[keySet]

	mu          sync.Mutex
	attemptedAt time.Time
	fetchErr    error
}

func newVerifier(jwksURL string) *verifier {
	v := &verifier{
		jwksURL: jwksURL,
		client: &http.Client{
			Timeout:   5 * time.Second,
			Transport: otelhttp.NewTransport(http.DefaultTransport),
		},
	}
	v.set.Store(&keySet{})
	return v
}

type claimsKey struct{}

type verifiedStream struct {
	grpc.ServerStream
	ctx context.Context
}

func (s *verifiedStream) Context() context.Context {
	return s.ctx
}

func (v *verifier) unaryInterceptor(ctx context.Context, req any, _ *grpc.UnaryServerInfo, handler grpc.UnaryHandler) (any, error) {
	ctx, err := v.authenticate(ctx)
	if err != nil {
		return nil, err
	}
	return handler(ctx, req)
}

func (v *verifier) streamInterceptor(srv any, ss grpc.ServerStream, _ *grpc.StreamServerInfo, handler grpc.StreamHandler) error {
	ctx, err := v.authenticate(ss.Context())
	if err != nil {
		return err
	}
	return handler(srv, &verifiedStream{ServerStream: ss, ctx: ctx})
}

func (v *verifier) authenticate(ctx context.Context) (context.Context, error) {
	var authorization string
	if values := metadata.ValueFromIncomingContext(ctx, "authorization"); len(values) > 0 {
		authorization = values[0]
	}
	c, err := v.verify(ctx, authorization)
	if errors.Is(err, errJWKSUnavailable) {
		return nil, status.Error(codes.Unavailable, "jwks unavailable")
	}
	if err != nil {
		return nil, status.Error(codes.Unauthenticated, "invalid token")
	}
	return context.WithValue(ctx, claimsKey{}, c), nil
}

func (v *verifier) verify(ctx context.Context, authorization string) (*claims, error) {
	raw, ok := strings.CutPrefix(authorization, "Bearer ")
	if !ok {
		return nil, errMissingToken
	}
	c := &claims{}
	_, err := jwt.ParseWithClaims(raw, c, func(t *jwt.Token) (any, error) {
		kid, _ := t.Header["kid"].(string)
		return v.key(ctx, kid)
	}, jwt.WithValidMethods([]string{"RS256"}), jwt.WithIssuer(jwtIssuer), jwt.WithExpirationRequired())
	return c, err
}

// A stale key is still served for jwksStaleGrace past the TTL when a refetch fails, so a short auth outage does not reject valid tokens.
func (v *verifier) key(ctx context.Context, kid string) (*rsa.PublicKey, error) {
	set := v.set.Load()
	key, known := set.keys[kid]
	if known && time.Since(set.fetchedAt) < jwksCacheTTL {
		return key, nil
	}

	v.mu.Lock()
	defer v.mu.Unlock()

	set = v.set.Load()
	key, known = set.keys[kid]
	if known && time.Since(set.fetchedAt) < jwksCacheTTL {
		return key, nil
	}
	if time.Since(v.attemptedAt) >= jwksRefetchWait {
		v.attemptedAt = time.Now()
		keys, err := v.fetch(ctx)
		v.fetchErr = err
		if err == nil {
			set = &keySet{keys: keys, fetchedAt: time.Now()}
			v.set.Store(set)
			key, known = keys[kid]
		}
	}
	if known && time.Since(set.fetchedAt) < jwksCacheTTL+jwksStaleGrace {
		return key, nil
	}
	if v.fetchErr != nil {
		return nil, fmt.Errorf("%w: %v", errJWKSUnavailable, v.fetchErr)
	}
	return nil, errUnknownKid
}

func (v *verifier) fetch(ctx context.Context) (map[string]*rsa.PublicKey, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, v.jwksURL, nil)
	if err != nil {
		return nil, err
	}
	resp, err := v.client.Do(req)
	if err != nil {
		return nil, err
	}
	defer func() { _ = resp.Body.Close() }()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("jwks status %d", resp.StatusCode)
	}

	var set struct {
		Keys []struct {
			Kty string `json:"kty"`
			Kid string `json:"kid"`
			N   string `json:"n"`
			E   string `json:"e"`
		} `json:"keys"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&set); err != nil {
		return nil, err
	}

	keys := make(map[string]*rsa.PublicKey, len(set.Keys))
	for _, k := range set.Keys {
		if k.Kty != "RSA" {
			continue
		}
		n, errN := base64.RawURLEncoding.DecodeString(k.N)
		e, errE := base64.RawURLEncoding.DecodeString(k.E)
		if errN != nil || errE != nil {
			continue
		}
		keys[k.Kid] = &rsa.PublicKey{N: new(big.Int).SetBytes(n), E: int(new(big.Int).SetBytes(e).Int64())}
	}
	return keys, nil
}
