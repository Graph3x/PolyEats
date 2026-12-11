package main

import (
	"errors"
	"io"
	"time"

	pb "courier-location/proto"

	"github.com/valkey-io/valkey-go"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/proto"
)

const positionTTL = 5 * time.Minute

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
