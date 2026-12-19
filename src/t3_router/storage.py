"""Atomic writes and shared checks for local router files."""

import os
import stat
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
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


def read_regular(path: Path, limit: int = 32 * 1024 * 1024) -> bytes | None:
    """Refuse linked files and directories before reading or replacing user content."""
    try:
        if path.resolve() != path.absolute():
            raise RouterError(f"Refusing a linked path for {path.name}.")
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise RouterError(f"Expected a regular {path.name} file up to {limit // 1024} KiB.")
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except (OSError, RuntimeError):
        raise RouterError(f"Cannot read {path.name}. Check links and permissions.") from None


def backup_file(path: Path, original: bytes) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    backup = path.with_name(f"{path.name}.bak-{stamp}")
    with os.fdopen(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
        file.write(original)
        file.flush()
        os.fsync(file.fileno())
    return backup


@dataclass(frozen=True)
class Edit:
    path: Path
    original: bytes | None
    updated: bytes

    def check(self) -> None:
        if read_regular(self.path) != self.original:
            raise RouterError(f"{self.path.name} changed during setup. Retry the operation.")


def apply_edits(edits: list[Edit]) -> list[Path]:
    """Called under the router lock. Back up every changed user file before writing."""
    changes = [edit for edit in edits if edit.original != edit.updated]
    for edit in edits:
        edit.check()
    backups = [
        backup_file(edit.path, edit.original) for edit in changes if edit.original is not None
    ]
    written: list[Edit] = []
    try:
        for edit in changes:
            edit.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            edit.check()
            write_bytes(edit.path, edit.updated)
            written.append(edit)
    except (OSError, RouterError):
        for edit in reversed(written):
            if read_regular(edit.path) == edit.updated:
                if edit.original is None:
                    edit.path.unlink()
                else:
                    write_bytes(edit.path, edit.original)
        raise
    return backups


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
