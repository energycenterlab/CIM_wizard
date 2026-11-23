import time
import httpx
import jwt
from typing import Optional, Dict, Any
from fastapi import FastAPI, Depends, HTTPException, Body
from fastapi.security import OAuth2PasswordRequestForm, HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel


# Config
ACTINIA_BASE_URL = "http://localhost:8088/api/v3"
JWT_SECRET = "c4f9a8e3548b8a1a6622bc6fde3e4fcd9c8b1d6f9b1e4a23c5d4f7e6a8b9c0d2"
JWT_ALG = "HS256"
ACCESS_TTL = 900  # 15 minutes
REFRESH_TTL = 604800  # 7 days


# Models
class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int

class UserClaims(BaseModel):
    sub: str
    roles: list[str]

class RefreshTokenRequest(BaseModel):
    refresh_token: str


# App
app = FastAPI()


# Helpers
async def authenticate_user(username: str, password: str) -> bool:
    """
    Authenticates the user against the API.

    Args:
        username (str): The username for authentication.
        password (str): The password for authentication.

    Returns:
        bool: True if authentication is successful.
    
    Raises:
        HTTPException: If authentication fails or there's an API error.
    """
    print("Attempting to authenticate...")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            # Use a user-level endpoint to check for authentication
            response = await client.get(
                f'{ACTINIA_BASE_URL}/api_log/{username}',
                auth=(username, password)
            )
            # This will raise an exception for 4xx or 5xx status codes
            response.raise_for_status()
            return True
            
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 401:
            raise HTTPException(status_code=401, detail="Invalid credentials")
        else:
            raise HTTPException(status_code=502, detail=f"Actinia server error during auth check: {e.response.status_code}")
    except httpx.RequestError as e:
        raise HTTPException(status_code=503, detail=f"Failed to connect to Actinia during auth check: {e}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred during auth check: {e}")

async def get_user_role(username: str, password: str) -> str:
    """
    Infers the user's role after they have been authenticated.

    Args:
        username (str): The username for authentication.
        password (str): The password for authentication.

    Returns:
        str: The inferred user role.
    """
    print("Authentication successful. Proceeding to determine user role.")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response_admin = await client.get(
                f'{ACTINIA_BASE_URL}/api_key',
                auth=(username, password)
            )

        if response_admin.status_code == 200:
            return "admin"
        else:
            # If not an admin, the successful authentication check confirms they are at least a 'user'.
            return "user"

    except httpx.RequestError as e:
        print(f"Warning: Could not check for admin role, assuming 'user'. Error: {e}")
        return "user"
    except Exception as e:
        print(f"Warning: Unexpected error during admin check, assuming 'user'. Error: {e}")
        return "user"

def now() -> int:
    return int(time.time())

def sign_jwt(claims: dict, ttl: int) -> str:
    payload = {"iat": now(), "exp": now() + ttl, **claims}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)

def decode_jwt(token: str) -> dict:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
    except jwt.PyJWTError as e:
        raise HTTPException(status_code=401, detail=f"Invalid token: {e}")

bearer = HTTPBearer(auto_error=False)

async def get_current_user(creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer)) -> UserClaims:
    if not creds:
        raise HTTPException(status_code=401, detail="Not authenticated")
    payload = decode_jwt(creds.credentials)
    if payload.get("typ") != "access":
        raise HTTPException(status_code=401, detail="Invalid token type")
    return UserClaims(
        sub=payload["sub"],
        roles=payload.get("roles", []),
    )

# Routes
@app.post("/auth/login", response_model=TokenResponse)
async def login(form: OAuth2PasswordRequestForm = Depends()):
    await authenticate_user(form.username, form.password)
    user_role = await get_user_role(form.username, form.password)
    
    # Create claims for both access and refresh tokens
    access_claims = {
        "typ": "access",
        "sub": form.username,
        "roles": [user_role],
    }
    refresh_claims = {
        "typ": "refresh",
        "sub": form.username
    }
    
    access_token = sign_jwt(access_claims, ACCESS_TTL)
    refresh_token = sign_jwt(refresh_claims, REFRESH_TTL)
    
    return TokenResponse(access_token=access_token, refresh_token=refresh_token, expires_in=ACCESS_TTL)

@app.post("/auth/refresh", response_model=TokenResponse)
async def refresh_token(refresh_request: RefreshTokenRequest):
    try:
        payload = decode_jwt(refresh_request.refresh_token)
        if payload.get("typ") != "refresh":
            raise HTTPException(status_code=401, detail="Invalid token type")
            
        username = payload.get("sub")
        if not username:
            raise HTTPException(status_code=401, detail="Token payload invalid")
            
        # Re-generate a new access token and refresh token
        access_claims = {
            "typ": "access",
            "sub": username,
            "roles": payload.get("roles", []),
        }
        refresh_claims = {
            "typ": "refresh",
            "sub": username
        }
        
        access_token = sign_jwt(access_claims, ACCESS_TTL)
        new_refresh_token = sign_jwt(refresh_claims, REFRESH_TTL)
        
        return TokenResponse(access_token=access_token, refresh_token=new_refresh_token, expires_in=ACCESS_TTL)
    
    except HTTPException as e:
        raise e
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to refresh token: {e}")

@app.get("/auth/me")
async def me(user: UserClaims = Depends(get_current_user)):
    return {"user": user.sub, "roles": user.roles}

@app.post("/auth/logout")
async def logout():
    """
    A simple logout endpoint that tells the client to discard their tokens.
    In a stateful system, this would invalidate the tokens on the server.
    """
    return {"message": "Successfully logged out. Please discard your tokens."}
