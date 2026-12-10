from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class Coordinates(_message.Message):
    __slots__ = ("lat", "lon")
    LAT_FIELD_NUMBER: _ClassVar[int]
    LON_FIELD_NUMBER: _ClassVar[int]
    lat: float
    lon: float
    def __init__(self, lat: _Optional[float] = ..., lon: _Optional[float] = ...) -> None: ...

class Owner(_message.Message):
    __slots__ = ("type", "id")
    TYPE_FIELD_NUMBER: _ClassVar[int]
    ID_FIELD_NUMBER: _ClassVar[int]
    type: str
    id: str
    def __init__(self, type: _Optional[str] = ..., id: _Optional[str] = ...) -> None: ...

class Location(_message.Message):
    __slots__ = ("coordinates", "owner")
    COORDINATES_FIELD_NUMBER: _ClassVar[int]
    OWNER_FIELD_NUMBER: _ClassVar[int]
    coordinates: Coordinates
    owner: Owner
    def __init__(self, coordinates: _Optional[_Union[Coordinates, _Mapping]] = ..., owner: _Optional[_Union[Owner, _Mapping]] = ...) -> None: ...

class EstimateRequest(_message.Message):
    __slots__ = ("courier", "pickup", "dropoff", "picked_up", "pickup_at")
    COURIER_FIELD_NUMBER: _ClassVar[int]
    PICKUP_FIELD_NUMBER: _ClassVar[int]
    DROPOFF_FIELD_NUMBER: _ClassVar[int]
    PICKED_UP_FIELD_NUMBER: _ClassVar[int]
    PICKUP_AT_FIELD_NUMBER: _ClassVar[int]
    courier: Coordinates
    pickup: Location
    dropoff: Location
    picked_up: bool
    pickup_at: int
    def __init__(self, courier: _Optional[_Union[Coordinates, _Mapping]] = ..., pickup: _Optional[_Union[Location, _Mapping]] = ..., dropoff: _Optional[_Union[Location, _Mapping]] = ..., picked_up: _Optional[bool] = ..., pickup_at: _Optional[int] = ...) -> None: ...

class EstimateResponse(_message.Message):
    __slots__ = ("arrival_at", "duration_s")
    ARRIVAL_AT_FIELD_NUMBER: _ClassVar[int]
    DURATION_S_FIELD_NUMBER: _ClassVar[int]
    arrival_at: int
    duration_s: float
    def __init__(self, arrival_at: _Optional[int] = ..., duration_s: _Optional[float] = ...) -> None: ...
