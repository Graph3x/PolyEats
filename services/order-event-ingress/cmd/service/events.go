package main

import (
	"encoding/json"
	"log"
	"net/http"
	"time"
)

var factTypes = map[string]bool{
	"accepted":  true,
	"rejected":  true,
	"ready":     true,
	"picked_up": true,
	"delivered": true,
}

type fact struct {
	Type     string     `json:"type"`
	PickupAt *time.Time `json:"pickupAt"`
}

type externalEvent struct {
	OrderID  string     `json:"order_id"`
	PickupAt *time.Time `json:"pickup_at,omitempty"`
	At       time.Time  `json:"at"`
}

func eventsHandler(b *broker) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		var f fact
		err := json.NewDecoder(r.Body).Decode(&f)
		if err != nil || !factTypes[f.Type] || (f.Type == "accepted" && f.PickupAt == nil) {
			http.Error(w, http.StatusText(http.StatusBadRequest), http.StatusBadRequest)
			return
		}

		event := externalEvent{OrderID: r.PathValue("order_id"), PickupAt: f.PickupAt, At: time.Now().UTC()}
		body, err := json.Marshal(event)
		if err == nil {
			err = b.publish(r.Context(), "order.external."+f.Type, body)
		}
		if err != nil {
			log.Printf("publish %s: %v", f.Type, err)
			http.Error(w, http.StatusText(http.StatusServiceUnavailable), http.StatusServiceUnavailable)
			return
		}
		w.WriteHeader(http.StatusAccepted)
	}
}
