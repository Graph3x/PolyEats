package main

import (
	"sync"

	pb "courier-location/proto"
)

const watcherBuffer = 8

type fanout struct {
	mu       sync.Mutex
	watchers map[string]map[chan *pb.Position]struct{}
}

func newFanout() *fanout {
	return &fanout{watchers: map[string]map[chan *pb.Position]struct{}{}}
}

func (f *fanout) subscribe(courierID string) chan *pb.Position {
	ch := make(chan *pb.Position, watcherBuffer)
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.watchers[courierID] == nil {
		f.watchers[courierID] = map[chan *pb.Position]struct{}{}
	}
	f.watchers[courierID][ch] = struct{}{}
	return ch
}

func (f *fanout) unsubscribe(courierID string, ch chan *pb.Position) {
	f.mu.Lock()
	defer f.mu.Unlock()
	delete(f.watchers[courierID], ch)
	if len(f.watchers[courierID]) == 0 {
		delete(f.watchers, courierID)
	}
}

func (f *fanout) publish(courierID string, p *pb.Position) {
	f.mu.Lock()
	defer f.mu.Unlock()
	for ch := range f.watchers[courierID] {
		select {
		case ch <- p:
		default:
		}
	}
}
