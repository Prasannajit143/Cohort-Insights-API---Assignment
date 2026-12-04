from collections.abc import Mapping
from enum import Enum


class ServiceErrorCode(str, Enum):
    phrase: str

    def __new__(cls, code: str, phrase: str):
        member = str.__new__(cls, code)
        member._value_ = code
        member.phrase = phrase
        return member


class ServiceError(Exception):
    status_code: int
    service_error_code: ServiceErrorCode
    headers: Mapping[str, str] | None = None

    @property
    def detail(self) -> str:
        return self.service_error_code.phrase

    def __init__(self) -> None:
        super().__init__(self.detail)
