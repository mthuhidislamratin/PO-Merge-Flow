from __future__ import annotations

import base64
import binascii
import json
import re
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from app.main import app
from app.core.config import MAX_BATCH_FILES, MAX_BATCH_UPLOAD_BYTES, MAX_UPLOAD_BYTES

IPC_CHUNK_BYTES = 64 * 1024


def _build_multipart(files: list[dict[str, Any]]) -> tuple[bytes, str]:
    boundary = f"po-merge-flow-{uuid.uuid4().hex}"
    body = bytearray()

    for item in files:
        filename = item.get("filename")
        content = item.get("content_base64")
        if not isinstance(filename, str) or not filename:
            raise ValueError("Each uploaded file must have a filename.")
        if not isinstance(content, str):
            raise ValueError(f"File '{filename}' has no file content.")

        safe_filename = re.sub(r'[\r\n"\\]', "_", filename)
        try:
            file_bytes = base64.b64decode(content, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"File '{filename}' has invalid encoded content.") from exc

        body.extend(f"--{boundary}\r\n".encode("ascii"))
        body.extend(
            (
                'Content-Disposition: form-data; name="files"; '
                f'filename="{safe_filename}"\r\n'
                "Content-Type: application/pdf\r\n\r\n"
            ).encode("utf-8")
        )
        body.extend(file_bytes)
        body.extend(b"\r\n")

    body.extend(f"--{boundary}--\r\n".encode("ascii"))
    return bytes(body), f"multipart/form-data; boundary={boundary}"


def _multipart_file_stream(files: list[dict[str, Any]], boundary: str):
    total_size = 0
    prepared_files: list[tuple[str, str, int]] = []
    for item in files:
        filename = item.get("filename")
        file_path = item.get("file_path")
        if not isinstance(filename, str) or not filename:
            raise ValueError("Each uploaded file must have a filename.")
        if not isinstance(file_path, str) or not Path(file_path).is_absolute():
            raise ValueError(f"File '{filename}' has no valid local file reference.")
        path = Path(file_path)
        if not path.is_file():
            raise ValueError(f"File '{filename}' is not available.")
        size = path.stat().st_size
        if size > MAX_UPLOAD_BYTES:
            raise ValueError(
                f"File '{filename}' is too large. Maximum allowed size is {MAX_UPLOAD_BYTES / (1024 * 1024):.1f} MB."
            )
        total_size += size
        if total_size > MAX_BATCH_UPLOAD_BYTES:
            raise ValueError(
                f"The batch exceeds the {MAX_BATCH_UPLOAD_BYTES // (1024 * 1024)} MB total upload limit."
            )
        prepared_files.append((filename, str(path), size))

    if not prepared_files or len(prepared_files) > MAX_BATCH_FILES:
        raise ValueError(f"A batch must contain between 1 and {MAX_BATCH_FILES} PDF files.")

    parts: list[tuple[bytes, str | None, int]] = []
    content_length = 0
    for filename, file_path, size in prepared_files:
        safe_filename = re.sub(r'[\r\n"\\]', "_", filename)
        header = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="files"; '
            f'filename="{safe_filename}"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        ).encode("utf-8")
        parts.append((header, file_path, size))
        content_length += len(header) + size + 2
    closing = f"--{boundary}--\r\n".encode("ascii")
    content_length += len(closing)

    def chunks():
        for header, file_path, _size in parts:
            yield header
            with open(file_path, "rb") as source:
                while chunk := source.read(IPC_CHUNK_BYTES):
                    yield chunk
            yield b"\r\n"
        yield closing

    return chunks(), content_length, f"multipart/form-data; boundary={boundary}"


def _with_more_body(chunks):
    iterator = iter(chunks)
    try:
        current = next(iterator)
    except StopIteration:
        yield b"", False
        return
    while True:
        try:
            following = next(iterator)
        except StopIteration:
            yield current, False
            return
        yield current, True
        current = following


async def dispatch_ipc_request(message: dict[str, Any]) -> dict[str, Any]:
    request_id = message.get("id")
    try:
        method = message.get("method")
        target = message.get("path")
        if not isinstance(method, str) or not isinstance(target, str):
            raise ValueError("API requests need a method and path.")

        parsed_target = urlsplit(target)
        if parsed_target.path != "/api" and not parsed_target.path.startswith("/api/"):
            raise ValueError("The desktop API only accepts application API routes.")

        headers = [(b"host", b"po-merge-flow.local")]
        files = message.get("files", [])
        body_chunks = None
        if files:
            if method.upper() != "POST" or parsed_target.path not in {
                "/api/batches",
                "/api/intelligence/training/analyze",
            }:
                raise ValueError("Files can only be uploaded to the batch or supplier-training endpoint.")
            if not isinstance(files, list):
                raise ValueError("The upload files value must be a list.")
            if parsed_target.path == "/api/intelligence/training/analyze" and len(files) != 1:
                raise ValueError("Supplier training requires exactly one PDF.")
            if all(isinstance(item, dict) and isinstance(item.get("file_path"), str) for item in files):
                boundary = f"po-merge-flow-{uuid.uuid4().hex}"
                body_chunks, content_length, content_type = _multipart_file_stream(files, boundary)
                headers.append((b"content-length", str(content_length).encode("ascii")))
            else:
                body, content_type = _build_multipart(files)
                headers.append((b"content-length", str(len(body)).encode("ascii")))
                body_chunks = iter((body,))
            headers.append((b"content-type", content_type.encode("ascii")))
        else:
            encoded_body = message.get("body_base64", "")
            if not isinstance(encoded_body, str):
                raise ValueError("The API request body must be encoded text.")
            try:
                body = base64.b64decode(encoded_body, validate=True) if encoded_body else b""
            except (binascii.Error, ValueError) as exc:
                raise ValueError("The API request body has invalid encoded content.") from exc
            headers.append((b"content-length", str(len(body)).encode("ascii")))
            body_chunks = iter((body,))
        if message.get("content_type"):
            headers.append((b"content-type", str(message["content_type"]).encode("latin-1")))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": parsed_target.path,
            "raw_path": parsed_target.path.encode("utf-8"),
            "query_string": parsed_target.query.encode("ascii"),
            "root_path": "",
            "headers": headers,
            "client": ("electron", 0),
            "server": ("po-merge-flow.local", 0),
            "state": {},
        }
        response_status = 500
        response_headers: list[tuple[bytes, bytes]] = []
        response_body = bytearray()
        streamed_chunks = iter(_with_more_body(body_chunks or (b"",)))

        async def receive() -> dict[str, Any]:
            try:
                chunk, more_body = next(streamed_chunks)
            except StopIteration:
                return {"type": "http.disconnect"}
            return {"type": "http.request", "body": chunk, "more_body": more_body}

        async def send(event: dict[str, Any]) -> None:
            nonlocal response_status, response_headers
            if event["type"] == "http.response.start":
                response_status = event["status"]
                response_headers = event.get("headers", [])
            elif event["type"] == "http.response.body":
                response_body.extend(event.get("body", b""))

        await app(scope, receive, send)
        return {
            "id": request_id,
            "status": response_status,
            "headers": [
                (name.decode("latin-1"), value.decode("latin-1"))
                for name, value in response_headers
            ],
            "body_base64": base64.b64encode(response_body).decode("ascii"),
        }
    except Exception as exc:
        error_body = json.dumps({"detail": str(exc)}).encode("utf-8")
        return {
            "id": request_id,
            "status": 400 if isinstance(exc, ValueError) else 500,
            "headers": [("content-type", "application/json")],
            "body_base64": base64.b64encode(error_body).decode("ascii"),
        }
