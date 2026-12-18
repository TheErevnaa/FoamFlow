# The FoamFlow local API

The FoamFlow window can serve a small HTTP API to programs running on the
same PC. A program can read and set the case's fields, run any of the
window's commands, follow long jobs, read run progress text, and receive the
window's events over a WebSocket. Every call does what the same action does
in the window, through the same command layer (`foamflow/commands/`).

## Off by default, this PC only

- The API is **off** unless you switch it on.
- It listens on **127.0.0.1** only, on a random free port. Other computers
  cannot reach it. A bind to any other address is refused in the code.
- Requests whose `Host` header is not `127.0.0.1` or `localhost` are refused
  (`421`), and so are requests from web pages of another origin (`403`).
  There is no CORS.

## Switching it on

- **Settings:** the switch "Local API for programs on this PC" (stored as
  `local_api_enabled`; it starts the API in the running window at once and
  with every later window). Clear it to stop the API.
- **For one launch:** start FoamFlow with `--api` (alias `--api-attach`).

Other options (they matter only when the API is on):

| Option | Meaning |
|---|---|
| `--api-port N` | listen on port N instead of a random one |
| `--api-allow-root DIR` | a folder path parameters may name (repeatable; the open project is always allowed) |
| `--api-discovery FILE` | write the discovery file here instead of the settings folder |
| `--api-trust-pipe NAME` | the launching program hands over a per-launch key (see below); implies `--api` |
| `--project-folder DIR` | the project the window was opened for (a host such as Erevnaa.AI passes it). New projects, Open and Save As start there, path parameters may name it, and `/v1/health` and the discovery file report it as `project_folder`. It does not switch the API on; a folder that does not exist or cannot be written is ignored with a warning. |

A malformed option keeps the API off for that launch; the window still starts.

When the API is listening, the status bar shows a light, "Local API":
amber while it listens, green while a trusted client holds a session or an
event socket, red when it could not start. Its tooltip names the endpoint and
the number of clients; its menu has **Disconnect clients**, which ends every
session and closes every event socket (the API keeps listening; a client must
do the handshake again).

## Finding a running window: the discovery file

Under the settings folder (`~/.FoamFlow`):

- `local-api/<pid>.json`, one per running window;
- `local-api.json`, the same content for the window that started its API last.

```json
{"format": 1, "api": "v1", "endpoint": "http://127.0.0.1:<port>", "host": "127.0.0.1",
 "port": 0, "token": "<pairing token>", "pid": 0, "version": "1.1.2", "build": 1,
 "commit": "<sha>", "project_folder": null, "hosted": false,
 "started_utc": "2026-11-17T10:00:00Z", "started_epoch": 0.0}
```

`pid` is always the process id of the window that wrote the file. A host
that shows FoamFlow in a tab sets `FOAMFLOW_HOST_WINDOW_FILE` and records
the pid of its window there; `hosted` is then `true`, and the host compares
`pid` with its record, so a window started by hand is never taken for the
tab's window.

The files are written atomically, removed when the window exits, and stale
ones (a process that no longer runs) are removed by the next start. On
Windows the file inherits the access list of your profile folder.

`token` is the **pairing token**: 32 random bytes, new at every start. It
buys the handshake and nothing else.

## Who may drive the window: the handshake

Any program running as you can read the discovery file. So the pairing token
alone opens no route but the handshake. A client must prove it holds a
private key whose public half this build of FoamFlow trusts.

1. `GET /v1/handshake` with `Authorization: Bearer <pairing token>`:

   ```json
   {"ok": true, "op": "handshake", "result": {"challenge": "<43 characters>", "expires_in": 60.0,
    "key_ids": ["..."], "algorithm": "Ed25519",
    "signs": "foamflow-local-api-handshake-v1\\n<challenge>"}}
   ```

   The challenge is 32 random bytes (base64url), lives 60 seconds and can be
   answered once.
2. Sign the bytes `foamflow-local-api-handshake-v1` + `\n` + the challenge
   (ASCII) with your Ed25519 private key.
3. `POST /v1/handshake` with the pairing token and the body
   `{"challenge": "...", "key_id": "<your key id>", "signature": "<base64 of the 64-byte signature>"}`.
4. The answer holds `session_token` and `idle_timeout_s`. Send
   `Authorization: Bearer <session_token>` on every other route.

A challenge is spent by its first answer, right or wrong. Failed answers are
rate limited: after 5 within 60 seconds, every answer is refused with `429
too_many_attempts` for 30 seconds. `DELETE /v1/handshake` (with the session
token) ends a session.

Sessions live in the window's memory. They end when the API stops or the
window exits, when the window's "Disconnect clients" is used, and after 30
minutes without a request (an open event socket counts as activity). A new
launch always needs a new handshake.

The fixed answers:

| Request | Answer |
|---|---|
| no token, or a wrong one | `401 unauthorized` |
| the pairing token, no completed handshake | `403 client_not_trusted` |
| an expired, spent, made-up or wrongly signed challenge | `403 client_not_trusted` (`details.reason`) |
| a session token from a signed handshake | the route's own answer (`200`, ...) |

### The trusted keys

The keys a build trusts are the constant `TRUSTED_CLIENT_KEYS` in
`foamflow/local_api/client_trust.py`: key id to the raw 32-byte Ed25519
public key, base64. Since 1.1.2 it holds one key: Erevnaa.AI's
(`erevnaa-foamflow-2026-11`), so the window Erevnaa.AI shows in its tab
(started with `--api-attach`) accepts its signed handshake through the
discovery file. Every other client is refused as before. With an empty list
and no per-launch key, no handshake can succeed and every route but
`/v1/health` is refused.

To drive your own build with your own client, make a key pair, keep the
private half to yourself, add the public half under a key id of your choice,
and build:

```python
import base64
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

private = Ed25519PrivateKey.generate()      # store the private key safely, outside the source tree
public = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
print(base64.b64encode(public).decode())    # goes into TRUSTED_CLIENT_KEYS
```

Never put a private key into the source tree. To rotate a key, add the new
public key under a new id, release, move the client, and remove the old id in
the next release.

### A per-launch key: `--api-trust-pipe`

A program that launches FoamFlow can instead hand it one public key for that
run only:

1. Make an Ed25519 key pair in memory.
2. Create a pipe: on Windows a named pipe `\\.\pipe\NAME` (one instance,
   local clients only, an access list for the current user only, a random
   name); elsewhere a Unix-domain socket at the path `NAME`.
3. Start FoamFlow with `--api-trust-pipe NAME`.
4. When FoamFlow connects, write one line:
   `{"format": 1, "public_key": "<base64 of the 32-byte public key>"}`.
5. Read one line back: `{"format": 1, "api": "v1", "endpoint", "host",
   "port", "token", "pid", "key_id": "launch", "version", "build",
   "commit"}`, or `{"format": 1, "error": "..."}`.
6. Do the handshake with key id `launch`.

In this mode FoamFlow trusts that key alone, and **writes no discovery
file**: the endpoint and pairing token go only to the launching program. If
no key arrives within 15 seconds, the API stays off for that launch.
`foamflow.local_api.trust_pipe.PipeParent` is a ready-made launching side.

### Checking a build: the self-test

```
python -m foamflow.local_api.selftest
```

starts the API on a stand-in command set with a throwaway key handed over a
trust pipe, checks the fixed answers, the bind address and that no discovery
file is written, and prints one `PASS`/`FAIL` line per check. Exit code 0
when every check passed.

## Routes

| Route | Gate | What it does |
|---|---|---|
| `GET /v1/health` | none | `{api, name, ready, version, build, commit, catalogue_hash}` |
| `GET /v1/handshake` | pairing token | a challenge |
| `POST /v1/handshake` | pairing token | a session token |
| `DELETE /v1/handshake` | session | ends the session |
| `GET /v1/catalogue` | session | every field and operation, with schemas |
| `GET /v1/fields/{id}?<param>=<value>...` | session | read a field |
| `PUT /v1/fields/{id}` body `{"value", "params"?, "label"?}` | session | write a field |
| `POST /v1/ops/{op_id}` body = the parameters | session | run any operation of the catalogue |
| `GET /v1/jobs/{id}` | session | a long-running operation's state |
| `GET /v1/text` | session | the text sources |
| `GET /v1/text/{source}?from_line=N&max_lines=M` | session | lines of a text source |
| `GET /v1/events` (WebSocket) | session | the window's events |

Field ids holding braces are sent percent-encoded. A destructive operation
needs `"confirm": true` in its body, or it answers `428 confirm_required`
with `details.plan_op`, the read-only operation that says what it would do.
A long-running operation answers `202` with `{job_id, op, state}` at once;
follow it with `GET /v1/jobs/{id}`.

Commands run on the window's own thread, one at a time, in arrival order.
Each call has a 30-second limit (`504 timeout`; `details.started` says
whether it had begun). While a dialog is open in the window, commands answer
`409 busy` with `details.reason = "modal_dialog"`. Until the window has
finished starting, every route but `/v1/health` answers `503 not_ready`.

## The envelope

Success: `{"ok": true, "op": "<id>", "result": <JSON>}`.

Failure: `{"ok": false, "op": "<id or null>", "error": {"code", "message", "details", "field"?}}`.

| Code | Status | Meaning |
|---|---|---|
| `validation_failed` | 422 | a parameter or value is wrong (`details.errors`) |
| `not_found` | 404 | no such field, operation, job or text source |
| `conflict` | 409 | the state does not allow it |
| `precondition_failed` | 412 | a condition of the operation is not met |
| `not_applicable` | 422 | the field does not apply to this case |
| `no_case` | 409 | no project is open |
| `busy` | 409 | the window is busy (a solver runs, a dialog is open) |
| `confirm_required` | 428 | a destructive operation without `"confirm": true` |
| `persistence_failed` | 500 | the case could not be saved |
| `cancelled` | 409 | the operation was cancelled |
| `execution_failed` | 500 | the operation failed |
| `not_ready` | 503 | the window has not finished starting (`Retry-After: 1`) |
| `internal_error` | 500 | an unexpected failure |
| `bad_request` | 400 | the body is not a JSON object, or a query value is malformed |
| `unauthorized` | 401 | no token, or a wrong or expired one (`WWW-Authenticate: Bearer`) |
| `client_not_trusted` | 403 | the pairing token without a completed handshake, or a refused handshake |
| `too_many_attempts` | 429 | too many failed handshakes (`Retry-After`) |
| `origin_not_allowed` | 403 | a web page of another origin |
| `path_not_allowed` | 403 | a path parameter outside the allowed folders |
| `route_not_found` | 404 | no such route |
| `method_not_allowed` | 405 | the route does not take this method |
| `payload_too_large` | 413 | the body is over 1 MiB |
| `host_not_allowed` | 421 | the `Host` header is not 127.0.0.1 or localhost |
| `timeout` | 504 | the window did not answer within 30 seconds |

## Events: `GET /v1/events`

A WebSocket. Send the session token in the opening request's
`Authorization: Bearer` header (it is never read from the URL). A refused
opening request gets the HTTP answer and envelope of the table above (`401`,
`403`) instead of an upgrade.

Query: `since=<seq>` replays every event after `seq` that is still held
(the last 2000) before the live ones; `topics=a,b` keeps only those topics.

Frames from the window (JSON text):

| Frame | When |
|---|---|
| `{"type": "hello", "seq", "oldest_seq", "queue_limit", "ping_interval_s", "since"?, "missed"?}` | first; `missed` is true when some events after `since` are no longer held |
| `{"type": "event", "seq", "topic", "data", "time"}` | each event; `seq` rises by one per event, from 1 at each start of the API |
| `{"type": "dropped", "count", "first_seq", "last_seq", "total"}` | events this socket lost because it read too slowly |
| `{"type": "ping", "seq"}` | after 15 seconds without a frame |
| `{"type": "pong"}` | the answer to a text frame `ping` from the client |
| `{"type": "closing", "reason"}` | then the close: 1001 when the window closes, 4401 when the session ended |

Topics: `operation.started`, `operation.finished` (`op`, `ok`, `code`,
`duration_ms`), `store.changed`, `job.started`, `job.finished`,
`case.opened`, `case.closed`, `run.state` (`state`), `run.progress`
(`text`), and any topic the window adds later.

Each socket has its own queue of 256 frames. When it is full, newer events
for that socket are dropped (the queued ones keep their order); when room
returns the socket receives one `dropped` frame for the unbroken range it
lost, and may reconnect with `since=<first_seq - 1>` to fetch it.

## Text by reading: `GET /v1/text`

`GET /v1/text` lists the sources: `run.progress` (the run progress text the
window shows, last 5000 lines) and every operation of the catalogue whose
`result` is `text_lines`. `GET /v1/text/{source}?from_line=N&max_lines=M`
answers `{lines, from_line, next_line, first_line, end_line, truncated}`. Line
numbers count from 1 since the API started; to follow a source, ask again
with `from_line=next_line`. `truncated` is true when lines before
`first_line` are no longer held.

## Limits of the protection

Stated plainly:

- **A program running as you can read the token.** The discovery file and the
  window's memory are readable by your own programs. The token keeps out
  other users' programs and web pages, not your own.
- **The handshake stops casual clients, not a determined local attacker.**
  Anyone able to read the window's memory, or a private key stored on this
  PC, can act as a trusted client.
- **Whoever builds the application decides whom it trusts.** FoamFlow is
  free software (GPL-3). Anyone can rebuild it with other keys in
  `TRUSTED_CLIENT_KEYS`, or without the check.
- **Nothing stops a program clicking the window**, as a person would.
- **The API can do what you can do in the window**: start a solver, delete
  results, change settings. Destructive operations ask for `"confirm":
  true`; that is a guard against mistakes, not against intent.
