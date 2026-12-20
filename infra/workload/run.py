import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

from websockets.exceptions import ConnectionClosed, InvalidHandshake
from websockets.sync.client import connect

GATEWAY = "http://localhost:8004"
COURIER_GATEWAY = "ws://localhost:8005/couriers/ws"

CUSTOMER = {
    "email": f"customer-{uuid.uuid4().hex[:8]}@polyeats.test",
    "password": "customer",
}
customer_id = None

# Must be a row in geocoding's gazetteer, or the geocode call returns NOT_FOUND.
SEED_ADDRESS = {
    "ownerType": "user",
    "street": "Skolni",
    "buildingNumber": "2",
    "city": "Krecovice",
    "postalCode": "25756",
}

# Gazetteer points (Hlavni 7, Skolni 6, 4, 2); the restaurant and the customer share Skolni 2.
TO_RESTAURANT = [(49.7151, 14.4635), (49.7176, 14.4670)]
TO_CUSTOMER = [(49.7175, 14.4665), (49.7175, 14.4660)]

failures = []


def call(method, url, body=None, expect=200, token=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)

    try:
        with urllib.request.urlopen(request) as response:
            status, payload = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, payload = error.code, error.read()
    except urllib.error.URLError as error:
        status, payload = 0, str(error.reason).encode()

    print(
        f"  {method:6} {url:52} {status}{'' if status == expect else f' (want {expect})'}"
    )
    if status != expect:
        failures.append(f"{method} {url}")

    return json.loads(payload) if payload.startswith((b"{", b"[")) else None


def login():
    return call("POST", f"{GATEWAY}/auth/login", CUSTOMER)


def register():
    global customer_id
    created = call("POST", f"{GATEWAY}/account/accounts", CUSTOMER)
    customer_id = created["accountId"] if created else None


def address():
    tokens = login()
    if not tokens:
        return
    token = tokens["access_token"]

    addresses = f"{GATEWAY}/address/addresses"
    seed = SEED_ADDRESS | {"ownerId": customer_id}
    created = call("POST", addresses, seed, token=token)
    if not created:
        return
    created_id = created["id"]

    call("GET", f"{addresses}/{created_id}", token=token)
    call("GET", f"{addresses}?ownerType=user&ownerId={customer_id}", token=token)
    call(
        "PUT",
        f"{addresses}/{created_id}",
        seed | {"street": "Kostelni", "buildingNumber": "3"},
        token=token,
    )
    call("DELETE", f"{addresses}/{created_id}", token=token)

    call("GET", f"{addresses}/{created_id}", expect=404, token=token)
    call(
        "POST",
        addresses,
        seed | {"street": "Nowhere"},
        expect=422,
        token=token,
    )
    call(
        "POST",
        addresses,
        seed | {"ownerId": "acc-other"},
        expect=403,
        token=token,
    )


def user():
    tokens = login()
    if not tokens:
        return
    token = tokens["access_token"]

    users = f"{GATEWAY}/user/users"
    me = f"{users}/{customer_id}"
    profile = {"name": "Customer", "email": CUSTOMER["email"]}

    call("POST", users, profile, token=token)
    call("POST", users, profile, expect=409, token=token)
    call("GET", me, token=token)
    call("PUT", me, profile | {"name": "Renamed"}, token=token)
    call("PUT", f"{users}/acc-other", profile, expect=403, token=token)
    call("GET", f"{me}/addresses", token=token)
    call("DELETE", me, token=token)

    call("GET", me, expect=404, token=token)


def restaurant():
    tokens = login()
    if not tokens:
        return
    token = tokens["access_token"]

    restaurants = f"{GATEWAY}/restaurant/restaurants"
    mine = f"{restaurants}/{customer_id}"
    profile = {"name": "Bistro", "cuisine": "czech"}

    call("POST", restaurants, profile, token=token)
    call("GET", restaurants, token=token)
    call("GET", mine, token=token)
    call("PUT", mine, profile | {"name": "Renamed"}, token=token)
    call("GET", f"{mine}/addresses", token=token)
    call("DELETE", mine, token=token)


def menu():
    tokens = login()
    if not tokens:
        return
    token = tokens["access_token"]

    items = f"{GATEWAY}/menu/items"
    dish = {"restaurantId": customer_id, "name": "Svickova", "price": 18900}

    created = call("POST", items, dish, token=token)
    call("POST", items, dish | {"price": -1}, expect=400, token=token)
    call("POST", items, dish | {"restaurantId": "acc-other"}, expect=403, token=token)
    if created:
        mine = f"{items}/{created['id']}"
        call("GET", mine, token=token)
        call("PUT", mine, dish | {"available": False}, token=token)
        call("DELETE", mine, token=token)
        call("GET", mine, expect=404, token=token)

    call("GET", f"{items}?restaurantId={customer_id}", token=token)
    call("DELETE", f"{items}?restaurantId={customer_id}", token=token)

    leftover = call("POST", items, dish, token=token)
    call("DELETE", f"{GATEWAY}/restaurant/restaurants/{customer_id}", token=token)
    if leftover:
        call("GET", f"{items}/{leftover['id']}", expect=404, token=token)


def courier_profile():
    tokens = login()
    if not tokens:
        return
    token = tokens["access_token"]

    couriers = f"{GATEWAY}/courier-profile/couriers"
    mine = f"{couriers}/{customer_id}"
    profile = {"name": "Courier", "vehicle": "bike", "status": "offline"}

    call("POST", couriers, profile, token=token)
    call("POST", couriers, profile, expect=409, token=token)
    call("GET", mine, token=token)
    call("PUT", mine, profile | {"vehicle": "car"}, token=token)
    call("PUT", f"{mine}/status", {"status": "online"}, token=token)
    call("DELETE", mine, expect=204, token=token)


def review():
    tokens = login()
    if not tokens:
        return
    token = tokens["access_token"]

    users = f"{GATEWAY}/user/users"
    restaurants = f"{GATEWAY}/restaurant/restaurants"
    call("POST", users, {"name": "Reviewer", "email": CUSTOMER["email"]}, token=token)
    call("POST", restaurants, {"name": "Bistro", "cuisine": "czech"}, token=token)

    reviews = f"{GATEWAY}/review/reviews"
    draft = {"restaurantId": customer_id, "rating": 5, "text": "Great"}
    unknown = draft | {"restaurantId": "acc-other"}

    created = call("POST", reviews, draft, token=token)
    call("POST", reviews, unknown, expect=422, token=token)
    if created:
        mine = f"{reviews}/{created['id']}"
        call("GET", f"{reviews}?restaurantId={customer_id}", token=token)
        call("GET", mine, token=token)
        call("PUT", mine, {"rating": 4, "text": None}, token=token)
        call("DELETE", mine, expect=204, token=token)

    call("DELETE", f"{users}/{customer_id}", token=token)
    call("DELETE", f"{restaurants}/{customer_id}", token=token)


def cart():
    tokens = login()
    if not tokens:
        return
    token = tokens["access_token"]

    users = f"{GATEWAY}/user/users"
    restaurants = f"{GATEWAY}/restaurant/restaurants"
    addresses = f"{GATEWAY}/address/addresses"
    items = f"{GATEWAY}/menu/items"
    mine = f"{GATEWAY}/cart/carts/{customer_id}"
    dish = {"restaurantId": customer_id, "name": "Svickova", "price": 18900}

    call("POST", restaurants, {"name": "Bistro", "cuisine": "czech"}, token=token)
    located = SEED_ADDRESS | {"ownerType": "restaurant", "ownerId": customer_id}
    call("POST", addresses, located, token=token)
    available = call("POST", items, dish, token=token)
    sold_out = call("POST", items, dish | {"available": False}, token=token)
    if not available or not sold_out:
        return
    line = f"{mine}/items/{available['id']}"

    call("PUT", line, {"quantity": 2}, token=token)
    call("GET", mine, expect=422, token=token)

    call("POST", users, {"name": "Customer", "email": CUSTOMER["email"]}, token=token)
    call("POST", addresses, SEED_ADDRESS | {"ownerId": customer_id}, token=token)

    call("PUT", line, {"quantity": 0}, expect=400, token=token)
    unavailable = f"{mine}/items/{sold_out['id']}"
    call("PUT", unavailable, {"quantity": 1}, expect=409, token=token)
    call("PUT", f"{mine}/items/unknown", {"quantity": 1}, expect=422, token=token)
    call(
        "PUT",
        f"{GATEWAY}/cart/carts/acc-other/items/{available['id']}",
        {"quantity": 1},
        expect=403,
        token=token,
    )

    # 2 x 18900 with NEIGHBOUR20, the best of the four promotions that match.
    priced = call("GET", mine, token=token)
    if priced and priced["total"] != 30240:
        failures.append(f"GET {mine} total {priced['total']} (want 30240)")

    call("DELETE", line, token=token)
    call("DELETE", mine, token=token)
    call("GET", mine, token=token)

    call("DELETE", f"{users}/{customer_id}", token=token)
    call("DELETE", f"{restaurants}/{customer_id}", token=token)


def checkout(token, dish, quantity):
    item = call(
        "POST",
        f"{GATEWAY}/menu/items",
        dish | {"restaurantId": customer_id},
        token=token,
    )
    if not item:
        return None
    line = f"{GATEWAY}/cart/carts/{customer_id}/items/{item['id']}"
    call("PUT", line, {"quantity": quantity}, token=token)
    created = call("POST", f"{GATEWAY}/order/orders", expect=201, token=token)
    return created[0]["orderId"] if created else None


def await_entry(feed, key, order_id, token):
    for _ in range(20):
        for entry in call("GET", feed, token=token) or []:
            if entry["key"] == key and entry["order_id"] == order_id:
                return entry
        time.sleep(0.5)
    failures.append(f"{key} for {order_id} never reached the feed")
    return None


def await_status(order_id, status, token):
    tracking = f"{GATEWAY}/order-tracking/tracking/{order_id}"
    for _ in range(20):
        found = call("GET", tracking, token=token)
        if found and found["status"] == status:
            return found
        time.sleep(0.5)
    failures.append(f"{order_id} never reached {status} in tracking")
    return None


def await_location(order_id, building, token):
    tracking = f"{GATEWAY}/order-tracking/tracking/{order_id}"
    for _ in range(20):
        found = call("GET", tracking, token=token)
        location = found and found["courierLocation"]
        if location and location["buildingNumber"] == building:
            return True
        time.sleep(0.5)
    failures.append(f"{order_id} never showed the courier at {building}")
    return False


def drive(courier, route):
    for lat, lon in route:
        courier.send(json.dumps({"lat": lat, "lon": lon}))
        try:
            courier.recv(timeout=5)
        except (TimeoutError, ConnectionClosed) as error:
            print(f"  {'WS':6} {COURIER_GATEWAY:52} {error!r}")
            failures.append(f"courier position {lat},{lon} not acknowledged")
            return False
        print(f"  {'WS':6} {COURIER_GATEWAY:52} ack {lat},{lon}")
    return True


def await_cancelled(feed, order_id, reason, token):
    cancelled = await_entry(feed, "order.cancelled", order_id, token)
    if cancelled and cancelled.get("reason") != reason:
        failures.append(f"{order_id} cancelled as {cancelled.get('reason')}")


def report(order_id, fact, token, expect=202):
    events = f"{GATEWAY}/order-event-ingress/orders/{order_id}/events"
    call("POST", events, fact, expect=expect, token=token)


def fulfil(order_id, feed, token):
    pickup_at = datetime.now(timezone.utc).isoformat()
    steps = [
        ({"type": "accepted", "pickupAt": pickup_at}, ["order.accepted"], None),
        ({"type": "ready"}, ["order.ready", "courier.assigned"], (TO_RESTAURANT, "6")),
        ({"type": "picked_up"}, ["order.picked_up"], (TO_CUSTOMER, "2")),
        ({"type": "delivered"}, ["order.delivered"], None),
    ]
    authorization = {"Authorization": f"Bearer {token}"}
    try:
        courier = connect(
            COURIER_GATEWAY, additional_headers=authorization, open_timeout=5
        )
    except (OSError, InvalidHandshake) as error:
        print(f"  {'WS':6} {COURIER_GATEWAY:52} {error!r}")
        failures.append("courier could not connect")
        return
    print(f"  {'WS':6} {COURIER_GATEWAY:52} connected")

    with courier:
        # Dispatch only finds a courier who has reported a position near the restaurant.
        if not drive(courier, TO_RESTAURANT[:1]):
            return
        for fact, keys, leg in steps:
            report(order_id, fact, token)
            if not all(await_entry(feed, key, order_id, token) for key in keys):
                return
            if not await_status(order_id, fact["type"], token):
                return
            if leg:
                route, building = leg
                if not drive(courier, route):
                    return
                if not await_location(order_id, building, token):
                    return


def order():
    tokens = login()
    if not tokens:
        return
    token = tokens["access_token"]

    users = f"{GATEWAY}/user/users"
    restaurants = f"{GATEWAY}/restaurant/restaurants"
    addresses = f"{GATEWAY}/address/addresses"
    couriers = f"{GATEWAY}/courier-profile/couriers"
    feeds = f"{GATEWAY}/notification-feed/feeds"
    feed = f"{feeds}/{customer_id}"

    call("POST", users, {"name": "Customer", "email": CUSTOMER["email"]}, token=token)
    call("POST", addresses, SEED_ADDRESS | {"ownerId": customer_id}, token=token)
    call("POST", restaurants, {"name": "Bistro", "cuisine": "czech"}, token=token)
    located = SEED_ADDRESS | {"ownerType": "restaurant", "ownerId": customer_id}
    call("POST", addresses, located, token=token)
    courier = {"name": "Courier", "vehicle": "bike", "status": "online"}
    call("POST", couriers, courier, token=token)
    call("PUT", f"{feed}/email", expect=204, token=token)
    call("GET", f"{feeds}/acc-other", expect=403, token=token)

    # 2 x 18900 with NEIGHBOUR20 totals 30240, which the PSP stub authorizes.
    placed = checkout(token, {"name": "Svickova", "price": 18900}, 2)
    if placed:
        call("GET", f"{GATEWAY}/order/orders/{placed}", token=token)
        report(placed, {"type": "cooked"}, token, expect=400)
        report(placed, {"type": "accepted"}, token, expect=400)
        if await_entry(feed, "order.placed", placed, token) and await_status(
            placed, "placed", token
        ):
            fulfil(placed, feed, token)
        call("GET", f"{GATEWAY}/capacity/restaurants/{customer_id}/load", token=token)

    # 1001 with NEIGHBOUR20 totals 801; the PSP stub declines totals ending in 1.
    declined = checkout(token, {"name": "Kulajda", "price": 1001}, 1)
    if declined:
        await_cancelled(feed, declined, "declined", token)

    rejected = checkout(token, {"name": "Gulas", "price": 15900}, 1)
    if rejected and await_entry(feed, "order.placed", rejected, token):
        report(rejected, {"type": "rejected"}, token)
        await_cancelled(feed, rejected, "rejected", token)

    # TASTING100 makes the order free, so order-state skips payment and the refund.
    tasting = {"name": "Bistro", "cuisine": "tasting"}
    call("PUT", f"{restaurants}/{customer_id}", tasting, token=token)
    free = checkout(token, {"name": "Degustace", "price": 9900}, 1)
    if free and await_entry(feed, "order.placed", free, token):
        report(free, {"type": "rejected"}, token)
        await_cancelled(feed, free, "rejected", token)

    call("DELETE", f"{users}/{customer_id}", token=token)
    call("DELETE", f"{restaurants}/{customer_id}", token=token)
    call("DELETE", f"{couriers}/{customer_id}", expect=204, token=token)


def gateway():
    call("GET", f"{GATEWAY}/health")

    call("POST", f"{GATEWAY}/auth/login", CUSTOMER | {"password": "wrong"}, expect=401)
    tokens = login()
    if not tokens:
        return
    tokens = call(
        "POST", f"{GATEWAY}/auth/refresh", {"refresh_token": tokens["refresh_token"]}
    )
    if not tokens:
        return

    call("GET", f"{GATEWAY}/order-tracking/tracking/1", expect=401)
    call(
        "GET",
        f"{GATEWAY}/order-tracking/tracking/1",
        expect=404,
        token=tokens["access_token"],
    )

    call("POST", f"{GATEWAY}/auth/logout", {"refresh_token": tokens["refresh_token"]})
    call(
        "POST",
        f"{GATEWAY}/auth/refresh",
        {"refresh_token": tokens["refresh_token"]},
        expect=401,
    )


def account():
    accounts = f"{GATEWAY}/account/accounts"
    me = f"{accounts}/{customer_id}"

    call("POST", accounts, CUSTOMER, expect=409)
    tokens = login()
    if not tokens:
        return
    call("GET", me, token=tokens["access_token"])

    CUSTOMER["password"] = "changed"
    call(
        "PUT",
        f"{me}/password",
        {"password": "changed"},
        token=tokens["access_token"],
    )
    tokens = login()
    if not tokens:
        return

    call("DELETE", me, token=tokens["access_token"])
    call(
        "POST",
        f"{GATEWAY}/auth/refresh",
        {"refresh_token": tokens["refresh_token"]},
        expect=401,
    )


SERVICES = [
    address,
    user,
    restaurant,
    menu,
    courier_profile,
    review,
    cart,
    order,
    gateway,
    account,
]


def main():
    print("register")
    register()

    for service in SERVICES:
        print(service.__name__)
        service()

    if failures:
        print(f"\n{len(failures)} failed")
        sys.exit(1)
    print("\nall ok")


if __name__ == "__main__":
    main()
