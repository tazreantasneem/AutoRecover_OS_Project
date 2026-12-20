"""Checkpoint validation and chunk-commit helpers for resumable file jobs."""
import hashlib
from pathlib import Path

FINGERPRINT_BYTES = 64 * 1024


def source_fingerprint(path, sample_bytes=FINGERPRINT_BYTES):
    """Return a bounded content fingerprint plus high-resolution file metadata."""
    path = Path(path)
    stat = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        first = handle.read(sample_bytes)
        digest.update(first)
        if stat.st_size > sample_bytes:
            handle.seek(max(0, stat.st_size - sample_bytes))
            digest.update(handle.read(sample_bytes))
    return {
        "size": int(stat.st_size),
        "mtime_ns": int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000))),
        "edge_sha256": digest.hexdigest(),
    }


def validate_source(state, stat_size, stat_mtime, fingerprint=None):
    """Validate legacy metadata and, when present, sampled source content."""
    if int(state.get("source_size", -1)) != int(stat_size):
        return False
    if abs(float(state.get("source_mtime", -1)) - float(stat_mtime)) > 1e-6:
        return False
    expected = state.get("source_fingerprint")
    if expected is None:  # backward compatibility with older checkpoint files
        return True
    if fingerprint is None:
        return False
    return (
        int(expected.get("size", -1)) == int(fingerprint.get("size", -2))
        and int(expected.get("mtime_ns", -1)) == int(fingerprint.get("mtime_ns", -2))
        and expected.get("edge_sha256") == fingerprint.get("edge_sha256")
    )


def commit_chunk(state, offset, data_length, digest):
    """Commit a chunk's result only after processing has completed."""
    if int(state.get("offset", 0)) != int(offset):
        raise ValueError("Chunk offset does not match the current checkpoint.")
    if int(data_length) <= 0:
        raise ValueError("Chunk length must be positive.")
    state.setdefault("chunk_hashes", []).append({
        "offset": int(offset),
        "length": int(data_length),
        "sha256": str(digest),
    })
    state["offset"] = int(offset) + int(data_length)
    state["chunks_completed"] = int(state.get("chunks_completed", 0)) + 1
    state["status"] = "PROCESSING"
    return state
