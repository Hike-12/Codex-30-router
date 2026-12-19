"""The router owns two JSON files and serializes read-modify-write operations."""

import os
import stat
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TypeVar

from filelock import FileLock, Timeout
from pydantic import BaseModel, ConfigDict, ValidationError

from . import RouterError


class Document(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, allow_inf_nan=False, hide_input_in_errors=True
    )


D = TypeVar("D", bound=Document)


@contextmanager
def locked(directory: Path) -> Iterator[None]:
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with FileLock(directory / ".lock", timeout=10):
            yield
    except Timeout:
        raise RouterError("Router state is busy. Retry in a moment.") from None
    except OSError:
        raise RouterError("Could not save router data. Check directory permissions.") from None


def invalid_document(name: str, exc: ValidationError) -> RouterError:
    error = exc.errors(include_input=False, include_url=False)[0]
    location = ".".join(map(str, error["loc"]))
    message = "malformed JSON" if error["type"] == "json_invalid" else error["msg"]
    return RouterError(f"Invalid {name} at {location or 'root'}: {message}")


def read_document(path: Path, schema: type[D]) -> D:
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise RouterError(f"Expected a regular file for {path.name}.")
        return schema.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return schema()
    except ValidationError as exc:
        raise invalid_document(path.name, exc) from None
    except OSError:
        raise RouterError(f"Cannot read {path.name}. Check file permissions.") from None


def _replace(temporary: Path, path: Path) -> None:
    # A concurrent Windows reader can briefly deny replacement of the old file.
    for delay in (0.01, 0.03, 0.1):
        try:
            temporary.replace(path)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32):
                raise
            time.sleep(delay)
    temporary.replace(path)


def write_document(path: Path, document: Document) -> None:
    write_bytes(path, document.model_dump_json(indent=2).encode("utf-8") + b"\n")


def write_bytes(path: Path, data: bytes) -> None:
    # Windows requires closing the temporary file before replacing the destination.
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".router-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        _replace(temporary, path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
