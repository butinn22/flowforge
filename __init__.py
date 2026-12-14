"""FlowForge — visual agent chains (pipelines) with JSON contracts.

Port of the OMP Workbench ``#flows`` module: a canvas builder plus a runtime that
matches each block against a JSON Schema contract, routes on the output fields,
supports feedback loops with limits, and logs every hop.

Layout::

    plugin.yaml            manifest (tools + config schema)
    __init__.py            register(ctx): tools, skill
    core/contracts.py      JSON Schema validation, conditions, contract passing
    core/model.py          normalize/validate a v2 pipeline document
    core/store.py          flows + runs on disk (plugin-data/flowforge)
    core/engine.py         resumable run state machine, spawns hermes per block
    core/diagram.py        static SVG/HTML rendering of a chain
    dashboard/plugin_api.py  /api/plugins/flowforge/* (builder UI + REST)
    desktop/plugin.js      desktop app page /flowforge
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_PLUGIN_DIR = Path(__file__).resolve().parent


def _tools():
    from .core import tools as flow_tools
    return flow_tools


def register(ctx) -> None:
    tools = _tools()
    toolset = "flowforge"
    for name, spec in tools.TOOLS.items():
        handler, description, properties, required = spec
        parameters = {"type": "object", "properties": properties}
        if required:
            parameters["required"] = required
        ctx.register_tool(
            name=name,
            toolset=toolset,
            handler=handler,
            description=description,
            schema={"name": name, "description": description, "parameters": parameters},
            emoji="\U0001f9ec",
        )
    if hasattr(ctx, "register_system_prompt_section"):
        ctx.register_system_prompt_section("flowforge.chat",
            "For explicit @flow/<command> requests, call flow_run with flow_id=<command> and input=the task. "
            "Omit wait_seconds for interactive questions. Never approve a pipeline step on the user's behalf. "
            "On waiting, show the question and wait for an explicit human reply. "
            "To reattach call flow_runs with run_id, follow=true and full=false.")
    skill = _PLUGIN_DIR / "skills" / "flowforge" / "SKILL.md"
    if skill.exists():
        try:
            ctx.register_skill(
                "flowforge", skill,
                description="Build and run FlowForge agent chains: contracts, routing, feedback, visual builder.",
            )
        except Exception:  # a skill clash must never take the tools down
            logger.warning("flowforge: could not register skill", exc_info=True)
    try:
        ctx.register_command(
            "flow", handler=tools.slash_command, args_hint="[list|run <имя> <вход>|show <имя>|runs]",
            description="FlowForge: цепочки агентов — список, запуск, схема, прогоны",
        )
    except Exception:  # /flow may already be claimed by another plugin or a built-in
        logger.warning("flowforge: could not register /flow command", exc_info=True)
    logger.debug("flowforge: registered %d tools", len(tools.TOOLS))
