# agent-sdlc

Framework Python para orquestar Claude Code CLI en modo headless. Define workflows multi-paso en YAML con soporte para skills, agents, streaming en tiempo real y encadenamiento de resultados.

## Instalacion

```bash
pip install -e .
```

Requiere Python 3.10+ y [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) instalado y accesible como `claude`.

## Inicio rapido

```bash
# Ejecutar un workflow sobre un proyecto
agent-staff run workflows/code_review.yaml -C /ruta/al/proyecto -v target_dir=src

# Ver los pasos de un workflow
agent-staff list workflows/code_review.yaml

# Ejecutar un prompt suelto
agent-staff prompt "Explica que hace este proyecto" --model sonnet

# Dry-run (muestra comandos sin ejecutar)
agent-staff run workflows/code_review.yaml --dry-run

# Ejecutar sin streaming (modo silencioso)
agent-staff run workflows/code_review.yaml --no-stream
```

## Estructura de un workflow YAML

```yaml
name: mi-workflow
description: "Descripcion del workflow"

variables:
  target_dir: "src"
  goal: "mejorar legibilidad"

defaults:
  model: sonnet
  cwd: /ruta/al/proyecto
  dangerously_skip_permissions: true

steps:
  - name: analizar
    prompt: |
      Analiza el codigo en {{target_dir}} para: {{goal}}.
    allowed_tools:
      - Read
      - Glob
      - Grep
    max_turns: 10

  - name: ejecutar
    prompt: |
      Aplica las mejoras del analisis anterior:
      {{previous_result}}
    allowed_tools:
      - Read
      - Edit
      - Write
    continue_session: true
    max_turns: 20
    on_error: continue

  - name: verificar
    prompt: |
      Verifica que los cambios son correctos.
      Resultado de ejecucion: {{step_ejecutar_result}}
    continue_session: true
    max_turns: 5
```

### Variables de template

Dentro de los prompts se pueden usar placeholders `{{nombre}}`:

| Variable | Descripcion |
|---|---|
| `{{nombre}}` | Variable definida en `variables` o pasada con `--var` |
| `{{previous_result}}` | Resultado del paso inmediatamente anterior |
| `{{step_NOMBRE_result}}` | Resultado de un paso especifico por nombre |

### Campos de un step

| Campo | Tipo | Default | Descripcion |
|---|---|---|---|
| `name` | string | requerido | Nombre unico del paso |
| `type` | `prompt` / `skill` / `agent` | `prompt` | Tipo de ejecucion |
| `prompt` | string | `""` | Prompt a enviar a Claude |
| `model` | string | null | Modelo (`sonnet`, `opus`, `haiku`) |
| `allowed_tools` | list[string] | null | Tools permitidos |
| `disallowed_tools` | list[string] | null | Tools bloqueados |
| `system_prompt` | string | null | System prompt personalizado |
| `max_turns` | int | null | Maximo de turnos |
| `continue_session` | bool | false | Continuar sesion del paso anterior |
| `cwd` | string | null | Directorio de trabajo |
| `on_error` | `fail` / `continue` / `skip` | `fail` | Que hacer si falla |
| `dangerously_skip_permissions` | bool | null | Saltar confirmaciones de permisos |

## Directorio de trabajo

Hay 3 formas de ejecutar un workflow en el contexto de un proyecto concreto:

```bash
# Desde CLI (la mas practica)
agent-staff run workflows/code_review.yaml -C /ruta/al/proyecto
```

```yaml
# En el YAML como default (aplica a todos los steps)
defaults:
  cwd: /ruta/al/proyecto
```

```yaml
# Por step (granular, para steps que operan en otro directorio)
steps:
  - name: analyze
    cwd: /ruta/al/proyecto
```

La precedencia es: **step.cwd > CLI --cwd > defaults.cwd**. Esto permite apuntar todo el workflow a un proyecto pero tener steps puntuales en otro directorio.

## Streaming en tiempo real

Por defecto, la ejecucion muestra en tiempo real lo que Claude Code va haciendo en cada step:

- Tool calls con iconos por herramienta (Read, Write, Edit, Bash, Grep, Agent...)
- Texto del asistente mientras va escribiendo
- Tiempo transcurrido y turn actual
- Resumen de tool calls al finalizar cada step

El panel se actualiza en vivo y se reemplaza por el resultado final al completar:

```
╭─ STEP 1/3  analyze ──────────────────────────────────────────────────────────╮
│  ▶ Running…  12.3s  turn 3                                                   │
│                                                                              │
│    📄 Read  agent_staff/models.py                                            │
│    🔍 Grep  class.*Def                                                       │
│    📄 Read  agent_staff/engine.py                                            │
│    💻 Bash  python -m pytest tests/                                          │
│                                                                              │
│    El codigo sigue un patron limpio de separacion de modelos...              │
╰──────────────────────────────────────────────────────────────────────────────╯
```

Para desactivar el streaming:

```bash
agent-staff run workflows/code_review.yaml --no-stream
```

## Skills

Los skills permiten invocar slash commands de Claude Code o definir operaciones reutilizables.

### Skill built-in (slash command)

Invoca directamente un slash command de Claude Code como `/commit`, `/review-pr`, etc:

```yaml
steps:
  - name: hacer-commit
    type: skill
    skill: commit
    skill_args: "-m 'fix: corregir validacion de entrada'"
```

### Skill personalizado

Define skills reutilizables a nivel de workflow con su propio prompt, tools y modelo:

```yaml
skills:
  security-review:
    description: "Revision de seguridad"
    prompt: |
      Revisa {{target_dir}} buscando vulnerabilidades:
      - Inyeccion SQL/XSS
      - Manejo inseguro de credenciales
      - Dependencias con CVEs conocidos
    allowed_tools:
      - Read
      - Glob
      - Grep
    model: sonnet
    max_turns: 10

steps:
  - name: revisar-seguridad
    type: skill
    skill: security-review

  - name: revisar-seguridad-api
    type: skill
    skill: security-review
    prompt: "Enfocate solo en los endpoints de la API"
```

Cuando un step referencia un skill personalizado:
- Se usa el prompt del skill (con templates resueltos)
- Se heredan `model`, `allowed_tools`, `max_turns`, `cwd` si el step no los define
- El `prompt` del step se agrega al final como contexto adicional

### Campos de un skill

| Campo | Tipo | Descripcion |
|---|---|---|
| `name` | string | Nombre del skill |
| `description` | string | Descripcion (visible en `list`) |
| `prompt` | string | Prompt base del skill |
| `model` | string | Modelo por defecto |
| `allowed_tools` | list[string] | Tools permitidos |
| `disallowed_tools` | list[string] | Tools bloqueados |
| `system_prompt` | string | System prompt |
| `max_turns` | int | Maximo de turnos |
| `cwd` | string | Directorio de trabajo |

## Agents

Los agents ejecutan tareas delegando a subagentes especializados de Claude Code.

### Tipos de agent disponibles

| Tipo | Uso |
|---|---|
| `Explore` | Exploracion rapida de codebase: buscar archivos, patrones, entender arquitectura |
| `Plan` | Disenar planes de implementacion, identificar archivos criticos, trade-offs |
| `general-purpose` | Tareas complejas multi-paso, investigacion, ejecucion autonoma |

### Agent inline

Define el tipo de agent directamente en el step:

```yaml
steps:
  - name: explorar
    type: agent
    agent_type: Explore
    prompt: "Encuentra todos los endpoints de la API y documenta sus rutas"
    max_turns: 10

  - name: planificar
    type: agent
    agent_type: Plan
    prompt: |
      Planifica el refactoring basado en:
      {{step_explorar_result}}
```

### Agent reutilizable

Define agents a nivel de workflow para reusar configuracion:

```yaml
agents:
  explorador:
    description: "Explorador rapido"
    agent_type: Explore
    model: haiku
    max_turns: 10
  arquitecto:
    description: "Planificador de arquitectura"
    agent_type: Plan
    model: sonnet
    max_turns: 15

steps:
  - name: mapear-codigo
    type: agent
    agent: explorador
    prompt: "Encuentra los modulos principales en {{target_dir}}"

  - name: plan-migracion
    type: agent
    agent: arquitecto
    prompt: |
      Disena un plan de migracion basado en: {{step_mapear-codigo_result}}
```

Cuando un step referencia un agent definido:
- Se usa el `agent_type` del agent def
- Se heredan `model`, `allowed_tools`, `max_turns`, `cwd` si el step no los define
- Los prompts del agent def y del step se combinan

### Campos de un agent

| Campo | Tipo | Default | Descripcion |
|---|---|---|---|
| `name` | string | requerido | Nombre del agent |
| `description` | string | `""` | Descripcion (visible en `list`) |
| `agent_type` | string | `general-purpose` | Tipo de subagente |
| `prompt` | string | `""` | Prompt base del agent |
| `model` | string | null | Modelo por defecto |
| `allowed_tools` | list[string] | null | Tools permitidos |
| `disallowed_tools` | list[string] | null | Tools bloqueados |
| `system_prompt` | string | null | System prompt |
| `max_turns` | int | null | Maximo de turnos |
| `cwd` | string | null | Directorio de trabajo |

## Ejemplo completo

```yaml
name: explore-and-commit
description: "Explora, revisa y hace commit"

variables:
  target_dir: "src"
  focus: "arquitectura"

defaults:
  model: sonnet
  dangerously_skip_permissions: true

skills:
  review:
    description: "Revision de codigo"
    prompt: |
      Revisa {{target_dir}} enfocandote en: {{focus}}.
    allowed_tools: [Read, Glob, Grep]
    max_turns: 8

agents:
  explorer:
    description: "Explorador de codebase"
    agent_type: Explore
    model: haiku
    max_turns: 10
  planner:
    description: "Planificador"
    agent_type: Plan

steps:
  - name: map-codebase
    type: agent
    agent: explorer
    prompt: "Encuentra archivos clave en {{target_dir}}"

  - name: review-code
    type: skill
    skill: review
    continue_session: true

  - name: plan-improvements
    type: agent
    agent: planner
    prompt: |
      Crea un plan de mejora basado en:
      Exploracion: {{step_map-codebase_result}}
      Revision: {{step_review-code_result}}

  - name: commit-docs
    type: skill
    skill: commit
    skill_args: "-m 'docs: notas de arquitectura'"
    on_error: continue
```

```bash
# Ejecutar sobre un proyecto concreto
agent-staff run workflows/explore_and_commit.yaml -C /ruta/al/proyecto -v target_dir=src
```

## Comandos CLI

### `agent-staff run <workflow.yaml>`

Ejecuta un workflow completo con streaming en tiempo real.

```
Options:
  -v, --var KEY=VALUE   Variable (repetible)
  -C, --cwd PATH        Directorio de trabajo para todos los steps
  --dry-run             Muestra comandos sin ejecutar
  --no-stream           Desactiva streaming en vivo
```

### `agent-staff list <workflow.yaml>`

Muestra la estructura del workflow: variables, defaults, skills, agents y steps.

### `agent-staff prompt <texto>`

Ejecuta un prompt suelto contra Claude Code con streaming en vivo.

```
Options:
  -m, --model TEXT                Modelo a usar
  --cwd TEXT                      Directorio de trabajo
  --output-format TEXT            Formato de salida (default: json)
  --dangerously-skip-permissions  Saltar permisos
  --no-stream                     Desactiva streaming en vivo
```

## Uso programatico

```python
from agent_staff import ClaudeRunner, WorkflowExecutor, load_workflow

# Cargar y ejecutar un workflow sobre un proyecto
workflow = load_workflow("workflows/code_review.yaml")
executor = WorkflowExecutor()
results = executor.execute(workflow, variables={"target_dir": "src"})

for r in results:
    print(r.success, r.result[:100])

# Ejecutar con streaming y callbacks
def on_start(step, idx):
    print(f"Iniciando: {step.name} [{step.type.value}]")

def on_end(step, result, idx):
    print(f"Terminado: {step.name} -> {'OK' if result.success else 'FAIL'}")

def on_stream(event, step, idx):
    if event.get("type") == "assistant":
        for block in event.get("message", {}).get("content", []):
            if block.get("type") == "text":
                print(f"  [{step.name}] {block['text'][:80]}")
            elif block.get("type") == "tool_use":
                print(f"  [{step.name}] -> {block['name']}")

executor = WorkflowExecutor(
    on_step_start=on_start,
    on_step_end=on_end,
    on_stream_event=on_stream,
    streaming=True,
)
results = executor.execute(workflow)

# Ejecutar un prompt suelto
from agent_staff import StepConfig

runner = ClaudeRunner()
config = StepConfig(
    prompt="Explica la arquitectura de este proyecto",
    model="sonnet",
    cwd="/ruta/al/proyecto",
    allowed_tools=["Read", "Glob", "Grep"],
    dangerously_skip_permissions=True,
)

# Sin streaming
result = runner.run(config)
print(result.result)

# Con streaming
def on_event(event):
    print(event.get("type", "?"))

result = runner.run_streaming(config, on_event=on_event)
print(result.result)
```

## Politicas de error

Cada step define que hacer si falla:

| Politica | Comportamiento |
|---|---|
| `fail` | Detiene el workflow inmediatamente (default) |
| `continue` | Registra el error y continua al siguiente step |
| `skip` | Salta al siguiente step sin registrar |

```yaml
steps:
  - name: paso-critico
    prompt: "..."
    on_error: fail

  - name: paso-opcional
    prompt: "..."
    on_error: continue

  - name: paso-ignorable
    prompt: "..."
    on_error: skip
```
