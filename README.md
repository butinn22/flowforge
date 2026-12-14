# FlowForge for Hermes Agent

[Русский](README.ru.md) · [Guide in Russian](docs/guide.ru.md) · [Example workflows](examples/) · [MIT License](LICENSE)

Build a multi-agent workflow on a canvas, then run it from Hermes chat. Define the JSON each step must return, route results to another agent, and pause for a person to review the work.

![FlowForge visual editor showing a planning agent, reviewer, executor and an approval loop](docs/screenshots/editor.png)

*The bundled editor uses Russian labels. These screenshots show a local demo with simulated agent responses.*

## How a workflow runs

The **Boss → Reviewer → Executor** template starts with a task. The first agent defines acceptance criteria, the second drafts a plan, and the executor returns a result with evidence. You can approve the draft or send it back with a comment. The template allows two revisions. A reviewer checks the accepted work before the final response.

- Drag blocks onto the canvas, connect ports, and set conditions and priorities on the links.
- Validate inputs and outputs with JSON Schema. Map output fields into the next step or carry selected values through unchanged.
- Pick a Hermes profile, model, toolsets and working directory per agent. Resume a session when a branch returns to a previous step.
- Inspect the run history, answer questions, retry a failed step, or export the route as an SVG or standalone HTML diagram.

<table>
<tr><th>Input and output contracts</th><th>Human approval</th></tr>
<tr><td width="67%"><img src="docs/screenshots/contracts.png" alt="Schema editor for an agent block"></td><td width="33%"><img src="docs/screenshots/approval.png" alt="Review the output, approve it, or request a revision"></td></tr>
</table>

## Install

Use [Hermes Agent](https://github.com/NousResearch/hermes-agent) with plugin support. The manifest declares Hermes 0.23.0 or newer. Registration and tests were checked on Hermes Agent 1.0.0. Agent steps use the local Hermes CLI and the model provider configured in your profile.

```sh
hermes plugins install butinn22/flowforge --enable
hermes plugins doctor flowforge --ci
```

Review the dependency prompt, restart Hermes and open **FlowForge** in `hermes dashboard`. The backend and dashboard tab are bundled. The separate Desktop extension adds the sidebar entry, chat run cards and `@flow/` mentions.

### Hermes Desktop

Copy the prebuilt extension after installing the plugin. Use the same Hermes home for both components. If you use a custom home or a separate profile, set `HERMES_HOME` to its directory first.

**macOS and Linux**

```sh
home_dir="${HERMES_HOME:-$HOME/.hermes}"
mkdir -p "$home_dir/desktop-plugins/flowforge"
cp "$home_dir/plugins/flowforge/desktop-plugin/plugin.js" "$home_dir/desktop-plugins/flowforge/plugin.js"
```

**Windows PowerShell**

```powershell
$hermesDir = if ($env:HERMES_HOME) { $env:HERMES_HOME } else { Join-Path $env:LOCALAPPDATA 'hermes' }
$dest = Join-Path $hermesDir 'desktop-plugins/flowforge'
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item -LiteralPath "$hermesDir/plugins/flowforge/desktop-plugin/plugin.js" -Destination "$dest/plugin.js"
```

Restart Desktop after installing the backend. Repeat the copy after upgrading. For a Desktop-only refresh use **Reload desktop plugins** in the command palette.

## First run

1. Open FlowForge and click **Шаблон** (Template). Set **Команда** to `boss-review`.
2. Open each agent block to check its profile, prompt and tools. Use a test folder. Enable confirmation before any step that may change files.
3. Click **Проверить схему** (Validate) and **Сохранить** (Save).
4. In Hermes chat, send the command below. Review the draft when the run pauses.

```text
/flow run boss-review Write a two-sentence invitation to a Python workshop. Use no files or shell commands.
```

In Desktop you can also start the message with `@flow/boss-review`. To check the editor without calling a model, use **+ Новая** (New), keep the direct input → result connection and run it with a short test message.

| Chat command | Purpose |
|---|---|
| `/flow list` · `/flow show boss-review` | List saved workflows or inspect one |
| `/flow runs` · `/flow status <id>` | Find the run ID and current step |
| `/flow answer <id> <text>` | Respond to a clarification |
| `/flow approve <id>` · `/flow revise <id> <comment>` | Approve or request changes |
| `/flow cancel <id>` · `/flow retry <id>` | Stop or retry after checking previous effects |

## Permissions and data

Only run workflows you trust. Agent steps can use your configured provider, incur charges and access tools under your Hermes permissions. Skipping profile instructions does not create a filesystem sandbox. Cancelling cannot undo earlier actions. The [advanced example](examples/boss-review-deepseek.json) uses DeepSeek and asks for permission before running its file and terminal step.

Workflows and runs live under `plugin-data/flowforge/` in the active Hermes home. Logs and exported diagrams may include user input, model responses, paths and session metadata. Keep them private. Review workflow JSON before sharing. Credentials belong in your Hermes configuration.

## Development

Clone into a directory named `flowforge`. The Python package and worker use that name. The dashboard sources are in [dashboard/ui](dashboard/ui/) and the desktop host is in [desktop-plugin/plugin.template.js](desktop-plugin/plugin.template.js).

```sh
node build-desktop.mjs
python -m unittest discover -s tests -v
hermes plugins doctor . --ci
```

The build writes the bundled document and desktop JavaScript inside this checkout. Add `--install` to also copy it to the active Hermes home. Run the suite with the Hermes Python environment for native form coverage. In a standalone Python environment install `psutil` and `fastapi` alongside the dependencies in [plugin.yaml](plugin.yaml). The two native form tests require Hermes.

To exercise both sandboxed frames, install Playwright and the HTTP test client, then run the browser test.

```sh
python -m pip install playwright httpx
python -m playwright install chromium
python tests/check_desktop.py
```

The optional `tests/live_smoke.py` uses real model calls and automatically approves the example's executor. Inspect the script and workflow before running it in a disposable environment.

FlowForge adapts the visual workflow module from OMP Workbench for Hermes. Distributed under the [MIT License](LICENSE).
