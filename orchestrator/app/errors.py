from typing import Any

ApiErrorDict = dict[str, Any]


def api_error(
    code: str,
    message: str,
    field: str | None = None,
    trace_id: str | None = None,
) -> ApiErrorDict:
    return {"code": code, "message": message, "field": field, "trace_id": trace_id}


def error_response(*errors: ApiErrorDict) -> dict[str, list[ApiErrorDict]]:
    return {"errors": list(errors)}


class ApiErrorsException(Exception):
    def __init__(
        self,
        status_code: int,
        errors: list[ApiErrorDict],
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(errors[0]["message"] if errors else "API error")
        self.status_code = status_code
        self.errors = errors
        self.headers = headers

    @property
    def payload(self) -> dict[str, list[ApiErrorDict]]:
        return {"errors": self.errors}
