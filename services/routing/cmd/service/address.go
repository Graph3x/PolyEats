package main

import (
	"context"
	"encoding/json"
	"errors"
	"net"
	"net/http"
	"strconv"

	pb "routing/proto"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
)

type addressClient struct {
	url    string
	client *http.Client
}

func (a *addressClient) coordinates(ctx context.Context, id int64) (*pb.Coordinates, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, a.url+"/addresses/"+strconv.FormatInt(id, 10), nil)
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

	switch resp.StatusCode {
	case http.StatusOK:
	case http.StatusNotFound:
		return nil, status.Error(codes.NotFound, "address not found")
	default:
		return nil, status.Errorf(codes.Unavailable, "address status %d", resp.StatusCode)
	}

	var address struct {
		Lat float64 `json:"lat"`
		Lon float64 `json:"lon"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&address); err != nil {
		return nil, status.Error(codes.Internal, "address response invalid")
	}
	return &pb.Coordinates{Lat: address.Lat, Lon: address.Lon}, nil
}
