"""Bounded immutable ZIP snapshots for viewing selected folders and knowledge bases."""

import io
import json
import zipfile

MAX_ENTRIES = 100
MAX_BYTES = 8 * 1024 * 1024


def pack_entries(entries):
    """Create one complete snapshot; reject oversized selections instead of silently truncating."""
    if (
        len(entries) > MAX_ENTRIES
        or sum(len(body) for _, _, body in entries) > MAX_BYTES
    ):
        raise ValueError("Share at most 100 entries and 8 MiB of contents at once")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, content_type, body in entries:
            info = zipfile.ZipInfo(path)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.comment = json.dumps({"content_type": content_type}).encode()
            archive.writestr(info, body)
    result = buffer.getvalue()
    if len(result) > MAX_BYTES:
        raise ValueError("Shared archive exceeds 8 MiB")
    return result


def list_entries(body):
    """List only the server-generated snapshot, without filesystem extraction."""
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        return [
            {
                "index": index,
                "path": entry.filename,
                "size_bytes": entry.file_size,
                "is_directory": entry.is_dir(),
            }
            for index, entry in enumerate(archive.infolist())
        ]


def read_entry(body, index):
    """Read one bounded server-generated archive member; never extract archive paths."""
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        entries = archive.infolist()
        if not 0 <= index < len(entries) or entries[index].is_dir():
            raise KeyError(index)
        entry = entries[index]
        return (
            entry.filename.rsplit("/", 1)[-1],
            json.loads(entry.comment)["content_type"],
            archive.read(entry),
        )
