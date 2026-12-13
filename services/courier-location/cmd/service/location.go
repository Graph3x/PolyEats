package main

import (
	"context"
	"errors"
	"io"
	"log"
	"time"

	pb "courier-location/proto"

	"github.com/valkey-io/valkey-go"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/proto"
)

const (
	positionTTL = 5 * time.Minute
	couriersKey = "couriers"
)

type locationServer struct {
	pb.UnimplementedCourierLocationServer
	store  valkey.Client
	fanout *fanout
}

func positionKey(courierID string) string {
	return "position:" + courierID
}

func (s *locationServer) Report(stream pb.CourierLocation_ReportServer) error {
	ctx := stream.Context()
	c, _ := ctx.Value(claimsKey{}).(*claims)
	if c == nil || c.Subject == "" {
		return status.Error(codes.Unauthenticated, "token has no subject")
	}
	defer func() {
		remove := s.store.B().Zrem().Key(couriersKey).Member(c.Subject).Build()
		if err := s.store.Do(context.WithoutCancel(ctx), remove).Error(); err != nil {
			log.Printf("remove %s from %s: %v", c.Subject, couriersKey, err)
		}
	}()

	for {
		p, err := stream.Recv()
		if errors.Is(err, io.EOF) {
			return nil
		}
		if err != nil {
			return err
		}

		encoded, err := proto.Marshal(p)
		if err != nil {
			return status.Error(codes.Internal, "encode position")
		}
		set := s.store.B().Set().Key(positionKey(c.Subject)).Value(valkey.BinaryString(encoded)).Ex(positionTTL).Build()
		if err := s.store.Do(ctx, set).Error(); err != nil {
			return status.Error(codes.Unavailable, "store unavailable")
		}
		add := s.store.B().Geoadd().Key(couriersKey).LongitudeLatitudeMember().LongitudeLatitudeMember(p.GetLon(), p.GetLat(), c.Subject).Build()
		if err := s.store.Do(ctx, add).Error(); err != nil {
			return status.Error(codes.Unavailable, "store unavailable")
		}
		s.fanout.publish(c.Subject, p)

		if err := stream.Send(&pb.Ack{}); err != nil {
			return err
		}
	}
}

func (s *locationServer) Watch(req *pb.WatchRequest, stream pb.CourierLocation_WatchServer) error {
	courierID := req.GetCourierId()
	if courierID == "" {
		return status.Error(codes.InvalidArgument, "courier_id is required")
	}
	ctx := stream.Context()

	// Subscribing before the read means no position falls between the two.
	updates := s.fanout.subscribe(courierID)
	defer s.fanout.unsubscribe(courierID, updates)

	last, err := s.store.Do(ctx, s.store.B().Get().Key(positionKey(courierID)).Build()).AsBytes()
	switch {
	case valkey.IsValkeyNil(err):
	case err != nil:
		return status.Error(codes.Unavailable, "store unavailable")
	default:
		p := &pb.Position{}
		if err := proto.Unmarshal(last, p); err != nil {
			return status.Error(codes.Internal, "decode position")
		}
		if err := stream.Send(p); err != nil {
			return err
		}
	}

	for {
		select {
		case <-ctx.Done():
			return status.FromContextError(ctx.Err()).Err()
		case p := <-updates:
			if err := stream.Send(p); err != nil {
				return err
			}
		}
	}
}

func (s *locationServer) Nearby(ctx context.Context, req *pb.NearbyRequest) (*pb.NearbyResponse, error) {
	center := req.GetCenter()
	if center == nil || req.GetRadiusM() <= 0 {
		return nil, status.Error(codes.InvalidArgument, "center and a positive radius_m are required")
	}

	search := s.store.B().Geosearch().Key(couriersKey).Fromlonlat(center.GetLon(), center.GetLat()).Byradius(req.GetRadiusM()).M().Asc().Build()
	ids, err := s.store.Do(ctx, search).AsStrSlice()
	if err != nil {
		return nil, status.Error(codes.Unavailable, "store unavailable")
	}
	response := &pb.NearbyResponse{}
	if len(ids) == 0 {
		return response, nil
	}

	keys := make([]string, len(ids))
	for i, id := range ids {
		keys[i] = positionKey(id)
	}
	// A courier whose position expired is gone even if its Report stream never ended cleanly.
	positions, err := s.store.Do(ctx, s.store.B().Mget().Key(keys...).Build()).ToArray()
	if err != nil {
		return nil, status.Error(codes.Unavailable, "store unavailable")
	}
	for i, stored := range positions {
		encoded, err := stored.AsBytes()
		if valkey.IsValkeyNil(err) {
			continue
		}
		if err != nil {
			return nil, status.Error(codes.Unavailable, "store unavailable")
		}
		p := &pb.Position{}
		if err := proto.Unmarshal(encoded, p); err != nil {
			return nil, status.Error(codes.Internal, "decode position")
		}
		response.Couriers = append(response.Couriers, &pb.NearbyCourier{CourierId: ids[i], Position: p})
	}
	return response, nil
}
