import time
import httpx
import jwt
import os
from typing import Optional
from fastapi import FastAPI, Depends, HTTPException
from fastapi.security import OAuth2PasswordRequestForm, HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel
from sqlalchemy import create_engine, Column, Integer, String, TIMESTAMP, ForeignKey, Boolean
from sqlalchemy.orm import sessionmaker, declarative_base, Session
from sqlalchemy.dialects.postgresql import JSONB
from datetime import datetime, timezone, timedelta

# -----------------
# Config
# -----------------
ACTINIA_BASE_URL = "http://localhost:8088/api/v3"
JWT_SECRET = "c4f9a8e3548b8a1a6622bc6fde3e4fcd9c8b1d6f9b1e4a23c5d4f7e6a8b9c0d2"  
JWT_ALG = "HS256"
ACCESS_TTL = 900  # 15 minutes
REFRESH_TTL = 604800  # 7 days

# Database configuration
SQLALCHEMY_DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://actinia:actinia@localhost:5435/actinia")
engine = create_engine(SQLALCHEMY_DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# -----------------
# Database Models
# -----------------
class User(Base):
    __tablename__ = "users"
    __table_args__ = {'schema': 'models'}
    id = Column(Integer, primary_key=True, index=True)
    actinia_username = Column(String, unique=True, index=True, nullable=False)
    full_name = Column(String)
    email = Column(String, unique=True)
    created_at = Column(TIMESTAMP(timezone=True), default=datetime.now(timezone.utc))
    updated_at = Column(TIMESTAMP(timezone=True), default=datetime.now(timezone.utc), onupdate=datetime.now(timezone.utc))
    preferences = Column(JSONB, default={})
    role = Column(String, default='user', nullable=False)

class Session(Base):
    __tablename__ = "sessions"
    __table_args__ = {'schema': 'models'}
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('models.users.id', ondelete='CASCADE'), nullable=False)
    jwt_token = Column(String, nullable=False)
    refresh_token = Column(String, nullable=False)
    expires_at = Column(TIMESTAMP(timezone=True), nullable=False)
    device_info = Column(String)
    ip_address = Column(String)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), default=datetime.now(timezone.utc))

# Create tables (for development purposes)
# Base.metadata.create_all(bind=engine)

# -----------------
# Pydantic Models
# -----------------
class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int

class UserClaims(BaseModel):
    id: int
    sub: str
    role: str

class RefreshTokenRequest(BaseModel):
    refresh_token: str

# -----------------
# App
# -----------------
app = FastAPI()

# Dependency to get the database session
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# -----------------
# Helpers
# -----------------
async def authenticate_user(username: str, password: str) -> bool:
    """
    Authenticates the user against the Actinia API.
    """
    print("Attempting to authenticate...")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                f'{ACTINIA_BASE_URL}/api_log/{username}',
                auth=(username, password)
            )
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

async def get_user_role_from_actinia(username: str, password: str) -> str:
    """
    Infers the user's role from Actinia after they have been authenticated.
    """
    print("Authentication successful. Proceeding to determine user role from Actinia.")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response_admin = await client.get(
                f'{ACTINIA_BASE_URL}/api_key',
                auth=(username, password)
            )

        if response_admin.status_code == 200:
            return "admin"
        else:
            return "user"

    except httpx.RequestError as e:
        print(f"Warning: Could not check for admin role, assuming 'user'. Error: {e}")
        return "user"
    except Exception as e:
        print(f"Warning: Unexpected error during admin check, assuming 'user'. Error: {e}")
        return "user"

def get_or_create_user(db: Session, actinia_username: str, actinia_role: str) -> User:
    """
    Syncs the user profile with the local database.
    Creates a new user if one doesn't exist, otherwise retrieves the existing one.
    """
    user = db.query(User).filter(User.actinia_username == actinia_username).first()
    if not user:
        user = User(
            actinia_username=actinia_username,
            full_name=actinia_username,  # Placeholder
            email=f"{actinia_username}@example.com",  # Placeholder
            role=actinia_role
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    return user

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

async def get_current_user(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer),
    db: Session = Depends(get_db)
) -> UserClaims:
    if not creds:
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    payload = decode_jwt(creds.credentials)
    if payload.get("typ") != "access":
        raise HTTPException(status_code=401, detail="Invalid token type")
        
    user_id = payload.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token payload")
        
    user_record = db.query(User).filter(User.id == user_id).first()
    if not user_record:
        raise HTTPException(status_code=401, detail="User not found")
        
    return UserClaims(
        id=user_record.id,
        sub=user_record.actinia_username,
        role=user_record.role
    )

# -----------------
# Routes
# -----------------
@app.post("/auth/login", response_model=TokenResponse)
async def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    await authenticate_user(form.username, form.password)
    actinia_role = await get_user_role_from_actinia(form.username, form.password)
    
    # Sync user with local database
    user_record = get_or_create_user(db, form.username, actinia_role)
    
    # Create claims using local database info
    access_claims = {
        "typ": "access",
        "id": user_record.id,
        "sub": user_record.actinia_username,
        "role": user_record.role,
    }
    refresh_claims = {
        "typ": "refresh",
        "id": user_record.id,
        "sub": user_record.actinia_username
    }
    
    access_token = sign_jwt(access_claims, ACCESS_TTL)
    refresh_token = sign_jwt(refresh_claims, REFRESH_TTL)
    
    # Store session in database
    new_session = Session(
        user_id=user_record.id,
        jwt_token=access_token,
        refresh_token=refresh_token,
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=REFRESH_TTL)
    )
    db.add(new_session)
    db.commit()

    return TokenResponse(access_token=access_token, refresh_token=refresh_token, expires_in=ACCESS_TTL)

@app.post("/auth/refresh", response_model=TokenResponse)
async def refresh_token(refresh_request: RefreshTokenRequest, db: Session = Depends(get_db)):
    try:
        payload = decode_jwt(refresh_request.refresh_token)
        if payload.get("typ") != "refresh":
            raise HTTPException(status_code=401, detail="Invalid token type")
            
        user_id = payload.get("id")
        if not user_id:
            raise HTTPException(status_code=401, detail="Token payload invalid")
            
        # Retrieve user from local database
        user_record = db.query(User).filter(User.id == user_id).first()
        if not user_record:
            raise HTTPException(status_code=401, detail="User not found")
            
        # Re-generate a new access token and refresh token
        access_claims = {
            "typ": "access",
            "id": user_record.id,
            "sub": user_record.actinia_username,
            "role": user_record.role,
        }
        refresh_claims = {
            "typ": "refresh",
            "id": user_record.id,
            "sub": user_record.actinia_username
        }
        
        access_token = sign_jwt(access_claims, ACCESS_TTL)
        new_refresh_token = sign_jwt(refresh_claims, REFRESH_TTL)
        
        # Update the session record in the database
        db_session = db.query(Session).filter(Session.refresh_token == refresh_request.refresh_token, Session.is_active == True).first()
        if db_session:
            db_session.jwt_token = access_token
            db_session.refresh_token = new_refresh_token
            db_session.expires_at = datetime.now(timezone.utc) + timedelta(seconds=REFRESH_TTL)
            db.commit()
            
        return TokenResponse(access_token=access_token, refresh_token=new_refresh_token, expires_in=ACCESS_TTL)
    
    except HTTPException as e:
        raise e
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to refresh token: {e}")

@app.get("/auth/me")
async def me(user: UserClaims = Depends(get_current_user)):
    return {"id": user.id, "user": user.sub, "role": user.role}

@app.post("/auth/logout")
async def logout(refresh_request: RefreshTokenRequest, db: Session = Depends(get_db)):
    """
    Invalidates a user's session record in the database.
    """
    db_session = db.query(Session).filter(Session.refresh_token == refresh_request.refresh_token, Session.is_active == True).first()
    if db_session:
        db_session.is_active = False
        db.commit()
    
    return {"message": "Successfully logged out. Please discard your tokens."}
