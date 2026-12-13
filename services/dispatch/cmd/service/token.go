package main

import (
	"context"
	"sync"
	"time"

	authpb "dispatch/auth/proto"

	"google.golang.org/grpc"
	"google.golang.org/grpc/metadata"
)

const (
	clientID           = "dispatch"
	tokenRefreshMargin = 30 * time.Second
)

type tokenSource struct {
	auth   authpb.AuthClient
	secret string

	mu      sync.Mutex
	token   string
	renewAt time.Time
}

func (t *tokenSource) get(ctx context.Context) (string, error) {
	t.mu.Lock()
	defer t.mu.Unlock()
	if t.token != "" && time.Now().Before(t.renewAt) {
		return t.token, nil
	}
	resp, err := t.auth.ServiceToken(ctx, &authpb.ServiceTokenRequest{ClientId: clientID, ClientSecret: t.secret})
	if err != nil {
		return "", err
	}
	t.token = resp.GetAccessToken()
	t.renewAt = time.Now().Add(time.Duration(resp.GetExpiresIn())*time.Second - tokenRefreshMargin)
	return t.token, nil
}

func (t *tokenSource) interceptor(ctx context.Context, method string, req, reply any, cc *grpc.ClientConn, invoker grpc.UnaryInvoker, opts ...grpc.CallOption) error {
	token, err := t.get(ctx)
	if err != nil {
		return err
	}
	return invoker(metadata.AppendToOutgoingContext(ctx, "authorization", "Bearer "+token), method, req, reply, cc, opts...)
}
