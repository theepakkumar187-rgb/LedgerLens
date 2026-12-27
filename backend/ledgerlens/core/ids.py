"""UUIDv7 identifiers, generated in the application (time ordered, index friendly)."""

import uuid

import uuid_utils


def new_id() -> uuid.UUID:
    """Return a new UUIDv7 as a standard library `uuid.UUID`."""
    return uuid.UUID(bytes=uuid_utils.uuid7().bytes)


def parse_id(value: str | uuid.UUID) -> uuid.UUID:
    """Parse a UUID string. Raises ValueError for malformed input."""
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def id_timestamp_ms(value: uuid.UUID) -> int:
    """Milliseconds since the Unix epoch encoded in a UUIDv7."""
    if value.version != 7:
        raise ValueError("not a UUIDv7")
    return value.int >> 80
