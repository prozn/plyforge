"""Pydantic models of the HTTP API. They are the source of the generated TS client."""

from typing import Annotated

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field

from plyforge.models import Role, UserStatus

Username = Annotated[
    str, Field(min_length=1, max_length=39, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
]
NewPassword = Annotated[str, Field(min_length=8, max_length=1024)]


class Model(BaseModel):
    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )


class User(Model):
    username: str
    role: Role
    status: UserStatus


class Page[T](Model):
    """One page of a list. `total` counts every item that matches the filters."""

    items: list[T]
    total: int
    limit: int
    offset: int


class UserPage(Page[User]):
    pass


class Paging(BaseModel):
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)


PagingQuery = Annotated[Paging, Query()]


class SetupRequest(Model):
    token: str
    username: Username
    password: NewPassword


class SignInRequest(Model):
    username: str
    password: str
