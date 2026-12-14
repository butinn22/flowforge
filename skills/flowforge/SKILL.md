---
name: flowforge
description: "Build/run FlowForge agent chains: contracts, routing, feedback, canvas."
version: 1.1.0
---

# FlowForge — цепочки агентов с контрактами

Pipeline = блоки (`agent` / `enter` / `mixer` / `result`), связи с условиями, JSON-контракты
на Input/Output, обратная связь с лимитом. Визуальный редактор: страница **FlowForge** в
приложении (`/flowforge`) или `GET /api/plugins/flowforge/ui`.

## Прогоны

Для запроса @flow/<имя> вызови flow_run с flow_id=<имя> и текстом задачи. Не запускай повторно при статусе running. Используй flow_runs с run_id и full=false. При waiting покажи пользователю pending.input.questions или pending.input.result и запроси ответ. Не одобряй результат самостоятельно. Для flow_resume передай run_id, step_index из pending.stepIndex и answer в виде объекта с полем answer для уточнения или approved и comment для согласования. flow_control позволяет отменить прогон или вручную повторить ошибочный шаг после проверки последствий.

Для живого прогресса используй flow_runs с run_id и follow=true. Если mode=permission, запроси у пользователя решение в карточке Desktop или через /flow approve <id>. Не вызывай flow_resume для выдачи разрешения. Отказ от формы оставляет вопрос открытым. Уточнения и разрешения привязаны к текущему stepIndex. Перед повтором шага проверь последствия предыдущей попытки.

Для блока с побочными эффектами используй confirmBefore=true. Поля Output с x-flowforge-from-input=true в properties копируются движком из Input. Для прямого запуска пользователем из чата подходит /flow run <имя> <задача>.

При возврате на блок автоматически сохраняется его сессия внутри прогона. Для общей истории нескольких блоков задай им одинаковую sessionGroup и одинаковую политику запуска. Для независимого от планировщика проверяющего оставь группу пустой. Параметр isolated=true отключает автоподстановку памяти и правил, toolsets задаёт доступные наборы инструментов через запятую.

## Документ цепочки

```json
{
  "version": 2, "name": "Boss · Reviewer · Executor", "command": "boss-review",
  "nodes": [
    {"id": "start", "kind": "enter", "name": "Запрос", "x": 44, "y": 62, "mode": "start", "prompt": ""},
    {"id": "boss", "kind": "agent", "name": "Boss", "x": 325, "y": 62,
     "agentId": "default", "modelId": "", "provider": "", "effort": "",
     "prompt": "Сформулируй цель и критерии приёмки.",
     "outputSchema": {"type": "object", "properties": {"goal": {"type": "string"}, "criteria": {"type": "string"}},
                      "required": ["goal", "criteria"]}},
    {"id": "result", "kind": "result", "name": "Итог", "x": 606, "y": 62}
  ],
  "edges": [
    {"from": "start", "to": "boss", "fromPort": "right:2", "toPort": "left:2", "priority": 100},
    {"from": "boss", "to": "result", "fromPort": "right:2", "toPort": "left:2", "priority": 100}
  ]
}
```

Правила (проверяет `flow_save`/`flow_validate`):

- id блоков: `^[a-z][a-z0-9_-]{0,59}$`, 2…40 блоков, ≤200 связей.
- Ровно один `enter` с `mode:"start"` и хотя бы один `result`; каждый блок лежит на маршруте
  start → result.
- Порт: `top|right|bottom|left` + `:1..4`. Один порт — одно направление (`in`/`out`).
  Контракт порта: `node.ports["right:2"] = {"direction":"out","schema":{...}}`.
- `condition`: `{"op":"always|eq|neq|exists|else","path":"a.b","value":...}`. Путь — по Output
  блока-источника. `else` — один на блок. Условию нужен `outputSchema` у источника.
- `feedback: true` + `limit` (1…25) превращает связь в цикл; без этого метки документ невалиден.
- `mapping` — `{"InputField": "output.path"}` (или `"$"` — весь Output) вместо авто-слияния.
- `instruction` на связи добавляется агенту следующего блока как дополнительное требование.
- `mixer` нужен, когда из блока выходят несколько связей: выбирается по `priority` (1 — высший).

## Инструменты

| Инструмент | Что делает |
|---|---|
| `flow_list` | список цепочек и последних прогонов |
| `flow_get` | документ цепочки (или `flow_id:"template"` — шаблон Boss/Reviewer/Executor) |
| `flow_save` | валидировать и сохранить; вернёт `id` и `@flow/<command>` |
| `flow_validate` | проверить документ, не сохраняя |
| `flow_run` | запустить (`flow_id` или inline `flow`, `input`, `wait_seconds`) |
| `flow_resume` | ответить на шаг USER ENTER и продолжить (`answer`: объект) |
| `flow_runs` | лог прогона по `run_id` / список прогонов |
| `flow_diagram` | HTML-артефакт схемы (можно с наложением прогона: `run_id`) |

## Как исполняется шаг

1. Input блока проверяется по `inputSchema`, собирается из Output предыдущих блоков
   (`mapping` → слияние объектов → скаляр).
2. `agent`: запускается `hermes [-p <agentId>] chat --query-file - --format text -Q
   [--max-turns N] [-m modelId --provider provider] [--reasoning effort]` в рабочей папке
   плагина. Агенту передаётся `prompt` + `Input (JSON)` + требования маршрута + инструкция
   вывести один блок `<output>{…}</output>`.
3. Ответ парсится (последний `<output>` или ```json в конце) и проверяется по
   `outputSchema` и схеме порта.
4. Маршрут выбирается по условиям связей; для `mixer` — по приоритету. Неоднозначность и
   отсутствие маршрута — ошибка прогона.
5. `enter` с `mode:"comment"|"approval"` останавливает прогон (`status:"waiting"`,
   `pending.prompt`). Ответ — `flow_resume`: согласование = `{"approved":true|false,"comment":"…"}`.
6. Лимит — 100 шагов, обратная связь не больше `limit` на связь.

## Практика

- Пишите контракты узкими: агент возвращает только нужные поля, остальное теряется в JSON-блоке.
- Для «доработки» используйте `feedback` на связь возврата и `instruction` вида
  «Учти комментарий пользователя и исправь результат».
- Проверяйте маршруты `flow_validate` до запуска: цикл без `feedback` ловится там.
- Дефолтные таймаут шага (900 с) и `--max-turns` (60) настраиваются в Settings → Plugins → FlowForge.
- Прогон живёт в фоне: `flow_run` с `wait_seconds` вернёт срез, дальше — `flow_runs`.

## Подводные камни (проверено на живом приложении)

- **`/flow` отвечает `unsupported_command` — плагин не включён в ЭТОМ профиле.** Команды плагинов
  регистрируются из `profiles/<профиль>/plugins/` и `plugins.enabled` конфига профиля;
  `~/.hermes/plugins/flowforge` другие профили не обслуживает. Лечение: скопировать каталог плагина
  в `profiles/<профиль>/plugins/flowforge` и выполнить
  `HERMES_HOME=<home профиля> hermes plugins enable flowforge` — команда правит конфиг и дёргает у
  гейтвея `reload-plugins`, так что `/flow` жив сразу (tools и system prompt — со следующей сессии).
- **Данные плагина тоже по-профильные.** `plugin_data_dir` резолвит `get_hermes_home()`, поэтому в
  чужом профиле `/flow` покажет пустой список: `flows.json` лежит в `plugin-data/flowforge` своего home.
  Нужен тот же набор цепочек — копировать `flows.json` (или junction на каталог), иначе правки в двух
  хранилищах разъедутся.
- **Страница живёт в песочнице** (`sandbox="allow-scripts allow-downloads"`). Нативная
  отправка формы там запрещена: браузер пишет `Blocked form submission … 'allow-forms' is not
  set`, и любая кнопка внутри `<form method="dialog">` молча не срабатывает. Поэтому диалоги
  коммитят по `click` (`submit.type = 'button'`), а не по submit. Не возвращай submit-кнопку.
- **Тестируй в песочнице, а не в обычном фрейме.** Проверка в незапесоченном iframe проходит
  даже когда в приложении всё мертво. Артефакт для теста — `desktop-plugin/document.html`
  (его пишет `build-desktop.mjs`): это ровно тот документ, который крутит приложение.
  Отдельные ES-модули в opaque-origin фрейме не грузятся вообще — тестировать можно только
  однофайловую сборку.
- **Сохранение черновика не должно падать.** Блок, добавленный и ещё не соединённый, раньше
  валил `POST /flows` («нужен маршрут…»), а ошибка жила 3 секунды в тосте — со стороны это
  «схема не сохраняется». Сейчас `normalize_flow(allow_dangling=True)` сохраняет драфт и
  возвращает `warnings`, строгая проверка маршрута осталась в `/validate` и `/runs`.
- **Ошибки показывай в полосе `#ff-notice`**, а не только тостом; текст из десктопного
  транспорта (`Error invoking remote method 'hermes:api': Error: 400 {"detail":"…"}`)
  прогоняй через `humanize()`, иначе в баннере мусор.
- **Python-часть плагина перезагружается только с приложением**: правки `core/*.py` и
  `dashboard/plugin_api.py` требуют рестарта (роуты уже смонтированы в процессе шлюза), а
  `plugin.js` подхватывается горячо. Проверяя фикс, разделяй эти две половины.
