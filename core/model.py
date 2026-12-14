"""Pipeline document: normalization, validation, templates."""

from __future__ import annotations

import copy
import hashlib
import re
import unicodedata
from typing import Any, Iterable

from .contracts import ContractError, edge_options, schema_of

IDENTIFIER = re.compile(r"^[a-z][a-z0-9_-]{0,59}$")
SLOT = re.compile(r"^(top|right|bottom|left):([1-4])$")
KINDS = ("agent", "enter", "mixer", "result")
MODES = ("start", "comment", "approval")

_RU = ["a", "b", "v", "g", "d", "e", "yo", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p",
       "r", "s", "t", "u", "f", "kh", "ts", "ch", "sh", "shch", "", "y", "", "e", "yu", "ya"]
_ALPHABET = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"


class FlowError(ValueError):
    """A whole-document validation failure."""


def _text(value: Any, limit: int, label: str, required: bool = False) -> str:
    clean = value.strip() if isinstance(value, str) else ""
    if len(clean) > limit or (required and not clean):
        raise FlowError(f"{label}: ожидается {'от 1 до ' if required else 'до '}{limit} символов")
    return clean


def available_command(name: str, existing: Iterable[str]) -> str:
    """Slug for ``@flow/<command>`` — transliterates Cyrillic, dedupes with -2, -3, ..."""
    occupied = {str(item) for item in existing if item}
    transliterated = "".join(
        _RU[_ALPHABET.index(char)] if char in _ALPHABET else char for char in str(name).lower())
    slug = unicodedata.normalize("NFKD", transliterated)
    slug = re.sub(r"[^a-z0-9_-]+", "-", slug)
    slug = re.sub(r"^[^a-z]+|[-_]+$", "", slug)[:55]
    base = slug or "pipeline"
    candidate = base
    number = 2
    while candidate in occupied:
        candidate = f"{base}-{number}"
        number += 1
    return candidate


def _reachable(root: Iterable[str], edges: list[dict], forward: bool = True) -> set[str]:
    seen = set(root)
    changing = True
    while changing:
        changing = False
        for edge in edges:
            a, b = (edge["from"], edge["to"]) if forward else (edge["to"], edge["from"])
            if a in seen and b not in seen:
                seen.add(b)
                changing = True
    return seen


def _topology(nodes: list[dict], edges: list[dict]) -> list[str]:
    forward = [edge for edge in edges if not edge.get("feedback")]
    ordered: list[str] = []
    while len(ordered) < len(nodes):
        nxt = next((node for node in nodes
                    if node["id"] not in ordered
                    and all(edge["to"] != node["id"] or edge["from"] in ordered for edge in forward)), None)
        if nxt is None:
            raise FlowError("В цикле отметьте возвращающую стрелку как «Обратная связь» и задайте лимит")
        ordered.append(nxt["id"])
    return ordered


def normalize_flow(body: dict, allow_dangling: bool = False) -> dict:
    """Validate and normalize a pipeline document (version 2). Returns a fresh dict.

    ``allow_dangling`` keeps genuinely broken graphs fatal (bad ids, contracts, ports) but
    lets blocks that are not yet wired into a ENTER→RESULT route through, reporting them in
    ``flow["warnings"]`` instead. Saving a work-in-progress draft must never fail: the strict
    route check belongs to validate/run, otherwise adding a block and pressing Save loses work.
    """
    if not isinstance(body, dict):
        raise FlowError("Ожидается объект pipeline")
    if body.get("version") not in (2, "2", None):
        raise FlowError("Поддерживается только pipeline версии 2")
    name = _text(body.get("name"), 90, "Название", True)
    command = _text(body.get("command"), 60, "Команда").lower()
    if command and not IDENTIFIER.match(command):
        raise FlowError("Команда начинается с латинской буквы. Допускаются буквы, цифры, дефис и подчёркивание.")

    raw_nodes = body.get("nodes")
    if not isinstance(raw_nodes, list) or not 2 <= len(raw_nodes) <= 40:
        raise FlowError("Добавьте от 2 до 40 блоков")
    raw_edges = body.get("edges") or []
    if not isinstance(raw_edges, list) or len(raw_edges) > 200:
        raise FlowError("Допустимо до 200 связей")

    ids: set[str] = set()
    nodes: list[dict] = []
    for index, raw in enumerate(raw_nodes):
        if not isinstance(raw, dict):
            raise FlowError("Проверьте тип и ID блока")
        node_id = raw.get("id") or ""
        kind = raw.get("kind")
        if not isinstance(node_id, str) or not IDENTIFIER.match(node_id) or node_id in ids or kind not in KINDS:
            raise FlowError("Проверьте тип и ID блока")
        ids.add(node_id)
        title = _text(raw.get("name"), 80, "Название блока", True)
        label = f"блока «{title}»"
        input_schema = schema_of(raw.get("inputSchema"), f"Input {label}")
        output_schema = schema_of(raw.get("outputSchema"), f"Output {label}")
        ports: dict[str, dict] = {}
        if not isinstance(raw.get("ports") or {}, dict):
            raise FlowError(f"Некорректные порты {label}")
        for side, port in (raw.get("ports") or {}).items():
            if not SLOT.match(side) or not isinstance(port, dict) or port.get("direction") not in ("in", "out"):
                raise FlowError(f"Некорректный порт {label}")
            ports[side] = {"direction": port["direction"],
                           "schema": schema_of(port.get("schema"), f"Контракт порта {side} {label}")}
        x = _coord(raw.get("x"), 60 + 270 * (index % 4))
        y = _coord(raw.get("y"), 60 + 210 * (index // 4))
        node = {"id": node_id, "kind": kind, "name": title, "x": x, "y": y,
                "inputSchema": input_schema, "outputSchema": output_schema,
                "ports": ports, "agentId": "", "prompt": ""}
        if kind == "agent":
            profile = _text(raw.get("agentId") or raw.get("profile") or "default", 60, f"Агент {label}")
            if profile and not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,59}$", profile):
                raise FlowError(f"Некорректное имя профиля (бота) {label}")
            provider = _text(raw.get("provider"), 100, f"Провайдер {label}")
            model_id = _text(raw.get("modelId"), 300, f"Модель {label}")
            if bool(provider) != bool(model_id):
                raise FlowError(f"Проверьте модель и провайдер {label}")
            effort = str(raw.get("effort") or "")
            if effort and effort not in ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"):
                raise FlowError(f"Неизвестный уровень effort {label}")
            node.update({"agentId": profile, "provider": provider, "modelId": model_id, "effort": effort,
                         "prompt": _text(raw.get("prompt"), 20000, f"Инструкция {label}", True)})
            group = _text(raw.get("sessionGroup"), 60, "Группа сессии")
            if group:
                if not IDENTIFIER.fullmatch(group):
                    raise FlowError("Группа сессии: используйте латинские буквы нижнего регистра, цифры, дефис и подчёркивание")
                node["sessionGroup"] = group
            if raw.get("confirmBefore") is True:
                node["confirmBefore"] = True
            if raw.get("isolated") is True:
                node["isolated"] = True
            if raw.get("toolsets"):
                names = _text(raw["toolsets"], 500, "Наборы инструментов", True)
                if not re.fullmatch(r"[a-zA-Z0-9_.-]+(?:,[a-zA-Z0-9_.-]+)*", names):
                    raise FlowError("Имена наборов инструментов указываются через запятую")
                node["toolsets"] = names
            if raw.get("cwd"):
                node["cwd"] = _text(raw.get("cwd"), 512, f"Рабочая папка {label}")
        elif kind == "enter":
            if raw.get("mode") not in MODES:
                raise FlowError("Выберите режим USER ENTER")
            node.update({"mode": raw["mode"], "prompt": _text(raw.get("prompt"), 4000, f"Вопрос {label}")})
        nodes.append(node)

    starts = [node for node in nodes if node["kind"] == "enter" and node.get("mode") == "start"]
    finals = [node for node in nodes if node["kind"] == "result"]
    if len(starts) != 1 or not finals:
        raise FlowError("Нужны один начальный USER ENTER и хотя бы один USER RESULT")
    if len({node["agentId"] for node in nodes if node["kind"] == "agent"}) > 12:
        raise FlowError("Цепочка поддерживает до 12 уникальных ботов")

    groups = {}
    for node in nodes:
        group = node.get("sessionGroup")
        if group:
            policy = tuple(node.get(k) for k in ("agentId","modelId","provider","effort","cwd","toolsets","isolated"))
            if groups.setdefault(group, policy) != policy:
                raise FlowError(f"В группе сессии «{group}» должны совпадать профиль, модель, режим, папка и инструменты")
    by_id = {node["id"]: node for node in nodes}
    directions: dict[str, str] = {}
    seen: set[tuple] = set()
    fallbacks: set[str] = set()
    edges: list[dict] = []
    for raw in raw_edges:
        if not isinstance(raw, dict):
            raise FlowError("Некорректная связь")
        source = by_id.get(raw.get("from"))
        target = by_id.get(raw.get("to"))
        if not source or not target or source is target or source["kind"] == "result" or target is starts[0]:
            raise FlowError("Недопустимое направление связи")
        for node, port, direction in ((source, raw.get("fromPort"), "out"), (target, raw.get("toPort"), "in")):
            if not isinstance(port, str) or not SLOT.match(port):
                raise FlowError("Укажите порт от 1 до 4 на стороне блока")
            key = f"{node['id']}/{port}"
            expected = (node["ports"].get(port) or {}).get("direction") or directions.get(key)
            if expected and expected != direction:
                raise FlowError(f"Порт {port} блока «{node['name']}» уже направлен в другую сторону")
            directions[key] = direction
        key = (source["id"], raw.get("fromPort"), target["id"], raw.get("toPort"))
        if key in seen:
            raise FlowError("Связь между этими портами уже существует")
        seen.add(key)
        options = edge_options(raw)
        condition = options.get("condition") or {}
        if condition.get("op") == "else":
            if source["id"] in fallbacks:
                raise FlowError("У блока может быть одна связь «Иначе»")
            fallbacks.add(source["id"])
        try:
            priority = int(raw.get("priority", 100))
        except (TypeError, ValueError) as error:
            raise FlowError("Приоритет связи должен быть от 1 до 999") from error
        if not 1 <= priority <= 999:
            raise FlowError("Приоритет связи должен быть от 1 до 999")
        edge = {"from": source["id"], "to": target["id"],
                "fromPort": raw["fromPort"], "toPort": raw["toPort"], **options,
                "priority": priority,
                "comment": _text(raw.get("comment"), 240, "Комментарий стрелки"),
                "instruction": _text(raw.get("instruction"), 8000, "Дополнительная инструкция стрелки")}
        edges.append(edge)

    order = _topology(nodes, edges)
    forward = _reachable([starts[0]["id"]], edges)
    backward = _reachable([node["id"] for node in finals], edges, forward=False)
    dangling = [node["name"] for node in nodes
                if node["id"] not in forward or node["id"] not in backward]
    if dangling and not allow_dangling:
        raise FlowError(f"Для блока «{dangling[0]}» нужен маршрут от USER ENTER до USER RESULT")

    hard, soft = _route_issues(nodes, edges)
    if hard and not allow_dangling:
        raise FlowError(hard[0])

    flow = {"version": 2, "name": name, "command": command, "nodes": nodes, "edges": edges,
            "order": order, "start": starts[0]["id"],
            "warnings": _warnings(dangling) + (hard if allow_dangling else []) + soft}
    if body.get("id"):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(body["id"])):
            raise FlowError("Некорректный ID цепочки")
        flow["id"] = str(body["id"])
    if body.get("createdAt"):
        flow["createdAt"] = body["createdAt"]
    return flow


def _route_issues(nodes: list[dict], edges: list[dict]) -> tuple[list[str], list[str]]:
    """Statically catch routes the runtime can only reject at step time.

    ``chosen_edges`` keeps every edge without a condition, so a block with two unconditional
    out-edges has no deterministic route *ever*; an unconditional edge next to conditional ones
    breaks the run whenever a condition matches. Mixers pick by priority, so equal priorities
    are the equivalent hazard there.
    """
    hard: list[str] = []
    soft: list[str] = []
    outgoing: dict[str, list[dict]] = {}
    for edge in edges:
        outgoing.setdefault(edge["from"], []).append(edge)
    for node in nodes:
        out = outgoing.get(node["id"]) or []
        if len(out) < 2:
            continue
        label = f"блока «{node['name']}»"
        if node["kind"] == "mixer":
            priorities = [edge.get("priority", 100) for edge in out]
            duplicates = sorted({value for value in priorities if priorities.count(value) > 1})
            if duplicates:
                hard.append(f"Mixer выбирает по приоритету, а у {label} повторяются приоритеты "
                            f"{', '.join(str(value) for value in duplicates)} — задайте разные.")
            continue
        tests = [edge["condition"] for edge in out if edge.get("condition")]
        if len(set(map(repr, tests))) < len(tests):
            hard.append(f"Для {label} повторяется условие перехода")
        always = [edge for edge in out if not (edge.get("condition") or {}).get("op")
                  or (edge.get("condition") or {}).get("op") == "always"]
        if len(always) >= 2:
            targets = ", ".join(f"«{edge['to']}»" for edge in always)
            hard.append(f"Неоднозначный маршрут для «{node['name']}»: {len(always)} безусловные "
                        f"связи ({targets}). Задайте условия или используйте Mixer.")
        elif len(always) == 1:
            hard.append(f"У {label} есть безусловная связь вместе с условными — когда условие "
                        f"сработает, маршрут станет неоднозначным.")
    return hard, soft


def _warnings(dangling: list[str]) -> list[str]:
    if not dangling:
        return []
    names = ", ".join(f"«{name}»" for name in dangling[:5])
    tail = f" и ещё {len(dangling) - 5}" if len(dangling) > 5 else ""
    return [f"Вне маршрута: {names}{tail} — цепочку нельзя запустить, пока блоки не соединены"]


def _coord(value: Any, fallback: int) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    if number != number:  # NaN
        return fallback
    return int(min(8000, max(28, round(number))))


def flow_digest(flow: dict) -> str:
    payload = {key: flow.get(key) for key in ("version", "name", "command", "nodes", "edges")}
    return hashlib.sha256(repr(payload).encode("utf-8")).hexdigest()[:16]


BRANCH_TEMPLATE: dict = {
    "version": 2,
    "name": "Boss · Reviewer · Executor",
    "command": "boss-review",
    "nodes": [
        {"id": "start", "kind": "enter", "name": "Запрос пользователя", "x": 44, "y": 62,
         "ports": {}, "mode": "start", "prompt": ""},
        {"id": "boss", "kind": "agent", "name": "Boss · постановка", "x": 325, "y": 62, "ports": {},
         "agentId": "default", "provider": "", "modelId": "", "effort": "",
         "prompt": "Используй Input (JSON) как текущую задачу. Сформулируй цель и критерии приёмки.",
         "outputSchema": {"type": "object", "properties": {"goal": {"type": "string"},
                                                          "criteria": {"type": "string"}},
                          "required": ["goal", "criteria"]}},
        {"id": "review", "kind": "agent", "name": "Reviewer · план", "x": 606, "y": 62, "ports": {},
         "agentId": "default", "provider": "", "modelId": "", "effort": "",
         "prompt": "Используй Input (JSON) как текущую задачу. Составь план исполнения. Сохрани цель и критерии.",
         "inputSchema": {"type": "object", "properties": {"goal": {"type": "string"},
                                                          "criteria": {"type": "string"}},
                         "required": ["goal", "criteria"]},
         "outputSchema": {"type": "object", "properties": {"goal": {"type": "string"},
                                                          "criteria": {"type": "string"},
                                                          "plan": {"type": "string"}},
                          "required": ["goal", "criteria", "plan"]}},
        {"id": "execute", "kind": "agent", "name": "Executor", "x": 887, "y": 62, "ports": {},
         "agentId": "default", "provider": "", "modelId": "", "effort": "",
         "prompt": "Используй Input (JSON) как текущую задачу. Выполни план. Сохрани цель, критерии и план. "
                   "Если есть комментарий пользователя, учти его при доработке.",
         "inputSchema": {"type": "object", "properties": {"goal": {"type": "string"},
                                                          "criteria": {"type": "string"},
                                                          "plan": {"type": "string"}},
                         "required": ["goal", "criteria", "plan"]},
         "outputSchema": {"type": "object", "properties": {"goal": {"type": "string"},
                                                          "criteria": {"type": "string"},
                                                          "plan": {"type": "string"},
                                                          "result": {"type": "string"},
                                                          "evidence": {"type": "string"}},
                          "required": ["goal", "criteria", "plan", "result", "evidence"]}},
        {"id": "approval", "kind": "enter", "name": "Согласование", "x": 887, "y": 307, "ports": {},
         "mode": "approval", "prompt": "Согласовать результат исполнителя или вернуть на доработку?"},
        {"id": "mixer", "kind": "mixer", "name": "Выбор маршрута", "x": 606, "y": 307, "ports": {}},
        {"id": "verify", "kind": "agent", "name": "Reviewer · проверка", "x": 325, "y": 307, "ports": {},
         "agentId": "default", "provider": "", "modelId": "", "effort": "",
         "prompt": "Используй Input (JSON) как текущую задачу. Сверь результат с критериями и доказательствами. "
                   "Сохрани результат, доказательства и своё заключение.",
         "inputSchema": {"type": "object", "properties": {"goal": {"type": "string"},
                                                          "criteria": {"type": "string"},
                                                          "plan": {"type": "string"},
                                                          "result": {"type": "string"},
                                                          "evidence": {"type": "string"}},
                         "required": ["goal", "criteria", "plan", "result", "evidence"]},
         "outputSchema": {"type": "object", "properties": {"result": {"type": "string"},
                                                          "evidence": {"type": "string"},
                                                          "review": {"type": "string"}},
                          "required": ["result", "evidence", "review"]}},
        {"id": "final", "kind": "agent", "name": "Boss · ответ", "x": 44, "y": 307, "ports": {},
         "agentId": "default", "provider": "", "modelId": "", "effort": "",
         "prompt": "Используй Input (JSON) как текущую задачу. Подготовь окончательный ответ на основе "
                   "заключения Reviewer.",
         "inputSchema": {"type": "object", "properties": {"result": {"type": "string"},
                                                          "evidence": {"type": "string"},
                                                          "review": {"type": "string"}},
                         "required": ["result", "evidence", "review"]}},
        {"id": "result", "kind": "result", "name": "Итоговый ответ", "x": 44, "y": 502, "ports": {}},
    ],
    "edges": [
        {"from": "start", "to": "boss", "fromPort": "right:2", "toPort": "left:2", "priority": 100,
         "comment": "Задание", "instruction": ""},
        {"from": "boss", "to": "review", "fromPort": "right:2", "toPort": "left:2", "priority": 100,
         "comment": "Критерии", "instruction": ""},
        {"from": "review", "to": "execute", "fromPort": "right:2", "toPort": "left:2", "priority": 100,
         "comment": "План работы", "instruction": ""},
        {"from": "execute", "to": "approval", "fromPort": "bottom:2", "toPort": "top:2", "priority": 100,
         "comment": "Результат", "instruction": ""},
        {"from": "approval", "to": "mixer", "fromPort": "left:2", "toPort": "right:2", "priority": 100,
         "comment": "Решение", "instruction": ""},
        {"from": "mixer", "to": "verify", "fromPort": "left:2", "toPort": "right:2", "priority": 10,
         "comment": "Согласовано",
         "condition": {"op": "eq", "path": "approved", "value": True}, "instruction": ""},
        {"from": "mixer", "to": "execute", "fromPort": "top:3", "toPort": "bottom:1", "priority": 20,
         "comment": "На доработку", "feedback": True, "limit": 2,
         "condition": {"op": "eq", "path": "approved", "value": False},
         "instruction": "Учти комментарий пользователя и исправь результат."},
        {"from": "verify", "to": "final", "fromPort": "left:2", "toPort": "right:2", "priority": 100,
         "comment": "Проверено", "instruction": ""},
        {"from": "final", "to": "result", "fromPort": "bottom:2", "toPort": "top:2", "priority": 100,
         "comment": "Ответ пользователю", "instruction": ""},
    ],
}

BLANK_TEMPLATE: dict = {
    "version": 2,
    "name": "Новый pipeline",
    "command": "",
    "nodes": [
        {"id": "start", "kind": "enter", "name": "Запрос пользователя", "x": 44, "y": 62,
         "ports": {}, "mode": "start", "prompt": ""},
        {"id": "result", "kind": "result", "name": "Итоговый ответ", "x": 348, "y": 62, "ports": {}},
    ],
    "edges": [{"from": "start", "to": "result", "fromPort": "right:2", "toPort": "left:2",
               "priority": 100, "comment": "", "instruction": ""}],
}


def template(kind: str = "branch") -> dict:
    return copy.deepcopy(BRANCH_TEMPLATE if kind == "branch" else BLANK_TEMPLATE)
