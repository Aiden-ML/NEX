"""Read bounded HTTP bodies without buffering an unbounded request."""

from fastapi import HTTPException, Request


async def read_file_body(
    request: Request,
    limit: int,
    *,
    overflow_detail: str = "File exceeds the byte limit",
) -> bytes:
    """Read at most limit bytes and reject invalid headers or oversized streams."""

    length = request.headers.get("content-length")
    if length is not None:
        try:
            declared = int(length)
        except ValueError:
            raise HTTPException(400, "Invalid Content-Length") from None
        if declared < 0:
            raise HTTPException(400, "Invalid Content-Length")
        if declared > limit:
            raise HTTPException(413, overflow_detail)
    content = bytearray()
    async for block in request.stream():
        if len(content) + len(block) > limit:
            raise HTTPException(413, overflow_detail)
        content.extend(block)
    return bytes(content)
