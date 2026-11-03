from typing import Any, Optional

from pydantic import BaseModel


class ApiValidationErrorDetail(BaseModel):
    type: str
    loc: list[Any]
    msg: str
    input: Optional[Any] = None


class ApiValidationErrorResponse(BaseModel):
    detail: list[ApiValidationErrorDetail]


def error_response(description: str, detail: str) -> dict[str, Any]:
    return {
        "description": description,
        "content": {
            "application/json": {
                "example": {
                    "detail": detail,
                }
            }
        },
    }


def validation_error_response(
    description: str,
    loc: list[str | int],
    msg: str = "Field required",
    type_: str = "missing",
    input_value: Any = None,
) -> dict[str, Any]:
    issue = {
        "type": type_,
        "loc": loc,
        "msg": msg,
    }
    if input_value is not None:
        issue["input"] = input_value

    return {
        "model": ApiValidationErrorResponse,
        "description": description,
        "content": {
            "application/json": {
                "example": {
                    "detail": [issue]
                }
            }
        },
    }
