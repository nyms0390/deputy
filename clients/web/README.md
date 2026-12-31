# Computer Use Web

The web app for chatting with the agent and watching or controlling the desktop live: React, TypeScript and Vite, talking to the runtime over HTTP and WebRTC.

## Development

Use Node.js 24 and the Bun version in the `packageManager` field of [package.json](package.json). From `clients/web/`:

```bash
bun install --frozen-lockfile
bun run dev
```

Start the runtime first ([main README](../../README.md#quick-start)). The dev server runs on port 5173 and passes `/api` to `http://127.0.0.1:8000`, or to `CU_API_URL`. For the live view of a runtime on another computer, the browser must reach its TURN server.

## Code layout

| Path              | What it holds                                                                                |
| ----------------- | -------------------------------------------------------------------------------------------- |
| `src/App.tsx`     | The page and its actions                                                                     |
| `src/components/` | The interface: conversation, composer, sidebar, live desktop view, settings and shared parts |
| `src/hooks/`      | Data from the runtime, event streams, routing and the live connection                        |
| `src/lib/`        | API types, turning run events into a conversation, and formatting                            |
| `src/locales/`    | English and Traditional Chinese text                                                         |
| `src/index.css`   | Global styles and themes                                                                     |

## Attachments

The composer takes up to five files from the plus button, a paste or a drop anywhere on the page, with a new message or an answer to the agent's question: each up to 100 MB (a PDF over 5 MB or 100 pages only code opens). Each uploads as soon as it is added, a photo over 2048 on the long side or over 5 MB shrunk first (`src/lib/attachments.ts`), and the message goes once all are up. Attachments go with a new message, not while the agent works. A picture the coding agent links in its reply is shown there and opens full size. `Caddyfile` caps a request at 110 MB.

Clicking an attachment opens it in a tab of the panel beside the conversation, next to the computer's tab (`src/lib/side-panel.ts`, `src/components/side-panel/`): a picture, a PDF's pages (drawn by pdf.js, loaded the first time a PDF opens, only the pages near the view kept drawn, the page in view numbered beside the zoom), or plain text (`previewOf` in `src/lib/attachments.ts`); any other file downloads. A picture can be marked up there with a pen and shapes, and comments: numbered pins whose words go into the message being written (kept only with Return or the comment's own button; left any other way, a comment is dropped), each with where it is on the picture in percent, as ChatGPT sends them (`src/lib/markup.ts`). Strokes and shapes are drawn into a copy at the picture's own size as a PNG, which goes into the message through the same shrink and upload as any file, or in place of the composer tile it came from; a picture with comments only goes as it is. The original is never changed. The computer's live view runs only while its tab is chosen.

## A step waiting for approval

The composer asks about a step the runtime left for the user (`src/components/composer/`, `src/lib/approval-card.ts`). Its card says first, in plain words, why the step waits (auto review's sentence and the rule that kept it, or how many of its files are older than the task and not named), and under that, muted, what the runtime read of the step. Below stand the files the computer listed for it, the older ones first and the ones the task made folded under a long list, or the command as written. The answers are Decline, Allow once and, where the step has an allow entry, "Always allow…", which first shows that entry field by field with the list to save it to; the answer then goes with `always`. The notice after it offers Undo only for the entry this answer added: the page reads the ids of the kept entries before the answer and takes the new one in that list after it, and removes that id; when nothing is new there, it says the entry was already on the list and offers no Undo. A step the "always ask" list holds has no lasting answer, since no allow list overrides that list; the page knows it from the runtime's reason, whose text it compares (`ALWAYS_ASK` in `src/lib/approval-card.ts`). Which answers are offered and what an answer sends are functions there (`offersAlways`, `holderSent`, `answerOf`). The runtime sends each file's path and whether it is older, not its date or size, and at most fifty of them by name; the card says how many more there are, and its two heads then count "at least" what was named.

## Approval mode and allow lists

**Settings → Permissions** offers "Ask me" and "Don't ask, report" (`src/lib/choices.ts`; a kept "auto" from an earlier page reads as "Ask me"). The choice goes with every message sent and to runs in progress, and while "Don't ask, report" is chosen every conversation's header shows "Unattended" beside its name. Under the switches the page lists the user's allow list and "always ask" list (`src/components/settings/allow-lists.tsx`, `src/lib/allow-lists.ts`, `GET`, `POST` and `DELETE /api/allow`): each entry as the sentence its approval card showed, a form to add one by kind, which says what is missing when it cannot be saved, Remove in the row's menu with a notice that undoes it by adding the entry again (as a new record, so its date starts over), and folded under them the entries set for the whole deployment. A project's menu in the sidebar opens that project's allow list in a dialog. A site typed into the form is kept as the runtime compares it, scheme, host and port (`siteOf`), with https where none was typed, and is refused when it is no web address; a site kept earlier in another spelling says in its row that it matches nothing. The server keeps when an entry was added, not whether it came from an approval, so a row says only "Added …".

## A run nobody watched

When a run started with "Don't ask, report" ends, a card stands above its reply (`src/components/conversation/unattended-report.tsx`, `src/lib/unattended.ts`): the steps that were not run, each in the runtime's words with why nothing let it through, the files of a held delete folded under it, and "Always allow…" where the step has an allow entry and was not held by the "always ask" list. That opens the entry field by field with its note, as the approval card does, and saves it to the user's allow list only from there; the notice undoes it by its id, and the button comes back. Under them one line counts the steps that ran and how many only looked; opened, it counts them by how each was settled: the safe list, the file rule, an allow list and whose, the reviewer, a repeat of a reviewed step, a person, not run. The counts are the session's: each log's end carries its own, and a task's steps are in the task's log. The held steps are read from the log's `confirm`, `review` and `decision` events, so the card also shows for a run that became unattended on the way. Inside the work a step's line, opened, says how it passed: "You always allow this: …" for the user's allow list, the project's or the deployment's list, the file rule, the reviewer with its reason, a repeat of a step the reviewer allowed, or that it was not run because nobody was watching.

## Checks and build

```bash
bun run lint
bun run test
bun run build
```

`bun run build` checks types and writes `dist/`. The Docker image serves `dist/` and passes `/api` to the runtime; compose runs it on port 8080.
