from datetime import datetime, timedelta, timezone
from os import getenv
from uuid import UUID
import jwt
from fastapi import HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from .domain import Role, User

def issue_test_token(user: User, *, secret: str | None = None) -> str:
    configured_secret = secret or getenv("JWT_DEV_SECRET")
    if not configured_secret:
        raise RuntimeError("issue_test_token requires an explicit secret")
    return jwt.encode({"sub": str(user.id), "org_id": str(user.organization_id), "role": user.role.value, "name": user.name, "email": user.email, "exp": datetime.now(timezone.utc) + timedelta(minutes=15)}, configured_secret, algorithm="HS256")

def user_from_token(credentials: HTTPAuthorizationCredentials, *, secret: str | None = None) -> User:
    token = credentials.credentials
    try:
        jwks_url = getenv("OIDC_JWKS_URL")
        if jwks_url:
            signing_key = jwt.PyJWKClient(jwks_url).get_signing_key_from_jwt(token).key
            claims = jwt.decode(token, signing_key, algorithms=["RS256", "RS384", "RS512"], issuer=getenv("OIDC_ISSUER") or None, audience=getenv("OIDC_AUDIENCE") or None, options={"require": ["sub", "org_id", "role", "exp"]})
        else:
            configured_secret = secret or getenv("JWT_SECRET")
            if not configured_secret:
                raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="JWT authentication is not configured")
            signing_key = configured_secret
            claims = jwt.decode(token, signing_key, algorithms=["HS256"], options={"require": ["sub", "org_id", "role", "exp"]})
        raw_role = claims.get("role")
        if isinstance(raw_role, str):
            role = raw_role
        elif isinstance(raw_role, list) and raw_role and isinstance(raw_role[0], str):
            role = raw_role[0]
        else:
            raise ValueError("invalid role claim")
        return User(id=UUID(claims["sub"]), organization_id=UUID(claims["org_id"]), name=claims.get("name", "HomeOps user"), email=claims.get("email", ""), role=Role(role))
    except (jwt.PyJWTError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid access token", headers={"WWW-Authenticate":"Bearer"}) from exc
