import os
from dataclasses import dataclass

import grpc
import jwt
from jwt.exceptions import PyJWKClientConnectionError, PyJWTError

JWT_ISSUER = "auth"

jwks = jwt.PyJWKClient(
    os.environ["JWKS_URL"], lifespan=3600, cooldown_duration=10, timeout=5
)


@dataclass(frozen=True)
class Caller:
    subject: str
    token: str


def verify(context: grpc.ServicerContext) -> Caller:
    authorization = dict(context.invocation_metadata()).get("authorization", "")
    if not authorization.startswith("Bearer "):
        context.abort(grpc.StatusCode.UNAUTHENTICATED, "missing bearer token")
    token = authorization.removeprefix("Bearer ")
    try:
        key = jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=JWT_ISSUER,
            options={"require": ["exp", "sub"]},
        )
    except PyJWKClientConnectionError:
        context.abort(grpc.StatusCode.UNAVAILABLE, "jwks unavailable")
    except PyJWTError:
        context.abort(grpc.StatusCode.UNAUTHENTICATED, "invalid token")
    return Caller(claims["sub"], token)
