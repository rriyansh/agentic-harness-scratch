"""Read a fixed set of bounded, local release evidence files."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat


LIMITS = {"release.json": 4096, "build.json": 8192, "CHANGELOG.md": 131072,
          "tests.xml": 524288}


class InvalidEvidence(ValueError):
    """Packet evidence doesn't satisfy the documented format."""


@dataclass(frozen=True)
class Source:
    name: str
    content: str | None
    sha256: str | None
    size_bytes: int | None
    problem: str | None = None

    def link(self) -> dict:
        return {"path": self.name, "sha256": self.sha256, "size_bytes": self.size_bytes}


def _load(root: Path, name: str, limit: int) -> Source:
    path = root / name
    fd = None
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise InvalidEvidence("not a regular file; symlinks are not accepted")
        flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        fd = os.open(path, flags)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InvalidEvidence("not a regular file")
        with os.fdopen(fd, "rb") as handle:
            fd = None
            raw = handle.read(limit + 1)
        if len(raw) > limit:
            raise InvalidEvidence(f"file exceeds {limit} bytes")
        digest = hashlib.sha256(raw).hexdigest()
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return Source(name, None, digest, len(raw), "expected UTF-8")
        return Source(name, content, digest, len(raw))
    except FileNotFoundError:
        return Source(name, None, None, None, "missing")
    except InvalidEvidence as exc:
        return Source(name, None, None, None, str(exc))
    except OSError:
        return Source(name, None, None, None, "file could not be opened")
    finally:
        if fd is not None:
            os.close(fd)


def load_packet(root: Path) -> dict[str, Source]:
    return {name: _load(root, name, limit) for name, limit in LIMITS.items()}


def read_object(text: str) -> dict:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise InvalidEvidence("duplicate JSON key")
            result[key] = value
        return result

    def reject_constant(_):
        raise InvalidEvidence("non-finite JSON number")

    try:
        value = json.loads(text, object_pairs_hook=unique, parse_constant=reject_constant)
    except InvalidEvidence:
        raise
    except (ValueError, RecursionError) as exc:
        raise InvalidEvidence("malformed JSON") from exc
    if not isinstance(value, dict):
        raise InvalidEvidence("expected a JSON object")
    return value
