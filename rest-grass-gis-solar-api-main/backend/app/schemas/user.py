from typing import Optional, Dict, Any, Literal
from pydantic import ConfigDict, Field
from pydantic import BaseModel, EmailStr
from datetime import datetime, timezone

Role = Literal["superadmin", "admin", "user", "guest"]

# --- Create (only time we accept immutable fields) ---
class UserCreateIn(BaseModel):
    actinia_username: str                 # required; immutable later
    role: Role                            # required; immutable later
    group: str                            # required; immutable later

    # optional profile fields
    email: Optional[EmailStr] = None
    full_name: Optional[str] = None


# --- Update (ONLY mutable fields) ---
class UserUpdate(BaseModel):
    full_name: Optional[str] = None
    email: Optional[EmailStr] = None      # uniqueness should be enforced in service


# --- Preferences ---
class PreferencesIn(BaseModel):
    values: Dict[str, Any]

class PreferencesOut(PreferencesIn):
    pass


class UserProfileOut(BaseModel):
    id: int
    email: Optional[EmailStr] = None
    full_name: Optional[str] = None
    role: str
    group: str
    preferences: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class DeleteUserResponse(BaseModel):
    status: str
    actinia_deleted: bool
    db_deleted: bool



class CreateUserAdminBody(BaseModel):
    email: Optional[EmailStr] = None
    full_name: Optional[str] = None



# Read model used by responses
class UserOut(BaseModel):
    id: int
    actinia_username: str
    full_name: Optional[str] = None
    email: Optional[EmailStr] = None
    role: str
    group: str
    preferences: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)
