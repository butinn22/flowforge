"""Contracts: JSON Schema validation, edge conditions, contract passing between blocks."""

from __future__ import annotations

import json
import re
from typing import Any, Iterable, Optional

try:
    from jsonschema import Draft202012Validator
    from jsonschema.exceptions import SchemaError
except ImportError:  # pragma: no cover - jsonschema ships with Hermes
    Draft202012Validator = None
    SchemaError = Exception

OPERATORS = {"always", "eq", "neq", "exists", "else"}
FIELD_NAME = re.compile(r"^[a-zA-Z_][\w-]{0,79}$")
PATH_NAME = re.compile(r"^(?:[\w-]+)(?:\.[\w-]+)*$")
MAX_SCHEMA_CHARS = 16000
_FORBIDDEN_FIELDS = {"constructor", "__proto__", "prototype"}

_VALIDATORS: dict[str, Any] = {}


class ContractError(ValueError):
    """A schema, a payload or a route violated the pipeline contract."""


class _Missing:
    """``undefined`` — distinct from a JSON ``null``, exactly like the source module."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return "MISSING"


MISSING = _Missing()


def _validator(schema: dict):
    if Draft202012Validator is None:
        raise ContractError("Модуль jsonschema не установлен в окружении Hermes")
    key = json.dumps(schema, sort_keys=True, ensure_ascii=False)
    check = _VALIDATORS.get(key)
    if check is None:
        check = Draft202012Validator(schema)
        if len(_VALIDATORS) > 256:
            _VALIDATORS.clear()
        _VALIDATORS[key] = check
    return check


def schema_of(schema: Any, name: str) -> Optional[dict]:
    """Normalize a user-supplied JSON Schema describing an object, or None when empty."""
    if schema is None or schema == "":
        return None
    if not isinstance(schema, dict):
        raise ContractError(f"{name}: ожидается объект JSON Schema")
    if schema.get("type") and schema.get("type") != "object":
        raise ContractError(f"{name}: схема должна описывать объект")
    if len(json.dumps(schema, ensure_ascii=False)) > MAX_SCHEMA_CHARS:
        raise ContractError(f"{name}: схема слишком велика")
    if Draft202012Validator is None:
        raise ContractError("Требуется jsonschema")
    stack = [schema]
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            for key, value in item.items():
                if key in ("$ref", "$dynamicRef") and isinstance(value, str) and not value.startswith("#"):
                    raise ContractError(f"{name}: внешние ссылки в контракте запрещены")
            stack.extend(item.values())
    normalized = {**schema, "type": "object"}
    try:
        Draft202012Validator.check_schema(normalized)
    except SchemaError as error:  # pragma: no cover - message passthrough
        raise ContractError(f"{name}: {error.message}") from error
    return normalized


def check_contract(schema: Optional[dict], value: Any, label: str) -> None:
    if not schema:
        return
    check = _validator(schema)
    errors = sorted(check.iter_errors(value), key=lambda e: list(e.absolute_path))
    if errors:
        issues = []
        for error in errors[:3]:
            where = ".".join(str(part) for part in error.absolute_path)
            issues.append(f"{where} {error.message}".strip())
        raise ContractError(f"{label}: {'; '.join(issues)}")


def deep_equal(left: Any, right: Any) -> bool:
    """Strict-enough equality: ``True`` never equals ``1``, ``1`` never equals ``"1"``."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(deep_equal(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(deep_equal(a, b) for a, b in zip(left, right))
    return left == right


def read_path(output: Any, path: str) -> Any:
    if path in ("$", ""):
        return output
    value = output
    for part in path.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        else:
            return MISSING
    return value


def edge_options(edge: dict) -> dict:
    """Validate one edge's route options and return them normalized."""
    condition = edge.get("condition") or {}
    if not isinstance(condition, dict):
        raise ContractError("Ожидается объект условия")
    op = condition.get("op") or "always"
    if op not in OPERATORS:
        raise ContractError("Неизвестный тип условия перехода")
    tests_field = op in ("eq", "neq", "exists")
    if tests_field:
        path = condition.get("path")
        if not isinstance(path, str) or len(path) > 200 or not PATH_NAME.match(path):
            raise ContractError("Укажите поле Output для условия перехода")
    if op in ("eq", "neq") and "value" not in condition:
        raise ContractError("Укажите значение для сравнения")
    options: dict[str, Any] = {}
    if op != "always":
        normalized: dict[str, Any] = {"op": op}
        if tests_field:
            normalized["path"] = condition["path"]
        if op in ("eq", "neq"):
            normalized["value"] = condition["value"]
        options["condition"] = normalized

    mapping = edge.get("mapping")
    if mapping is not None:
        if not isinstance(mapping, dict):
            raise ContractError("Сопоставление должно быть объектом JSON")
        if len(mapping) > 50:
            raise ContractError("Сопоставление: не более 50 полей")
        clean: dict[str, str] = {}
        for key, value in mapping.items():
            if (not isinstance(key, str) or not FIELD_NAME.match(key) or key in _FORBIDDEN_FIELDS
                    or not isinstance(value, str) or len(value) > 200
                    or (value != "$" and not PATH_NAME.match(value))):
                raise ContractError("Сопоставление задаётся как поле Input → путь Output")
            clean[key] = value
        if clean:
            options["mapping"] = clean

    if edge.get("feedback") is True:
        try:
            limit = int(edge.get("limit", 2))
        except (TypeError, ValueError) as error:
            raise ContractError("Лимит обратной связи должен быть от 1 до 25") from error
        if not 1 <= limit <= 25:
            raise ContractError("Лимит обратной связи должен быть от 1 до 25")
        options["feedback"] = True
        options["limit"] = limit
    return options


def chosen_edges(edges: Iterable[dict], output: Any) -> list[dict]:
    """Edges whose condition matches ``output``; falls back to the single ``else`` edge."""
    edges = list(edges)
    selected = []
    for edge in edges:
        condition = edge.get("condition")
        if not condition or condition.get("op") == "else":
            continue
        field = read_path(output, condition.get("path", ""))
        if field is MISSING:
            continue
        if condition["op"] == "exists":
            selected.append(edge)
            continue
        equal = deep_equal(field, condition.get("value"))
        if (condition["op"] == "eq") == equal:
            selected.append(edge)
    has_else = any((e.get("condition") or {}).get("op") == "else" for e in edges)
    out = []
    for edge in edges:
        condition = edge.get("condition") or {}
        if not condition or edge in selected:
            out.append(edge)
        elif not selected and has_else and condition.get("op") == "else":
            out.append(edge)
    return out


def input_of(entries: list[tuple[dict, Any]], node: dict, initial: Any) -> Any:
    """Build one block's Input from the edges that fed it (mapping, object merge or raw value)."""
    if not entries:
        return initial
    values: dict[str, Any] = {}
    for edge, output in entries:
        mapping = edge.get("mapping")
        if mapping:
            for name, path in mapping.items():
                value = read_path(output, path)
                if value is MISSING:
                    raise ContractError(
                        f"Input шага «{node.get('name')}»: поле Output «{path}» отсутствует")
                _merge(values, name, value, node)
        elif isinstance(output, dict):
            for key, value in output.items():
                _merge(values, key, value, node)
        else:
            _merge(values, edge.get("from", "input"), output, node)
    return values


def _merge(values: dict, key: str, value: Any, node: dict) -> None:
    if key in values and not deep_equal(values[key], value):
        raise ContractError(
            f"Input шага «{node.get('name')}»: поле «{key}» получило разные значения. "
            "Задайте сопоставление переходов.")
    values[key] = value


def start_input(text: str) -> Any:
    """Run input: a JSON object when the text is one, else ``{"text": ...}``."""
    source = (text or "").strip()
    if not source:
        return {}
    try:
        parsed = json.loads(source, parse_constant=_invalid_constant, object_pairs_hook=_unique)
    except ContractError:
        raise
    except ValueError:
        return {"text": text}
    if isinstance(parsed, dict):
        return parsed
    return {"text": text}


_OUTPUT_TAG = re.compile(r"<output>\s*([\s\S]*?)\s*</output>", re.IGNORECASE)
_FENCE = re.compile(r"(?:^|\n)```(?:json)?[\t ]*\r?\n([\s\S]*?)\r?\n```\s*$", re.IGNORECASE)


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ContractError(f"Output: повторяющееся поле {key}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ContractError(f"Некорректное число JSON: {value}")


def parse_output(text: str, schema: Optional[dict]) -> Any:
    """Read the block's JSON answer: the last trailing ``<output>`` block, else a trailing fence."""
    source = str(text or "").strip()
    matches = list(_OUTPUT_TAG.finditer(source))
    tagged = None
    if matches:
        last = matches[-1]
        if last.end() == len(source):
            tagged = last.group(1)
    fenced = None
    if tagged is None:
        fence = _FENCE.search(source)
        if fence:
            fenced = fence.group(1)
    raw = tagged if tagged is not None else (fenced if fenced is not None else source)
    try:
        data = json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid_constant)
    except ContractError:
        raise
    except ValueError as error:
        raise ContractError(
            "Output: ожидается корректный JSON в последнем блоке <output>…</output>") from error
    check_contract(schema, data, "Output")
    return data
