"""The action registry: the only way anything beyond chatting gets done.

An action is requested as plain data, `{"action": name, "args": {...}}`, by a typed or
spoken command or by the AI. The registry checks the name and every argument against the
registered spec before the handler runs. Nothing outside the registry can be executed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

MAX_TEXT = 500


class ActionError(Exception):
    """The request was rejected or the action failed. The message is written for the user."""


@dataclass(frozen=True)
class Param:
    name: str
    kind: type = str          # str or int
    required: bool = True
    description: str = ""


@dataclass(frozen=True)
class ActionSpec:
    name: str
    description: str                       # shown to the AI
    handler: Callable[..., str]            # called with the validated args; returns the reply
    params: tuple[Param, ...] = ()
    confirm: bool = True                   # ask the user first when the AI requests it


@dataclass(frozen=True)
class ActionRequest:
    name: str
    args: dict[str, Any] = field(default_factory=dict)


class ActionRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, ActionSpec] = {}

    def register(self, spec: ActionSpec) -> None:
        if spec.name in self._specs:
            raise ValueError(f"action {spec.name!r} is already registered")
        self._specs[spec.name] = spec

    def names(self) -> list[str]:
        return list(self._specs)

    def get(self, name: str) -> ActionSpec | None:
        return self._specs.get(name)

    def validate(self, request: ActionRequest) -> tuple[ActionSpec, dict[str, Any]]:
        """Return the spec and cleaned args, or raise ActionError. Never runs anything."""
        spec = self._specs.get(request.name) if isinstance(request.name, str) else None
        if spec is None:
            raise ActionError(f'"{request.name}" is not an action I can perform.')
        if not isinstance(request.args, dict):
            raise ActionError(f'The arguments for "{spec.name}" must be an object.')
        known = {p.name for p in spec.params}
        extra = sorted(str(key) for key in request.args if key not in known)
        if extra:
            raise ActionError(f'"{spec.name}" does not accept: {", ".join(extra)}.')
        cleaned: dict[str, Any] = {}
        for param in spec.params:
            value = request.args.get(param.name)
            if value is None or (isinstance(value, str) and not value.strip()):
                if param.required:
                    raise ActionError(f'"{spec.name}" needs a value for "{param.name}".')
                continue
            cleaned[param.name] = self._coerce(spec.name, param, value)
        return spec, cleaned

    @staticmethod
    def _coerce(action: str, param: Param, value: Any) -> Any:
        if param.kind is int:
            if isinstance(value, bool) or not isinstance(value, (int, str)):
                raise ActionError(f'"{param.name}" for "{action}" must be a whole number.')
            try:
                return int(str(value).strip().lstrip("#"))
            except ValueError as exc:
                raise ActionError(f'"{param.name}" for "{action}" must be a whole number.') from exc
        if not isinstance(value, str):
            raise ActionError(f'"{param.name}" for "{action}" must be text.')
        value = value.strip()
        if len(value) > MAX_TEXT:
            raise ActionError(f'"{param.name}" for "{action}" is too long (limit {MAX_TEXT} characters).')
        return value

    def run(self, request: ActionRequest) -> str:
        """Validate, then execute. Returns the handler's reply text."""
        spec, args = self.validate(request)
        return spec.handler(**args)

    def describe(self) -> str:
        """One line per action, for the AI's system prompt."""
        lines = []
        for spec in self._specs.values():
            args = ", ".join(f'"{p.name}"{"" if p.required else " (optional)"}' for p in spec.params)
            lines.append(f"- {spec.name}: {spec.description} Args: {args or 'none'}.")
        return "\n".join(lines)
