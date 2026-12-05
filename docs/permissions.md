# Permissions, autonomy modes and GPU auto-start (1.2.7)

A confirmation in 1.2.7 is three things: a decision that is **visible immediately**, a decision that
can be **saved for the right scope**, and a decision that **actually lets the task continue**. This
document describes the model, the storage and the limits. The user-facing summary is in
Settings → «Автономность и разрешения».

## Task limits are the owner's, not the product's

A task no longer stops at 40 tool calls, 20 changed files or 30 minutes. `local_tasks`
`tool_budget` / `file_change_budget` / `runtime_budget` are nullable (migration `0019`); `NULL`
means **no fixed limit**, and the executor has nothing to compare with. Settings →
«Автономность и разрешения» exposes all four limits (calls, files, seconds, plan revisions) with a
«Без фиксированного лимита» switch, and the status line prints the real count instead of a
made-up denominator. The resumed turn keeps the same value — it used to re-cap a resume at 40.

Real limits remain: the model's context window, disk, the provider, the money policy, the
worker's own hard bounds and the stall detector (`stalled`, `idle_seconds`) that notices a task
that stopped making progress.

## File access modes

`access_mode` is the owner's explicit choice, persisted in `tool_preferences`:

| Mode | Meaning |
| --- | --- |
| `workspace` (default) | trusted roots only |
| `selected` | trusted roots plus `allowed_paths` |
| `all_user_files` | every file the Windows user can already open |

`all_user_files` is never a default and never widens a `SENSITIVE`/`CRITICAL` action. Windows ACL,
UAC and the secret-file denylist stay the authority; Canalla does not elevate. A refusal is typed
now (`path_not_absolute`, `path_parent_traversal`, `path_unc`, `path_invalid`, `access_denied`,
`secret_path`) so the model can choose another approach and the UI can name the path.

## Why it exists

The installed product asked the same question again after a reload, and a dialog whose chat stream
had died could be answered forever without anything happening: the approval was written to the
database, but no live turn was left to consume it. Both were user-visible defects, not cosmetics.

## The decision, end to end

1. The executor's policy says `confirmation_required` and the run is stored as
   `waiting_confirmation` with a canonical payload, its digest and a five-minute TTL
   (`app/tools/confirmation.py`).
2. The dialog posts `{allow, remember}` to `POST /tools/runs/{id}/confirm`.
3. `confirm_allow` moves the row `waiting_confirmation → approved` **once**. A second allow is not
   an error: it answers `200 {"status":"approved","already":true}`. A deny followed by an allow is
   still refused (`409`) — the decision is already made.
4. When `remember` is set, on an allow, not `CRITICAL`, and the run's task has a workspace, a
   `ToolPermission` rule is created. The response says whether a rule was really stored
   (`remembered` is the rule id, or `null` when there was no workspace).
5. The approved payload is granted to **that task** for 15 minutes, so a resume does not ask the
   same question again (`approved_tools` in the task's facts).
6. A live chat turn consumes the approval and runs the tool. If no turn consumes it within three
   seconds — the request died with a reload, a restart or a lost connection — the scheduler
   promotes the parked task to `READY` with `auto_continue` and closes the approval. The backend
   queue monitor then drives the tool and writes the answer into the chat.

The response never waits for step 6: the schedule runs on a timer thread, because a client that
waited three extra seconds for its `200` would conclude the click did nothing.

Step 6 is also why the window re-reads the run list on its own: a task resumed by the backend
creates its next run with no stream of this window's making. `useChat` asks `/tools/runs` every
five seconds while a chat is open (visible window, no live stream, unchanged payload skipped), so a
new confirmation appears without a reload. Bounded and cheap on purpose: the request is local, the
result is compare-before-set, and a backend that is restarting is not an error worth a banner.

A run that belongs to no task has no workspace to bind a rule to. The dialog still offers
"Разрешить и запомнить здесь", and the answer is the honest one: the decision holds for this exact
payload, the response carries `remembered: null`, and the panel says «Правило не сохранено: у
действия нет рабочего пространства» instead of promising a rule that does not exist.

## What a saved rule covers

Two kinds of rule share the table (`tool_permissions`, migration `0018`, `kind` added in `0019`):

* **tool** — one exact tool in one workspace (the «Запомнить мой выбор» checkbox);
* **category** — an ordinary class of action in one workspace (the «Разрешить все действия
  категории …» checkbox): `read`, `write`, `python`, `command`, `test`, `git`, `install`,
  `browser`, `network`, `gui`, `security`, `gpu`. One approval covers a build instead of one click
  per command.

Both are bound to:

| Field | Meaning |
| --- | --- |
| `user_id` | a real local user, never a workspace-wide or machine-wide identity |
| `workspace` | the task's own normalised primary root |
| `tool_name` | one exact tool |
| `constraints.host` | for an external action that named a URL, the host it was approved for |
| `revoked_at` | revocation is recorded, never deleted, so "this was allowed once" stays auditable |

A rule **never** applies to a `CRITICAL` action, to another workspace, to another tool, or to a
different host than the one it was saved for. A **category** rule additionally never covers a
`SENSITIVE` action, a credential or a system tool, and a process whose `cwd` is outside the
workspace. It only downgrades `confirmation_required` to `allowed`; it never weakens a policy
refusal (disabled tool, path outside the workspace, elevation).

Revoking is immediate: the next call asks again. `DELETE /tools/permissions` revokes every active
rule; revoked rows stay in the list so the journal is honest.

## The three modes

`autonomy_mode` is stored in `tool_preferences` (the same JSON blob as the web/computer settings):

| Mode | Behaviour |
| --- | --- |
| `ask` | Every sensitive action asks. Saved rules are kept but **not applied** — switching to `ask` is an immediate, reversible revocation. |
| `remember` (default) | A saved rule answers the same tool in the same workspace. |
| `trusted` | As `remember`, and `computer_mode` is moved to `trusted` by the panel: ordinary file and process actions inside the trusted roots run without a click. Actions outside the roots, elevated actions and `CRITICAL` actions still ask. |

`GET/PUT /tools/preferences` carries the value; both the executor and its pre-execution
revalidation read it from the database, so a change applies to the next call, not the next restart.

## GPU auto-start

`auto_start` in the compute preferences is the user's own standing permission to start the model
without a click. It is bounded by **the same policy the controller already enforces**: the card must
fit `max_hourly_price`, one Pod at a time, only the configured Network Volumes. It never authorises
a top-up, a new volume or a delete. Each automatic start is recorded exactly like a click
(`last_confirmed_gpu`, `last_confirmed_hourly`, `last_confirmed_at`), so the money audit shows what
was spent and against which card. Off by default.

## API surface

| Method | Path | Meaning |
| --- | --- | --- |
| `POST` | `/tools/runs/{id}/confirm` | `{allow, remember}`; idempotent for an answered allow |
| `GET` | `/tools/permissions` | every rule, including revoked ones |
| `DELETE` | `/tools/permissions/{id}` | revoke one rule |
| `DELETE` | `/tools/permissions` | revoke all active rules |
| `GET/PUT` | `/tools/preferences` | includes `autonomy_mode` |
| `GET/PUT` | `/compute/preferences` | includes `auto_start` |

## Tests

- `apps/backend/tests/test_127_permissions.py` — 19 tests: rule scope, host binding, revocation,
  no cross-workspace reach, no `CRITICAL`, remember via the API, stale approval expiry, the
  one-time task grant and its expiry, the parked-task resume (and the live task left alone),
  `ask` mode ignoring a saved rule, and GPU auto-start.
- `apps/desktop/src/lib/permissions.test.tsx` — 6 tests for the dialog contract (payload, decision,
  remember notice, open/answered split, no rule offered for `CRITICAL`).
- `apps/desktop/e2e/permissions.spec.ts` — 2 real-browser flows: allow closes the dialog and
  carries `remember:true`; cancel sends `{allow:false, remember:false}`.
- `apps/desktop/e2e/settings-permissions.spec.ts` — the settings section, rule revocation, the mode
  and GPU toggle persisted through the API, state read back after reopening.
- `artifacts/acceptance-127/live/permissions_gui.py` — the same section in the real Tauri window of
  the shipped bundle, with every result read back from the product's own API.
