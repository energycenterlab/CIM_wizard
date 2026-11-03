from typing import List, Optional, Dict, Any, Union
from pydantic import BaseModel

class ActiniaUserInfo(BaseModel):
    user: str
    role: Optional[str] = None
    group: Optional[str] = None
    # accept list OR dict (Actinia sometimes returns a structured object)
    permissions: Optional[Union[List[str], Dict[str, Any]]] = None
    raw: Optional[Dict[str, Any]] = None


class AuthUserSummary(BaseModel):
    id: int
    actinia_username: str
    role: str
    group: str


class RefreshResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str


class LoginResponse(RefreshResponse):
    user: AuthUserSummary


class LogoutResponse(BaseModel):
    status: str
    revoked: bool
    sid: int


class MeResponse(BaseModel):
    id: int
    actinia_username: str
    role: str
    group: str
    sid: int
    exp_session: str
