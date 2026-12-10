package main

import (
	"context"
	"database/sql"

	pb "routing/proto"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

type routingServer struct {
	pb.UnimplementedRoutingServer
	db      *sql.DB
	address *addressClient
}

type segment struct {
	to       int64
	length   float64
	duration float64
}

func (s *routingServer) Route(ctx context.Context, req *pb.RouteRequest) (*pb.RouteResponse, error) {
	from, err := s.snap(ctx, req.GetOrigin())
	if err != nil {
		return nil, err
	}
	to, err := s.snap(ctx, req.GetDestination())
	if err != nil {
		return nil, err
	}

	graph, err := s.graph(ctx)
	if err != nil {
		return nil, status.Error(codes.Internal, "lookup failed")
	}

	distance, duration, ok := fastest(graph, from, to)
	if !ok {
		return nil, status.Error(codes.NotFound, "no route")
	}
	return &pb.RouteResponse{DistanceM: distance, DurationS: duration}, nil
}

func (s *routingServer) snap(ctx context.Context, location *pb.Location) (int64, error) {
	var coordinates *pb.Coordinates
	switch kind := location.GetKind().(type) {
	case *pb.Location_Coordinates:
		coordinates = kind.Coordinates
	case *pb.Location_AddressId:
		resolved, err := s.address.coordinates(ctx, kind.AddressId)
		if err != nil {
			return 0, err
		}
		coordinates = resolved
	default:
		return 0, status.Error(codes.InvalidArgument, "location is required")
	}

	var id int64
	err := s.db.QueryRowContext(ctx,
		"SELECT id FROM nodes ORDER BY (lat - ?) * (lat - ?) + (lon - ?) * (lon - ?) LIMIT 1",
		coordinates.GetLat(), coordinates.GetLat(), coordinates.GetLon(), coordinates.GetLon(),
	).Scan(&id)
	if err != nil {
		return 0, status.Error(codes.Internal, "lookup failed")
	}
	return id, nil
}

func (s *routingServer) graph(ctx context.Context) (map[int64][]segment, error) {
	rows, err := s.db.QueryContext(ctx, "SELECT from_node, to_node, length_m, speed_kmh FROM segments")
	if err != nil {
		return nil, err
	}
	defer func() { _ = rows.Close() }()

	graph := map[int64][]segment{}
	for rows.Next() {
		var from, to int64
		var length, speed float64
		if err := rows.Scan(&from, &to, &length, &speed); err != nil {
			return nil, err
		}
		duration := length / (speed / 3.6)
		graph[from] = append(graph[from], segment{to: to, length: length, duration: duration})
		graph[to] = append(graph[to], segment{to: from, length: length, duration: duration})
	}
	return graph, rows.Err()
}

func fastest(graph map[int64][]segment, from, to int64) (float64, float64, bool) {
	type best struct{ distance, duration float64 }
	known := map[int64]best{from: {}}
	settled := map[int64]bool{}

	for {
		var current int64
		found := false
		for node, b := range known {
			if settled[node] {
				continue
			}
			c := known[current]
			if !found || b.duration < c.duration || (b.duration == c.duration && node < current) {
				current, found = node, true
			}
		}
		if !found {
			return 0, 0, false
		}
		if current == to {
			return known[to].distance, known[to].duration, true
		}
		settled[current] = true

		for _, next := range graph[current] {
			candidate := best{known[current].distance + next.length, known[current].duration + next.duration}
			if b, seen := known[next.to]; !seen || candidate.duration < b.duration {
				known[next.to] = candidate
			}
		}
	}
}
