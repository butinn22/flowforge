"""Static visualization: SVG of a chain, optional run overlay, standalone HTML export."""

from __future__ import annotations

import html
import json
from typing import Any, Optional

WIDTH, HEIGHT = 202, 96
SIDES = ("top", "right", "bottom", "left")
KIND_LABEL = {"enter": "USER ENTER", "result": "USER RESULT", "agent": "АГЕНТ", "mixer": "MIXER"}
KIND_COLOR = {"enter": "#7ccadf", "result": "#8cddaa", "agent": "#a694f9", "mixer": "#e9ba78"}
KIND_FILL = {"enter": "#172b38", "result": "#1c322c", "agent": "#24203b", "mixer": "#382b28"}


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _point(node: dict, port: str) -> tuple[float, float, float, float]:
    try:
        side, number = str(port).split(":")
        ratio = int(number) / 5
    except (ValueError, TypeError):
        side, ratio = "right", 0.5
    x, y = float(node.get("x") or 0), float(node.get("y") or 0)
    if side == "top":
        return x + WIDTH * ratio, y, 0, -1
    if side == "bottom":
        return x + WIDTH * ratio, y + HEIGHT, 0, 1
    if side == "left":
        return x, y + HEIGHT * ratio, -1, 0
    return x + WIDTH, y + HEIGHT * ratio, 1, 0


def _curve(node_a: dict, port_a: str, node_b: dict, port_b: str) -> str:
    x, y, ax, ay = _point(node_a, port_a)
    u, v, bx, by = _point(node_b, port_b)
    reach = max(43, min(190, (abs(x - u) + abs(y - v)) * 0.43))
    controls = [x + ax * reach, y + ay * reach, u + bx * reach, v + by * reach]
    return f"M {x:.0f} {y:.0f} C {controls[0]:.0f} {controls[1]:.0f} {controls[2]:.0f} {controls[3]:.0f} {u:.0f} {v:.0f}", (x, y, u, v)


def _label_of(edge: dict) -> str:
    condition = edge.get("condition") or {}
    op = condition.get("op")
    if op == "else":
        shown = "Иначе"
    elif op == "exists":
        shown = f"{condition.get('path')} задано"
    elif op == "eq":
        shown = f"{condition.get('path')} = {json.dumps(condition.get('value'), ensure_ascii=False)}"
    elif op == "neq":
        shown = f"{condition.get('path')} ≠ {json.dumps(condition.get('value'), ensure_ascii=False)}"
    else:
        shown = ""
    parts = [edge.get("comment") or "", shown, f"до {edge.get('limit')} повторов" if edge.get("feedback") else ""]
    label = " · ".join(part for part in parts if part)
    return label[:46] + "…" if len(label) > 46 else label


def svg(flow: dict, run: Optional[dict] = None, *, max_width: int = 1400) -> str:
    nodes = flow.get("nodes") or []
    edges = flow.get("edges") or []
    by_id = {node["id"]: node for node in nodes}
    width = max([780] + [int(node.get("x") or 0) + WIDTH + 70 for node in nodes])
    height = max([320] + [int(node.get("y") or 0) + HEIGHT + 60 for node in nodes])

    visited: dict[str, str] = {}
    used_edges: dict[tuple, int] = {}
    current_node = ""
    if run:
        for step in run.get("steps") or []:
            status = step.get("status")
            visited[step.get("nodeId", "")] = "#e08a8a" if status == "failed" else "#8cddaa"
            route = step.get("route") or {}
            if route:
                used_edges[(step.get("nodeId"), route.get("toId"))] = used_edges.get(
                    (step.get("nodeId"), route.get("toId")), 0) + 1
        current_node = run.get("current") or ""

    parts = [
        f'<svg class="ff-svg" viewBox="0 0 {width} {height}" width="100%" '
        f'style="max-width:{min(max_width, width)}px" xmlns="http://www.w3.org/2000/svg" role="img" '
        f'aria-label="{_esc(flow.get("name") or "pipeline")}">',
        '<defs>'
        '<marker id="ff-tip" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" '
        'orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#a095cd"/></marker>'
        '<marker id="ff-back-tip" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" '
        'orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#e6ad68"/></marker>'
        '<marker id="ff-live-tip" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" '
        'orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#8cddaa"/></marker>'
        '</defs>',
    ]

    for index, edge in enumerate(edges):
        source, target = by_id.get(edge.get("from")), by_id.get(edge.get("to"))
        if not source or not target:
            continue
        path, (x, y, u, v) = _curve(source, edge.get("fromPort"), target, edge.get("toPort"))
        feedback = bool(edge.get("feedback"))
        walked = used_edges.get((edge.get("from"), edge.get("to")), 0)
        color = "#8cddaa" if walked else ("#e6ad68" if feedback else "#a095cd")
        marker = "ff-live-tip" if walked else ("ff-back-tip" if feedback else "ff-tip")
        dash = ' stroke-dasharray="6 5"' if feedback else ""
        label = _label_of(edge)
        parts.append(
            f'<g class="ff-edge"><title>{_esc(source.get("name"))} → {_esc(target.get("name"))}'
            f'{(" · " + _esc(label)) if label else ""}</title>'
            f'<path d="{path}" fill="none" stroke="{color}" stroke-width="{3 if walked else 2}"{dash} '
            f'marker-end="url(#{marker})"/>')
        if label:
            mid_x, mid_y = (x + u) / 2, (y + v) / 2 - 8
            parts.append(
                f'<text x="{mid_x:.0f}" y="{mid_y:.0f}" text-anchor="middle" fill="{color}" '
                f'font-size="11" stroke="#111322" stroke-width="4" paint-order="stroke">{_esc(label)}</text>')
        if walked:
            parts.append(f'<text x="{(x + u) / 2:.0f}" y="{(y + v) / 2 + 14:.0f}" text-anchor="middle" '
                         f'fill="#8cddaa" font-size="10" stroke="#111322" stroke-width="4" '
                         f'paint-order="stroke">×{walked}</text>')
        parts.append("</g>")

    for node in nodes:
        x, y = int(node.get("x") or 0), int(node.get("y") or 0)
        kind = node.get("kind") or "agent"
        accent = KIND_COLOR.get(kind, "#a694f9")
        fill = KIND_FILL.get(kind, "#24203b")
        border = accent
        if node["id"] in visited:
            border = visited[node["id"]]
        width_border = 2.5 if node["id"] == current_node else 1
        subtitle = ""
        if kind == "agent":
            subtitle = node.get("agentId") or "default"
            if node.get("modelId"):
                subtitle += f" · {node['modelId']}"
        elif kind == "enter":
            subtitle = {"start": "вход из чата", "comment": "комментарий", "approval": "согласование"}.get(
                node.get("mode") or "", "")
        contracts = " → ".join(name for name, present in
                               (("Input", node.get("inputSchema")), ("Output", node.get("outputSchema")))
                               if present)
        parts.append(
            f'<g class="ff-node ff-{kind}"><title>{_esc(node.get("name"))}'
            f'{(" · " + _esc(contracts)) if contracts else ""}</title>'
            f'<rect x="{x}" y="{y}" width="{WIDTH}" height="{HEIGHT}" rx="11" fill="{fill}" '
            f'stroke="{border}" stroke-width="{width_border}"/>'
            f'<text x="{x + 16}" y="{y + 28}" fill="{accent}" font-size="10" letter-spacing="0.4">'
            f'{_esc(KIND_LABEL.get(kind, kind))}</text>'
            f'<text x="{x + 16}" y="{y + 50}" fill="#e6e3f5" font-size="13" font-weight="600">'
            f'{_esc(_clip(node.get("name") or "", 22))}</text>'
            f'<text x="{x + 16}" y="{y + 68}" fill="#9d9ab8" font-size="10">'
            f'{_esc(_clip(subtitle, 26))}</text>'
            + (f'<text x="{x + 16}" y="{y + 86}" fill="#7e7b99" font-size="9">{_esc(contracts)}</text>'
               if contracts else "") + "</g>")

    parts.append("</svg>")
    return "".join(parts)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def html_page(flow: dict, run: Optional[dict] = None, title: str = "") -> str:
    """Standalone HTML artifact: the diagram plus run summary and step table."""
    rows = []
    for step in (run or {}).get("steps") or []:
        route = step.get("route") or {}
        arrow = f" ↶ {route.get('to')}" if route.get("feedback") else (f" → {route.get('to')}" if route.get("to") else "")
        rows.append(
            f"<tr><td>{step.get('index')}</td><td>{_esc(step.get('node'))}</td>"
            f"<td>{_esc(step.get('status'))}{_esc(arrow)}</td>"
            f"<td><code>{_esc(json.dumps(step.get('output'), ensure_ascii=False)[:220])}</code></td></tr>")
    status = (run or {}).get("status") or ""
    heading = title or flow.get("name") or "FlowForge"
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>{_esc(heading)}</title>
<style>
:root{{color-scheme:dark}}
body{{margin:0;padding:24px;background:#111322;color:#e6e3f5;
  font:14px/1.5 ui-sans-serif,system-ui,"Segoe UI",sans-serif}}
h1{{font-size:18px;margin:0 0 4px}}
h2{{font-size:14px;margin:22px 0 8px;color:#bdb7dd}}
.meta{{color:#8e8aa8;font-size:12px;margin-bottom:16px}}
.card{{border:1px solid #2d3049;border-radius:12px;background:#15182a;padding:10px;overflow:auto}}
table{{border-collapse:collapse;width:100%;font-size:12px}}
th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid #262a3f;vertical-align:top}}
th{{color:#8e8aa8;font-weight:500}}
code{{font-family:ui-monospace,monospace;color:#c3b4eb;word-break:break-word}}
.legend{{display:flex;gap:14px;flex-wrap:wrap;color:#8e8aa8;font-size:12px;margin-top:10px}}
.dot{{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:5px}}
</style></head><body>
<h1>{_esc(heading)}</h1>
<div class="meta">command <code>@flow/{_esc(flow.get('command') or '—')}</code> · блоков {len(flow.get('nodes') or [])}
 · связей {len(flow.get('edges') or [])}{(' · прогон ' + _esc(status)) if status else ''}</div>
<div class="card">{svg(flow, run)}</div>
<div class="legend">
 <span><i class="dot" style="background:#a694f9"></i>агент</span>
 <span><i class="dot" style="background:#7ccadf"></i>ввод пользователя</span>
 <span><i class="dot" style="background:#8cddaa"></i>результат / пройдено</span>
 <span><i class="dot" style="background:#e9ba78"></i>mixer / обратная связь</span>
</div>
{f'<h2>Шаги прогона</h2><div class="card"><table><tr><th>#</th><th>Блок</th><th>Статус</th><th>Output</th></tr>{"".join(rows)}</table></div>' if rows else ''}
{f'<h2>Итог</h2><div class="card"><code>{_esc(json.dumps((run or {}).get("result"), ensure_ascii=False, indent=1))}</code></div>' if (run or {}).get("result") else ''}
{f'<h2>Ошибка</h2><div class="card"><code>{_esc((run or {}).get("error"))}</code></div>' if (run or {}).get("error") else ''}
</body></html>"""
