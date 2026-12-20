package com.polyeats.capacity;

import io.quarkus.hibernate.orm.panache.PanacheEntityBase;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;

@Entity
@Table(name = "orders")
public class Order extends PanacheEntityBase {

    @Id
    @Column(name = "order_id")
    public String orderId;

    @Column(name = "restaurant_id")
    public String restaurantId;

    public boolean ready;

    public boolean assigned;

    public static long countActive(String restaurantId) {
        return count("restaurantId = ?1 and ready = false", restaurantId);
    }

    public static long countWaiting(String restaurantId) {
        return count("restaurantId = ?1 and assigned = false", restaurantId);
    }
}
