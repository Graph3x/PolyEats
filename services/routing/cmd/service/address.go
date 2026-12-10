package main

import (
	"context"
	"encoding/json"
	"errors"
	"net"
	"net/http"
	"net/url"

	pb "routing/proto"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
)

type addressClient struct {
	url    string
	client *http.Client
}

func (a *addressClient) coordinates(ctx context.Context, owner *pb.Owner) (*pb.Coordinates, error) {
	query := url.Values{"ownerType": {owner.GetType()}, "ownerId": {owner.GetId()}}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, a.url+"/addresses?"+query.Encode(), nil)
	if err != nil {
		return nil, status.Error(codes.Internal, "address request failed")
	}
	if values := metadata.ValueFromIncomingContext(ctx, "authorization"); len(values) > 0 {
		req.Header.Set("Authorization", values[0])
	}

	resp, err := a.client.Do(req)
	var netErr net.Error
	if errors.As(err, &netErr) && netErr.Timeout() {
		return nil, status.Error(codes.DeadlineExceeded, "address timed out")
	}
	if err != nil {
		return nil, status.Error(codes.Unavailable, "address unavailable")
	}
	defer func() { _ = resp.Body.Close() }()

	if resp.StatusCode != http.StatusOK {
		return nil, status.Errorf(codes.Unavailable, "address status %d", resp.StatusCode)
	}

	var addresses []struct {
		Lat float64 `json:"lat"`
		Lon float64 `json:"lon"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&addresses); err != nil {
		return nil, status.Error(codes.Internal, "address response invalid")
	}
	if len(addresses) == 0 {
		return nil, status.Error(codes.NotFound, "address not found")
	}
	return &pb.Coordinates{Lat: addresses[0].Lat, Lon: addresses[0].Lon}, nil
}
