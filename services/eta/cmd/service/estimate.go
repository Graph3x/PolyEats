package main

import (
	"context"
	"time"

	pb "eta/proto"
	routingpb "eta/routing/proto"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
)

const (
	routingTimeout = 5 * time.Second
	handoverTime   = 2 * time.Minute
	timePerOrder   = 3 * time.Minute
)

type etaServer struct {
	pb.UnimplementedEtaServer
	routing routingpb.RoutingClient
	loads   *loadTracker
}

func (s *etaServer) Estimate(ctx context.Context, req *pb.EstimateRequest) (*pb.EstimateResponse, error) {
	if req.GetCourier() == nil {
		return nil, status.Error(codes.InvalidArgument, "courier is required")
	}
	courier := coordinates(req.GetCourier())
	pickup, err := location(req.GetPickup())
	if err != nil {
		return nil, err
	}
	dropoff, err := location(req.GetDropoff())
	if err != nil {
		return nil, err
	}

	if values := metadata.ValueFromIncomingContext(ctx, "authorization"); len(values) > 0 {
		ctx = metadata.AppendToOutgoingContext(ctx, "authorization", values[0])
	}

	now := time.Now()
	var arrival time.Time
	if req.GetPickedUp() {
		toDropoff, err := s.route(ctx, courier, dropoff)
		if err != nil {
			return nil, err
		}
		arrival = now.Add(toDropoff)
	} else {
		toPickup, err := s.route(ctx, courier, pickup)
		if err != nil {
			return nil, err
		}
		toDropoff, err := s.route(ctx, pickup, dropoff)
		if err != nil {
			return nil, err
		}
		departure := now.Add(toPickup)
		if ready := time.Unix(req.GetPickupAt(), 0); req.GetPickupAt() != 0 && ready.After(departure) {
			departure = ready
		}
		activeOrders := s.loads.activeOrders(req.GetPickup().GetOwner().GetId())
		if cooked := now.Add(time.Duration(activeOrders) * timePerOrder); cooked.After(departure) {
			departure = cooked
		}
		arrival = departure.Add(handoverTime + toDropoff)
	}

	return &pb.EstimateResponse{ArrivalAt: arrival.Unix(), DurationS: arrival.Sub(now).Seconds()}, nil
}

func (s *etaServer) route(ctx context.Context, origin, destination *routingpb.Location) (time.Duration, error) {
	ctx, cancel := context.WithTimeout(ctx, routingTimeout)
	defer cancel()

	resp, err := s.routing.Route(ctx, &routingpb.RouteRequest{Origin: origin, Destination: destination})
	if err != nil {
		return 0, err
	}
	return time.Duration(resp.GetDurationS() * float64(time.Second)), nil
}

func coordinates(c *pb.Coordinates) *routingpb.Location {
	return &routingpb.Location{Kind: &routingpb.Location_Coordinates{
		Coordinates: &routingpb.Coordinates{Lat: c.GetLat(), Lon: c.GetLon()},
	}}
}

func location(l *pb.Location) (*routingpb.Location, error) {
	switch kind := l.GetKind().(type) {
	case *pb.Location_Coordinates:
		return coordinates(kind.Coordinates), nil
	case *pb.Location_Owner:
		return &routingpb.Location{Kind: &routingpb.Location_Owner{
			Owner: &routingpb.Owner{Type: kind.Owner.GetType(), Id: kind.Owner.GetId()},
		}}, nil
	}
	return nil, status.Error(codes.InvalidArgument, "location is required")
}
