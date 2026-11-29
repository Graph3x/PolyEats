package com.polyeats.orderstate;

import io.quarkus.hibernate.orm.panache.PanacheEntityBase;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.Id;
import jakarta.persistence.Table;

@Entity
@Table(name = "orders")
public class Order extends PanacheEntityBase {

    public enum Status {
        PENDING_PAYMENT,
        AWAITING_RESTAURANT,
        IN_PROGRESS,
        PICKED_UP,
        DELIVERED,
        REFUNDING,
        CANCELLED
    }

    @Id
    @Column(name = "order_id")
    public String orderId;

    @Column(name = "account_id")
    public String accountId;

    @Column(name = "restaurant_id")
    public String restaurantId;

    public Long amount;

    @Enumerated(EnumType.STRING)
    public Status status;

    public boolean ready;

    @Column(name = "courier_id")
    public String courierId;
}
