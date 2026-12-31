# computer-use runtime

The runtime runs the agents, controls the computers they work on and serves the HTTP API. To start the web UI or CLI, see the [main README](../README.md#quick-start).

## Design

![Runtime architecture](../diagrams/runtime.svg)

The API server and the agents reach everything outside the runtime through six interfaces. Each backend is chosen in the settings and can be swapped without touching the rest:

| Interface | Backend | Options |
| --- | --- | --- |
| Sign-in | — | none, token or proxy ([Sign-in](#sign-in)) |
| Run store | Database | MongoDB, or files under `CU_DATA_DIR` when `CU_DATABASE_URL` is empty |
| File store | Data volume | local files |
| Models | Model APIs | OpenAI or Anthropic models |
| Code runner | Code sandbox | the code-runner container, over a Unix socket |
| Computer | Windows or Linux desktop | RDP, or an X display |

## How it works

- **Agents.** The main agent answers and works with tools of its own: it runs code in the code runner (`bash`, `write_file`, `view_image`), which has no network and no access to the user's computers, and each of its turns may make as many model calls as a task. For work on one of the user's computers it starts background tasks of the `computer` agent (up to six, one on each computer), which uses the mouse and keyboard. On a Windows computer with Windows Tools (up to 20 MB a call when its host has no file calls of its own) and on this stack's Linux desktops, that agent can copy files and folders, up to 100 files and 100 MB a call, between the computer and the conversation's working folder in the code runner (`copy_to_folder`, `copy_from_folder`), so the main agent's code can work on it. On those Linux desktops it can also run bash with `run_command`, as the desktop's user, and act on web pages with `browser_*` tools in the Chromium its screen shows, with the sign-ins that has; a running command or browser call stops when the user takes the desktop or its task ends, but a script a browser call started in a page may run on until that page is reloaded or closed. When it checks a task, or later in the conversation, the main agent can open any of the task's actions by number, with the screen that followed it (`view_task_actions`).
- **Windows Tools** (optional). The desktop agent can also run PowerShell with `run_command`, and act on web pages in Chrome with `browser_*` tools when the host has them installed. A running command or browser call stops when the user takes the desktop; a stopped browser call closes that Chrome. The agent may send several calls in one reply: they run in the order it wrote them and stop at the first that fails. A browser call returns text; the screen follows once before the agent's next step.
- **Input on a changed screen.** An action decided from an older screen is held back, and the agent shown the current one, when another window has come to the front, lies under the pointer's target or has taken the keyboard, or when the picture there has changed. Linux desktops tell which windows they show; on Windows the host does, from windows-tools' `screen.windows` on, and without it, or with commands turned off, only the picture is compared.
- **OCR** (optional). With `CU_OCR_URL` naming a PaddleOCR inference server, the desktop agent and the main agent each get an `ocr` tool, reading exact text or layout (tables, reading order): the desktop agent's off the screen, the main agent's off PDF pages, images and the pictures in Word, Excel and PowerPoint files in its working folder (the runtime reads them for it, since the code runner has no network).
- **Project folders** (optional). With `CU_PROJECTS_DIR` naming a folder on the host, a project can have a root folder there, by its name, whose `reference/` texts, such as rules or guidelines, the main agent's commands can read in that project's conversations and cannot change (see Setup).
- **Screen elements.** On this stack's Linux desktops, and on Windows when its host has windows-tools' `screen.elements`, the desktop agent can read the buttons, fields and text of the window in front, as its program tells screen readers of them (`read_ui`).
- **Web search** (optional). With `CU_WEB_SEARCH=true`, the main agent gets a `web_search` tool: a call to its own model, at its effort, with its provider's built-in web search (OpenAI's Responses API `web_search`, which Azure OpenAI's `/openai/v1/` endpoint serves too, or Anthropic's `web_search_20250305`), which answers with cited sources. The desktop agent does not get it; browser work and internal or signed-in pages stay with the computer. Users can turn it off in Settings > Permissions. A search's tokens count as the calling agent's, and the searches are priced into the run's cost at $10 per 1,000 (OpenAI's and Anthropic's list prices); on Azure OpenAI set `CU_WEB_SEARCH_PRICE` to the rate your invoice shows ($14 at Grounding with Bing rates, or $7 to $8 if it is billed as Web IQ). On Azure, queries may leave the Azure compliance boundary, and an admin can block the tool for a subscription.
- **Keep awake** (optional). With `CU_KEEP_AWAKE_SECONDS` set below Windows' lock timeout, the runtime nudges the pointer one pixel and back that often on each connected Windows computer that no task is using and nobody has taken over, so an idle session does not lock (the agent never types the password back). Check that your IT policy allows it.
- **Long conversations.** Every turn sends the whole conversation, keeping its newest screenshots only. Once a request reaches 150,000 tokens (`agent/models.py` `COMPACT_TOKENS`), the provider summarizes the conversation in that call (OpenAI's Responses compaction, Anthropic's `compact_20260112`), and later calls send the conversation from that summary on; the summarizing counts toward that call's tokens and cost. A request the model still refuses as longer than its context window fails the run as E-CONTEXT-FULL.
- **Takeover.** The user takes the desktop from the web live view or `computer-use takeover`; the agent asks for it for passwords, CAPTCHAs, administrator prompts and payments.
- **Approvals.** A step the agent flags waits for the user's approval; **Settings → Permissions** can send it to an auto reviewer first. A run nobody watches is started with `"approvals": "report"` (`POST /api/runs`, or `computer-use run --approvals report`): the auto reviewer looks at each step the agent flags, as in an auto run, and a step it does not let through is not run and nobody is asked. A step the agent does not flag runs unreviewed, as in every run. The reviewer reports facts about the step (whether it reaches others, how hard it is to take back, which of the user's words ask for it) and code applies the rules to them (`agent/review.py` `held_by`); the log keeps the rule that kept a step from passing. What those rules always leave to the user (a step that reaches others, such as sending, submitting or paying, that types a password, or that cannot be taken back) is not run in such a run when the agent flags it, as its rules tell it to; nothing checks a step it fails to flag. The log keeps why (a `decision` with outcome `held`), the agent and the main agent are told, and a task ends once three of its steps were held back (`middleware/approvals.py` `MAX_HELD`). A message sent to such a run keeps the mode unless it names another. The page does not offer this mode yet: a message sent from the page, or a mode chosen in **Settings → Permissions** while such a run works, changes it to the page's mode.
- **Skills.** Instructions an agent reads when its work matches a skill's description. Built-in skills ship in `src/computer_use/skills/<agent>/`. Each user's own are folders in `data/users/<user>/skills/<name>/` holding a `SKILL.md` and any files it points to, also when runs are kept in MongoDB, and every agent lists them. The runtime writes one only when the user saves the main agent's proposal (`propose_skill`): `GET /api/skills` lists the skills and the proposals with the whole text each would write, `POST /api/skills/proposals/<id>` saves or declines one, and a skill is switched off with `PATCH /api/skills/<name>` and deleted with `DELETE`. `computer-use skills`, `save-skill` and `decline-skill` do the same from the command line.
- **Models.** Defaults come from `.env` (`CU_MAIN_MODEL`, `CU_COMPUTER_MODEL`); **Settings → Model** overrides them. The menus offer the built-in list (`agent/catalog.py`), or, with `CU_MODELS=openai:<a>,openai:<b>=<name>`, the deployment's own models in its place, such as Azure OpenAI deployment names, each shown by the name after `=` or else by its id; with `AZURE_OPENAI_ENDPOINT` (e.g. `https://<name>.openai.azure.com`) OpenAI models, and with `AZURE_ANTHROPIC_ENDPOINT` (e.g. `https://<resource>.services.ai.azure.com/anthropic/`) Claude models, go to their Azure deployments, both signed in with `AZURE_OPENAI_API_KEY` or else Microsoft Entra ID; a model is greyed out while its provider has neither an API key nor an Azure endpoint. Entra ID sign-in needs the `azure-identity` package, which this image does not install: use the key here, or a build that adds the package (an internal build that already signs in to Azure OpenAI with Entra ID has it).

## Setup

### Requirements

- Docker Compose (and [uv](https://docs.astral.sh/uv/) for development)
- An OpenAI API key for the default models, and an Anthropic API key (`ANTHROPIC_API_KEY`) for the Claude models
- A computer for the agent: Windows Pro or Enterprise with Remote Desktop enabled and a dedicated standard account in **Remote Desktop Users**, with English (US) as its keyboard; or the Linux desktop this stack can start

### Start the stack

```bash
cp .env.example .env   # set OPENAI_API_KEY, CU_SECRET_KEY, MONGO_ROOT_PASSWORD, MONGO_RUNTIME_PASSWORD
docker compose up -d --build
```

The web page is at <http://localhost:8080> and the API at <http://localhost:8000>. Everything listens on 127.0.0.1; to open the page from other machines, set `CU_BIND`, `CU_TURN_URL`, `CU_WEB_URL` and `CU_AUTH=token` in `.env`.

### Computers

Users save the computers the agent works on in the page, and the runtime connects each when a desktop task needs it.
Several can be connected at once, each with one task at a time; a message can name which. Each is reached over RDP (a Windows machine: its address, user, password and
domain) or as an X display (a Linux desktop). Passwords are sealed with `CU_SECRET_KEY` and never sent back; without
the key, computers save without them. Changing a computer's address or user drops its saved password.

- **A Linux desktop:** `docker compose --profile linux up -d` starts one (service `linux-vm`; `CU_VM_COUNT` of them
  when set), with a dock of Chromium, a terminal and a file manager, on display `:91`. Without a pool, save it with the
  CLI, as the page adds Remote Desktop computers only:
  `computer-use save-desktop linux --name Linux --kind x11 --address :91` (remove it before turning a Linux pool on:
  `:91` is then VM 1). Only its display and a socket for file copies, commands and browser calls are shared with the runtime.
  The display admits only the runtime and the desktop's own user, not other desktops beside it, and the socket only the
  runtime, whose copies, commands and browser calls run as that user; on one from an image built before it had the socket,
  the agent has none of them. Rebuild the runtime and the `linux-vm` image together. Its own network does not reach the runtime or the database. `CU_VM_COUNT=0` starts none. One beside
  a Windows pool, or a second one: `docker compose run -d -e DISPLAY=:99 linux-vm`, saved at `:99`, the highest display one takes. An install that had the former `linux-desktop` service drops its container with `up -d --remove-orphans`.
- **A computer for every user:** "Share with everyone" in a computer's form, or `computer-use save-desktop <id> …
  --shared`, offers a saved computer to all users, who see it among their own. One user has it at a time: from their
  first task on it, or from connecting it, until they disconnect it or leave it unused for 15 minutes,
  or, with `CU_HOLD_LIMIT_MINUTES` set, until they have had it that long (a task of theirs still on it is then
  stopped, and their page and main agent are told); working in the live view counts as using it, and looking at it
  does not: a request for its screen or live view takes it for nobody, and a live view refused because another user
  has it asks again only on its "Try again" button. Once their hold
  ends the runtime disconnects the computer's RDP session (within 30 s) before the next user may have it. Meanwhile it is in use to the others. Only the user who saved it
  changes or deletes it, and it signs in with the account they saved; they unshare it only while no other user has
  it or has work left on it. Shared while it is connected, it stays theirs until they leave it. It is not shared under an id another user saved a computer with. That user sees who has it ("In use by …") and can take it back from the computer's menu:
  the computer is disconnected, so the other user's session is not handed over, and a task of theirs running on it is stopped after a confirmation; their page
  and their main agent are told the computer was taken back, and the runtime's log records who took it from whom. The runtime keeps on record who is
  on each shared computer: the user who last got onto it, by connecting it or by a task, which are the only ways onto
  one. The record is written as they get on and by nothing else, in the runtime's data folder
  (`data/desktops/<id>/occupant`), which no agent's tool reaches. With `CU_RESET_SCRIPT` set to a PowerShell
  file in the data folder (e.g. `/app/data/reset.ps1`, read at each run), the runtime runs that one script on a shared
  computer with a Windows Tools URL before a user gets onto it while another user is the one on record, whoever had
  it in between and however it changed hands (released, taken back); a user who comes back keeps their files. When
  the host does not answer, as after a restart of Windows (it starts when its user signs in), the runtime signs in
  first, with the computer shown to nobody, and waits up to a minute for it; a sign-in notice that must be answered
  by hand keeps the host from starting, and the user is then refused. A folder kept in OneDrive is
  left alone by the example. It needs Windows Tools from windows-tools PR 6 on, which runs
  commands with the session locked or disconnected, as a computer left idle is; an older host refuses then, and the
  runtime's log says so. `reset.example.ps1` is one to start from (it closes apps, empties the
  user's folders and clears browser sign-ins and history); it does not sign Windows out. When it cannot run to its end
  (host down or too old, script failing), the next user is refused the computer with the cause, in the log too, and
  it is tried again at their next try. Without it, the next user finds the windows the last one left. A shared Linux
  desktop needs no script: before another user gets onto it, its programs end, its home goes back to the image's and
  its user's files in /tmp go, while its display stays up; a desktop that does not confirm within a minute, such as
  one from an image built before it could, refuses the next user in the same way.
- **A pool of virtual machines:** with `CU_VM_COUNT` and `CU_VM_COMMAND` set, every user also has `VM 1` to `VM <count>`
  among their computers, shared as above, without anyone saving them. `CU_VM_COMMAND` is one program in the data folder
  (e.g. `/app/data/start-vm`) that the runtime runs in its own container with a machine's number: it puts the machine's
  clean disk back, starts it, waits until Remote Desktop answers and prints, as its last line, the machine's address
  and, after a space, its Windows Tools URL (kept only with `CU_SECRET_KEY` set). It is run for each machine when the
  runtime starts one it has not started yet, and again whenever a user is done with one (they disconnect it, leave it
  unused or run out of time), so the next user finds a clean machine already running; nothing a user left on one stays,
  also for themselves, and `CU_RESET_SCRIPT` is not run on them. While a machine is not started it is listed and
  nobody can take or connect it; a start that fails is in the runtime's log and is tried again within 30 s. Every machine signs
  in with the clean disk's one account (`CU_VM_USERNAME`, `CU_VM_PASSWORD`, `CU_VM_DOMAIN`). The program has 600 s.
  `start-vm.example.sh` is one to start from, for Windows machines that run as containers on a Docker host reached over
  SSH. Without `CU_VM_USERNAME` the machines are Linux desktops instead: the program prints machine N's X display, and
  the runtime has that desktop start afresh as a shared Linux desktop does between users. `start-vm.linux.example.sh`
  maps machine N to display `:9N`, and `docker compose --profile linux up -d` starts `CU_VM_COUNT` desktops for them
  (service `linux-vm`, up to 8), each on the first free display from `:91`, again whenever the stack starts; after
  lowering the count, `up -d --force-recreate linux-vm` closes the gaps. It starts them for a Windows pool as well, so
  leave out `--profile linux` there (see above for one Linux desktop beside it). A restart of the runtime leaves started machines as they are. The agents are not offered the machines one by
  one: they see the pool as one computer, id `vm`, and the runtime gives a task that names it the machine its user
  already has, else one that is started and nobody's; when there is none, the task does not start and the agent is
  told so. The page and the CLI list every machine, and a machine the user's message names is used as named. No
  computer is saved under the id `vm`.
- **RDP sign-in refused:** the runtime stops trying, so the account is not locked. Fix the computer's user or password
  and connect it again.
- **RDP certificate changed on purpose** (the status shows `ERRCONNECT_TLS_CONNECT_FAILED`): remove the one first
  trusted, `docker compose exec runtime rm /root/.config/freerdp/server/<host>_<port>.pem` (port 3389 unless the
  address names one); the next try connects.

### Windows machine

Optional: Windows Tools v0.3.1 or later, for `run_command`.

1. On Windows, as the RDP account, run its `install-windows-tools.cmd` while no task runs and the live view is closed: the line it prints is the key to that computer.
2. Save that line as the computer's Windows Tools URL, then connect the computer again.

**Settings → Desktop** shows whether it answers. With no **Windows commands** row there, the connected computer has no URL: save it and connect again. To update, run the new release's installer: the line stays the same.

For the browser tools, Windows Tools v0.4.0 or later: install Google Chrome, run its `install-browser-tools.ps1` as the same account, and restart the host. Each desktop task offers them once the host lists them. They drive a Chrome profile of their own, without the user's tabs or sign-ins.

Also optional: Python with pypdf and openpyxl, for PDFs and spreadsheets. On Windows, as the RDP account:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File windows-setup.ps1
```

### Project folders

Optional: a root folder for a project, with the texts its conversations are worked against, such as rules, standards or
guidelines. Set `CU_PROJECTS_DIR` in `.env` to a folder on the host (a full path, or one that starts with `./`) and run
`docker compose up -d`. In it, a project's root folder has the project's name:

```text
projects/
└── Contracts/               # the project "Contracts"
    └── reference/
        ├── standard-a/
        │   ├── VERSION      # Standard A, 2020 edition
        │   ├── article-01.md
        │   └── article-02.md
        └── guidelines/
            ├── VERSION      # Internal guidelines, March 2026
            └── 3.2.md
```

Capitals do not matter, and `-` stands for each character a folder's name cannot hold (`\ / : * ? " < > |`): the
project "A/B" has the folder `A-B`, and so does a project "a-b". A folder whose name starts with `.` is passed over. In a conversation of that project, the main agent's commands can read `reference/` at
`/projects/Contracts/reference` and not change it. They can read nothing else under `/projects`: not another project's
folder, and not what else the root folder holds. A conversation in no project reads none of it.

**Who can read the texts:** projects are each user's own, and the folder goes by the name alone. Every user who has a
project by that name reads its texts, so put nothing there that a user of this deployment may not see. What commands
print goes to the model's provider.

Each text is a folder of its own. One file for each article, named by its number, lets a command open an article by its
number, search a text, or check that an article exists. A file named `VERSION` (UTF-8) says on its first line which
edition the text is. `bash`'s description names each folder with its edition; files outside a text's folder can be read
but are not named. A text added, changed or removed needs no restart: commands see it at once and the description at the
main agent's next turn. The code runner's user (id 1000) must be able to read the folders, or no texts are named.

### Sign-in

`CU_AUTH` selects it: `none` (default, loopback only), `token` (`CU_AUTH_TOKEN`, generated if unset) or `proxy` (trusts `CU_AUTH_HEADER` from `CU_AUTH_PROXIES`). Each user sees only their own records.

## Layout

```text
runtime/
├── src/computer_use/
│   ├── server.py         # The HTTP API's routes
│   ├── agent/            # Main and desktop agents
│   ├── tools/            # What agents call
│   ├── middleware/       # What runs around model and tool calls
│   ├── prompts/          # Everything the agents are told
│   ├── skills/           # Built-in instructions an agent reads when needed, a folder for each agent
│   ├── userskills.py     # Each user's own skills, the proposals for them, and their API
│   ├── desktop/          # Screenshots, input and live view
│   ├── computers/        # The desktop port and its RDP and X display backends, and a Linux desktop's files, commands and browser
│   ├── native/           # Commands, browser tools and files on Windows through the Windows Tools host
│   ├── sandbox/          # The code runner client
│   ├── storage/          # The run store: files or MongoDB
│   ├── files/            # The file store: screenshots and attachments
│   ├── memory/           # What the agent remembers for each user
│   └── auth/             # Sign-in methods
├── tests/
└── Dockerfile, compose.yaml, windows-setup.ps1
```

## Development

```bash
uv sync --frozen
uv run pytest           # fake screen, no model calls
uv run pytest -m model  # real models, with the API key in .env
```

The store tests also run on MongoDB:

```bash
docker run -d --name cu-mongo-dev --ulimit nofile=64000:64000 -p 127.0.0.1:27017:27017 mongo:8.3.13 --replSet rs0
until docker exec cu-mongo-dev mongosh --quiet --eval 'try { rs.status() } catch (e) { rs.initiate({_id: "rs0", members: [{_id: 0, host: "localhost:27017"}]}) }'; do sleep 1; done
CU_TEST_MONGO_URL="mongodb://localhost:27017/?replicaSet=rs0" uv run pytest -m mongo
```

For tracing, set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` in `.env`.
