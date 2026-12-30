# Architecture

## Dependencies and ownership

The [deployment diagram](diagrams/architecture.svg) shows the services and their connections. The [runtime diagram](diagrams/runtime.svg) shows the interfaces inside the server. The table identifies where to make a change and which state survives a process restart.

| Boundary | Entry point and dependency direction | State and contract |
| --- | --- | --- |
| Browser | React components → hooks and `lib/api.ts` → HTTP. Live view also uses WebRTC. Shared controls, tokens and icons live in `components/ui`, `index.css` and `components/icons.tsx`. | The browser owns drafts, appearance and per-message choices. Status and persisted conversations come from the runtime. |
| CLI and evaluation | CLI commands → stdlib HTTP client. Evaluation uses that client, the runtime's history projections and its own OS-specific setup and grading tools. | CLI exit codes, SSE cursors and export layout are consumer contracts. Grades and observations belong to each evaluation attempt. |
| HTTP and configuration | `serve.py` → `server.create_app` → routes and services. `config.Settings` reads deployment settings. `adapters.py` selects storage, desktop, judge and sandbox backends. | Authentication attaches the request identity. Routes use the requesting user's store. Runtime defaults and choices sent with a message have different owners. |
| Conversations | HTTP → `Runner` → session, turn and background tasks. The trajectory writes events. Storage folds events into run and conversation projections. | In-process runner owns active work and inboxes. The run log owns durable history. Live queues and drafts support streaming. A disconnected viewer resumes from a numbered event. |
| User records | Project, memory and desktop operations → their store protocols → file or Mongo adapters. Run and upload bytes use the file store. | User-scoped keys partition records. The memory schema owns editable fields. Saved desktop records seal credentials and expose presence flags. File summaries and Mongo projections are derived data. |
| Desktop | Desktop routes and agents → connected desktop → computer port → RDP or X display. The optional Windows Tools host has a separate transport. | Saved configuration belongs to the user. Session files, desktop control and run locks are shared across runtime processes. Per-desktop state outlives a connection. |
| Coding workspace | Runtime sandbox client → HTTP over Unix socket → separate code-runner container. | The runner owns each conversation's working files and retention. Runtime log files and user uploads have a different lifecycle. The projects' root folders are the host's: the runner mounts them read-only and lends a command its own project's `reference/` alone. |
| Observability and delivery | Structured events → Web, CLI and eval projections. Runtime also has operational logging and optional model tracing. CI runs Python and Web checks, Mongo contracts, dependency audits and a secret scan. | The event fixture in `runtime/tests/fixtures` checks writers against readers. The dependency checks in `test_layers.py` protect optional integrations from being loaded by the core. |

The area READMEs cover setup, public entry points and deployment.

## Review by change type

| Change | Where the rule belongs | What exercises the boundary |
| --- | --- | --- |
| UI or design rule | CSS tokens and shared components supply visuals. The design-system skill records type, layout and icon conventions. Settings, panels and the composer own their interaction state. | Web lint, type checking, component tests and the application import graph. Layout and typography still require visual review. |
| HTTP contract or event shape | Routes own HTTP validation. `events.py` and the trajectory own structured run events; renaming or moving a conversation writes its `title` and `project` events from `server.py`. The separately installed CLI and Web app interpret those wire formats. | Runtime route tests, the v7 event fixture read by the runtime's writers and the Web projections, and a test of the CLI's action lines against the runtime's. |
| Domain state or cache | The run log supplies durable history. File summaries use the record's mtime and size. Mongo maintains query projections. Revision changes let consumers refresh listings. | Storage contracts exercise both stores, pagination, rebuild and cross-process reads. |
| Configuration or identity | `config.Settings` reads deployment configuration. `auth.Authenticate` attaches an identity to requests. `users.py` owns key validation. Browsers persist user choices and send them with a message. | Auth and server tests, isolated user-store contracts and a browser request capture. |
| Failure, retry or operational tracing | `agent/failures.py` classifies provider errors. Stream reconnection resumes from a durable cursor. Desktop control owns its locks and approval state. `agent/tracing.py` prepares values for optional LangSmith tracing. | `test_failures.py`, `test_streaming.py`, `test_confirm.py` and `test_tracing.py` exercise these different failure paths. |
| File or storage infrastructure | `adapters.build_stores` wires the selected backend. `files/local.py` publishes atomic file replacements. Project, memory and desktop stores retain their domain rules. | Driver shutdown, mixed writer versions, contention, and file/Mongo contract tests. |
| Toolchain or OS integration | The Web package pins Bun, the Python packages have their own lockfiles, and Docker Compose describes the service boundaries. The eval harness uses separate Windows and Linux setup scripts. | Web build/lint/tests, runtime Ruff and pytest, CLI pytest, Linux-specific code-runner tests, and eval harness tests. |
