package com.polyeats.restaurant;

import org.springframework.boot.restclient.RestTemplateBuilder;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestTemplate;

import java.time.Duration;

@Component
class OrderStateClient {

    private final RestTemplate rest;

    OrderStateClient(RestTemplateBuilder builder) {
        this.rest =
                builder.connectTimeout(Duration.ofSeconds(2))
                        .readTimeout(Duration.ofSeconds(5))
                        .additionalInterceptors((request, body, execution) -> {
                            if (SecurityContextHolder.getContext().getAuthentication()
                                    instanceof JwtAuthenticationToken jwt) {
                                request.getHeaders().setBearerAuth(jwt.getToken().getTokenValue());
                            }
                            return execution.execute(request, body);
                        })
                        .build();
    }

    boolean hasOpenOrders(String restaurantId) {
        String count =
                rest.getForObject(
                        "http://order-state:8080/orders/open?restaurantId={id}",
                        String.class,
                        restaurantId);
        return Long.parseLong(count) > 0;
    }
}
