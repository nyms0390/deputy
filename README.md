# Computer Use

An AI agent that controls Windows over Remote Desktop (RDP) using screenshots, mouse and keyboard input. Watch live or take over at any time. The runtime runs in Docker; Windows needs no agent installed.

Desktop control and takeover have been tested; full web-flow acceptance testing is pending.

![Architecture](diagrams/architecture.svg)

Inside the runtime, the API server and the agents reach every backend through a swappable interface: see the [runtime design](runtime/README.md#design).

## Repository structure

```text
computer-use/
├── runtime/                  # Python runtime: agents, HTTP API and its Docker stack
├── code-runner/              # Isolated code execution container
├── clients/                  # Clients of the runtime's HTTP API
│   ├── web/                  # React UI: conversations, live view and takeover
│   └── cli/                  # Command line
├── eval/                     # Evaluation tasks and reports
├── diagrams/                 # Architecture diagrams
└── .github/workflows/        # CI checks and image builds
```

## Requirements

- Docker Compose, an OpenAI API key and a Windows PC with Remote Desktop ([details](runtime/README.md#requirements))
- For development, install uv and the [Web toolchain](clients/web/README.md#development).

## Quick start

Download `deploy.tar.gz` from the [latest release](../../releases/latest), unpack it, and start the stack:

```bash
tar -xzf deploy.tar.gz && cd deputy
cp .env.example .env   # set OPENAI_API_KEY, CU_SECRET_KEY, MONGO_ROOT_PASSWORD, MONGO_RUNTIME_PASSWORD
docker compose up -d
```

It pulls that version's images; no build or source is needed. To upgrade, unpack the next release's bundle over it and run `docker compose up -d` again. From a clone, build the same stack instead as described in [runtime setup](runtime/README.md#setup).

Open <http://localhost:8080>, add the computer the agent works on in Settings, then send a task. Or send it from a terminal with the [CLI](clients/cli/README.md):

```bash
uv run --project clients/cli computer-use run "<goal>"
```

## Documentation

- [Architecture](ARCHITECTURE.md): dependencies, state ownership and where each kind of change belongs
- [Runtime](runtime/README.md): design, setup, agents, API and tests
- [CLI](clients/cli/README.md): the command line
- [Web](clients/web/README.md): front-end development
- [Evaluation](eval/README.md): Windows and Linux tasks and result comparisons
