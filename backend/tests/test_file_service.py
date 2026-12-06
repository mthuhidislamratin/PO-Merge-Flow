from io import BytesIO

from fastapi import UploadFile

from app.services.file_service import MAX_UPLOAD_BYTES, cleanup_temp_files, read_document_bytes, validate_upload_files


def _make_upload_file(filename: str, payload: bytes) -> UploadFile:
    return UploadFile(filename=filename, file=BytesIO(payload), headers={"content-type": "application/pdf"})


def test_validate_upload_files_accepts_valid_pdf():
    files = [_make_upload_file("sample.pdf", b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF")]

    result = validate_upload_files(files)

    assert len(result) == 1
    assert result[0]["filename"] == "sample.pdf"
    assert result[0]["size_bytes"] == len(files[0].file.getvalue())


def test_validate_upload_files_rejects_non_pdf():
    files = [_make_upload_file("notes.txt", b"not a pdf")]

    try:
        validate_upload_files(files)
    except ValueError as exc:
        assert "PDF" in str(exc)
    else:
        raise AssertionError("Expected ValueError for non-PDF input")


def test_validate_upload_files_rejects_large_files():
    files = [_make_upload_file("big.pdf", b"%PDF-1.4\n" + (b"A" * (MAX_UPLOAD_BYTES + 1)))]

    try:
        validate_upload_files(files)
    except ValueError as exc:
        assert "too large" in str(exc).lower()
    else:
        raise AssertionError("Expected ValueError for oversized PDF")


def test_streaming_batch_validation_stages_pdf_outside_request_memory():
    files = [_make_upload_file("sample.pdf", b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF")]

    result = validate_upload_files(files, stream_to_disk=True)

    try:
        assert len(result) == 1
        assert "content" not in result[0]
        assert result[0]["size_bytes"] == len(files[0].file.getvalue())
        assert read_document_bytes(result[0]).startswith(b"%PDF-1.4")
    finally:
        cleanup_temp_files([item["temp_path"] for item in result if item["temp_path"]])


def test_streaming_batch_validation_cleans_staged_files_after_later_validation_failure(monkeypatch, tmp_path):
    monkeypatch.setattr("app.services.file_service.TEMP_DIR", tmp_path)
    files = [
        _make_upload_file("valid.pdf", b"%PDF-1.4\n"),
        _make_upload_file("invalid.txt", b"not a PDF"),
    ]

    try:
        validate_upload_files(files, stream_to_disk=True)
    except ValueError as exc:
        assert "PDF" in str(exc)
    else:
        raise AssertionError("Expected ValueError for the invalid file")

    assert list(tmp_path.iterdir()) == []


def test_streaming_batch_validation_enforces_file_count_limit_before_staging():
    files = [_make_upload_file(f"{index}.pdf", b"") for index in range(101)]

    try:
        validate_upload_files(files, stream_to_disk=True)
    except ValueError as exc:
        assert "at most 100" in str(exc)
    else:
        raise AssertionError("Expected ValueError for too many batch files")
