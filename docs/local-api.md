# Local API

For scripts and programs on this computer. It offers the same operations as the [MCP server](connect-your-ai.md), listens on 127.0.0.1 only, and refuses requests from web pages.

```sh
lanternkit token create "my script" --allow read run --days 7
lanternkit api --workspace ~/incidents
```

The first command shows the access token once. Save it in a file only you can read. This one keeps it out of your command history:

```sh
umask 077; read -rsp "Token: " T; printf 'Authorization: Bearer %s' "$T" > ~/.lantern-header; unset T
```

| Permission | Lets a program |
|---|---|
| `read` | See tools, runs and results |
| `run` | Run tools and cancel runs |
| `ask` | Ask you to save or change something. You answer on the Requests screen or with `lanternkit approvals` |

Add `--tool outageloom` to limit a token to one tool. `lanternkit token list` shows your tokens, and `lanternkit token revoke ID` stops one at once.

The full description is at `/v1/openapi.json`, or run `lanternkit api --openapi`. The part after `/v1/` changes only if a change would break your program.

## curl

```sh
curl -s -H @"$HOME/.lantern-header" -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8770/v1/operations/outageloom_sample
```

`-H @file` reads the header from the file, so the token doesn't show in your process list.

## Python and TypeScript

[examples/api_outage.py](../examples/api_outage.py) and [examples/api_outage.mts](../examples/api_outage.mts) run the made-up outage and read its report. Both take the token from `~/.lantern-header` and need nothing installed. The TypeScript one runs directly in Node 22.18 or later.

## Answers

| Status | Meaning |
|---|---|
| 200 | The result |
| 400 | The input was wrong. `error` says how |
| 401 | The token is missing, wrong, expired or revoked |
| 403 | The token doesn't allow this, or the request came from a web page |
| 404 | No such operation |
| 429 | Too many wrong tokens. Wait a minute |

A long run comes back with `"state": "running"` and a `run_id`. Ask `lantern_run_status` about it, or stop it with `lantern_run_cancel`.
