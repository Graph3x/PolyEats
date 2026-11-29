package com.polyeats.order;

import com.fasterxml.jackson.annotation.JsonIgnore;

import io.quarkus.hibernate.orm.panache.PanacheEntityBase;

import jakarta.persistence.CollectionTable;
import jakarta.persistence.Column;
import jakarta.persistence.ElementCollection;
import jakarta.persistence.Embeddable;
import jakarta.persistence.Entity;
import jakarta.persistence.FetchType;
import jakarta.persistence.Id;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.Table;

import java.util.ArrayList;
import java.util.List;

@Entity
@Table(name = "orders")
public class Order extends PanacheEntityBase {

    @Embeddable
    public static class Line {

        @Column(name = "item_id")
        public String itemId;

        public String name;

        @Column(name = "unit_price")
        public long unitPrice;

        public int quantity;

        @Column(name = "line_total")
        public long lineTotal;
    }

    @Id
    @Column(name = "order_id")
    public String orderId;

    @Column(name = "account_id")
    public String accountId;

    @Column(name = "restaurant_id")
    public String restaurantId;

    public long total;

    @JsonIgnore
    @Column(name = "saga_started")
    public boolean sagaStarted;

    @ElementCollection(fetch = FetchType.EAGER)
    @CollectionTable(name = "order_lines", joinColumns = @JoinColumn(name = "order_id"))
    public List<Line> lines = new ArrayList<>();
}
