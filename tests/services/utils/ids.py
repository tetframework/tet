import secrets
import time
import uuid


def uuid7() -> uuid.UUID:
    """Return a UUIDv7: ``uuid.uuid7()`` where Python has it (3.14), else built per RFC 9562."""
    if hasattr(uuid, "uuid7"):
        return uuid.uuid7()
    value = (time.time_ns() // 1_000_000) << 80 | int.from_bytes(secrets.token_bytes(10), "big")
    value = value & ~(0xF << 76) | 0x7 << 76  # version 7
    value = value & ~(0x3 << 62) | 0x2 << 62  # RFC variant
    return uuid.UUID(int=value)
