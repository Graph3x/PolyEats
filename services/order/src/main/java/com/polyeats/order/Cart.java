package com.polyeats.order;

import java.util.List;

public record Cart(List<Group> restaurants) {

    public record Group(String restaurantId, List<Line> lines, long total) {}

    public record Line(
            String itemId,
            String name,
            Long unitPrice,
            int quantity,
            long lineTotal,
            boolean available) {}
}
