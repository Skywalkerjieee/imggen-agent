import json
from pathlib import Path
from typing import Any


class WorkflowNotFoundError(FileNotFoundError):
    pass


class WorkflowLoader:
    def __init__(self, workflow_dir: Path) -> None:
        self.workflow_dir = workflow_dir

    def load(self, name: str, values: dict[str, Any] | None = None) -> dict[str, Any]:
        normalized_name = self.normalize_name(name)
        path = self.workflow_dir / f"{normalized_name}.json"
        if not path.exists():
            raise WorkflowNotFoundError(
                f"Workflow '{normalized_name}' was not found at {path}. Export a ComfyUI API-format workflow there."
            )
        with path.open("r", encoding="utf-8") as file:
            workflow = json.load(file)
        return self._replace(workflow, values or {})

    @staticmethod
    def normalize_name(name: str) -> str:
        if not isinstance(name, str):
            raise TypeError("Workflow name must be a string")
        name = name.strip()
        if name.casefold().endswith(".json"):
            name = name[:-5].rstrip()
        if not name or Path(name).name != name or name in {".", ".."}:
            raise ValueError("Workflow name must be a filename without a directory path")
        return name

    def names(self) -> list[str]:
        """Return workflow names that are available to the agent."""
        return sorted(path.stem for path in self.workflow_dir.glob("*.json"))

    def _replace(self, value: Any, replacements: dict[str, Any]) -> Any:
        if isinstance(value, dict):
            return {key: self._replace(item, replacements) for key, item in value.items()}
        if isinstance(value, list):
            return [self._replace(item, replacements) for item in value]
        if isinstance(value, str) and value.startswith("{{") and value.endswith("}}"):
            return replacements.get(value[2:-2].strip(), value)
        return value

