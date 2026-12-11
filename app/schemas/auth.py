from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, SecretStr


NormalizedEmail = Annotated[EmailStr, AfterValidator(str.lower), Field(max_length=254)]


class LoginRequest(BaseModel):
    email: NormalizedEmail
    password: SecretStr = Field(max_length=128)


class RegisterRequest(LoginRequest):
    password: SecretStr = Field(min_length=8, max_length=128)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
