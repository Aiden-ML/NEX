"""Validate JSON without returning request input in error responses."""

from json import JSONDecodeError, loads

from fastapi import HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ValidationError
from starlette.requests import ClientDisconnect

from agentic_rag.api.file_body import read_file_body


class RedactedValidationRoute(APIRoute):
    """Return a fixed 422 detail for routes that accept credentials."""

    validation_detail = "Invalid request fields"

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(422, self.validation_detail) from None

        return handle


async def read_json_body[Payload: BaseModel](
    request: Request, limit: int, model: type[Payload]
) -> Payload:
    """Validate a JSON envelope within its byte limit without echoing input.

    Resolve identity before calling. Return 413 on oversized reads, 400 on
    interrupted or unreadable bodies, and 422 on invalid or missing fields.
    """
    try:
        body = await read_file_body(
            request,
            limit,
            overflow_detail="JSON body exceeds the byte limit",
        )
    except ClientDisconnect:
        raise HTTPException(400, "There was an error parsing the body") from None
    if not body:
        raise RequestValidationError(
            [{"type": "missing", "loc": ("body",), "msg": "Field required"}]
        )
    media_type = (
        request.headers.get("content-type", "").partition(";")[0].strip().lower()
    )
    parsed = body
    if media_type == "application/json" or (
        media_type.startswith("application/") and media_type.endswith("+json")
    ):
        try:
            parsed = loads(body)
        except JSONDecodeError as error:
            raise RequestValidationError(
                [
                    {
                        "type": "json_invalid",
                        "loc": ("body", error.pos),
                        "msg": "JSON decode error",
                    }
                ]
            ) from None
        except (RecursionError, ValueError):
            raise HTTPException(400, "There was an error parsing the body") from None
    try:
        return model.model_validate(parsed)
    except ValidationError as error:
        details = error.errors(include_url=False, include_input=False)
        for detail in details:
            detail["loc"] = ("body", *detail["loc"])
        raise RequestValidationError(details) from None
