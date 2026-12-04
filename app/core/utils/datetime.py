from datetime import datetime, timezone


def now() -> datetime:
    timestamp = datetime.now(timezone.utc)
    return timestamp.replace(microsecond=timestamp.microsecond // 1000 * 1000)
