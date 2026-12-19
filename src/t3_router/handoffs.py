"""Bounded, task-specific Markdown checkpoints in the router's private directory."""

import re
from html import escape
from pathlib import Path
from typing import Annotated

from pydantic import Field, StringConstraints, TypeAdapter, ValidationError

from . import RouterError
from .rules import InstanceId, TaskId
from .storage import Document, locked, read_regular, write_bytes

_MAX_BYTES = 64 * 1024
_TASK = TypeAdapter(TaskId)
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4096)]
Items = Annotated[list[Text], Field(max_length=100)]


def _plain(value: str) -> str:
    # Render summaries as text, including paths and untrusted tool output.
    text = escape(" ".join(value.split()), quote=False)
    return re.sub(r"([\\*\[\]!\x60])", r"\\\1", text)


class Handoff(Document):
    summary: Text
    completed: Items
    modified_files: Items
    next_steps: Items
    from_instance: InstanceId
    test_status: Text = "Not reported"

    def markdown(self, task_id: TaskId) -> bytes:
        lines = [
            f"# t3-router handoff · {task_id}",
            "",
            f"From {_plain(self.from_instance)}",
            "",
            _plain(self.summary),
        ]
        for heading, entries in (
            ("Done", self.completed),
            ("Modified files", self.modified_files),
            ("Test status", [self.test_status]),
            ("Next steps", self.next_steps),
        ):
            lines.extend(("", f"## {heading}", ""))
            lines.extend(f"- {_plain(item)}" for item in entries or ["None"])
        content = ("\n".join(lines) + "\n").encode()
        if len(content) > _MAX_BYTES:
            raise RouterError("Keep the handoff under 64 KiB.")
        return content


class Handoffs:
    def __init__(self, directory: Path, folder: str):
        self.directory = directory
        self.folder = directory / folder

    def path(self, task_id: str) -> Path:
        try:
            _TASK.validate_python(task_id)
            path = self.folder / f"{task_id}.md"
            if self.folder.parent != self.directory or path.resolve() != path.absolute():
                raise RouterError("Refusing a linked or external handoff path.")
        except (ValidationError, OSError, RuntimeError):
            raise RouterError(
                "Invalid task ID or handoff path. Use letters, digits, hyphens and underscores."
            ) from None
        return path

    def _existing(self, task_id: str) -> bytes | None:
        data = read_regular(self.path(task_id), _MAX_BYTES)
        if data is not None and not data.startswith(f"# t3-router handoff · {task_id}\n".encode()):
            raise RouterError(
                "Refusing to access an unrelated Markdown file. Choose another task ID."
            )
        return data

    def save(self, task_id: str, checkpoint: Handoff) -> str:
        path = self.path(task_id)
        content = checkpoint.markdown(task_id)
        with locked(self.directory):
            self.folder.mkdir(mode=0o700, exist_ok=True)
            self._existing(task_id)
            write_bytes(path, content)
        return str(path)

    def read(self, task_id: str) -> str:
        data = self._existing(task_id)
        if data is None:
            raise RouterError("No handoff found for this task ID.")
        try:
            return data.decode()
        except UnicodeError:
            raise RouterError("Handoff is not valid UTF-8.") from None

    def clear(self, task_id: str) -> bool:
        with locked(self.directory):
            if self._existing(task_id) is None:
                return False
            self.path(task_id).unlink()
            return True
