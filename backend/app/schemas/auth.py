from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.core.usn import is_valid_usn, normalize_usn


class RegisterRequest(BaseModel):
    usn: str
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)

    @field_validator("usn")
    @classmethod
    def normalise_usn(cls, v: str) -> str:
        normalized = normalize_usn(v)
        if not is_valid_usn(normalized):
            raise ValueError("USN must match 01FE{YY}{BRANCH}{NNN} using BCS, BEE, BEC, BEV, BCI, or BME.")
        return normalized


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RegisterResponse(BaseModel):
    registered: bool = True
    message: str = "Account created. Sign in with your email and password."


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class StudentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    usn: str
    full_name: str
    department: str
    gender: str | None = None
    program: str | None = None
    father_name: str | None = None
    mother_name: str | None = None
    semester: int
    cgpa: float
    backlog_count: int
    fee_status: str


class MeResponse(BaseModel):
    id: int
    email: str
    role: str
    student: StudentOut | None = None
    alternate_email: str | None = None
    alternate_email_verified: bool = False


class AlternateEmailRequest(BaseModel):
    email: EmailStr
    current_password: str = Field(min_length=1, max_length=128)


class AlternateEmailVerifyRequest(BaseModel):
    challenge_id: str
    code: str = Field(min_length=6, max_length=6)


class PasswordOnlyRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
