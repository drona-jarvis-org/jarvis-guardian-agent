# Security

## Reporting a vulnerability

Report privately, not as a public issue: use GitHub's
[private vulnerability reporting](https://github.com/drona-jarvis-org/jarvis-guardian-agent/security/advisories/new).
If that is unavailable, open an issue saying only that you have a security
report and asking for a contact — no details.

Include the version (`jarvis-guardian --version`), the OS, the IDE, and the
smallest reproduction you have. **Do not include real sensitive data** — a
synthetic value of the same shape is enough.

## What matters most here

This agent sits between a developer and a model, and its most important
property is one you should know exactly, because it is not "blocks
everything":

**Once content has been inspected and flagged, nothing is sent until a choice
arrives.** "Could not ask the user" is never read as consent — a dialog that
cannot be drawn, a timed-out dialog, or an error in the decision path all stop
the content.

**But when the agent cannot inspect at all, the hooks let the content
through.** Specifically:

| Situation | Hooks | Claude Code masking gateway |
|---|---|---|
| No server configured | **passes through** | n/a |
| Server unreachable or degraded | **passes through**, logged as `fail-open` | **request fails** |
| Inspected, flagged, cannot ask | blocks | n/a |
| Inspected, flagged, user chose | as chosen | n/a |

This is deliberate: an IDE that stops working because a scanner is down gets
uninstalled, and a tool nobody runs protects nobody. It is still a real
property to plan around — **if you need a hard guarantee that nothing reaches
the model unscanned, use the masking gateway**, which fails closed, and do not
rely on the hooks alone.

If that trade is wrong for your deployment, a strict mode that fails closed on
an unreachable server would be a welcome contribution. The paths are marked:
search `fail-open` and `not configured` in `cli/`.

So the findings that matter most are bypasses:

- **A path to the model that skips inspection** while the server is healthy. A
  tool call, an MCP result, a file read, a paste, a shell command, or an IDE
  feature that is not hooked.
- **Content that was inspected and flagged going through anyway** — a dialog
  timeout, a hook error, or a race that is read as consent. This is the
  property above, and a break in it is a security bug.
- **A remediation that does not remediate.** Content reported as masked or
  anonymised that still carries the real value.
- **Hook persistence bypass** — a way to silently remove or neuter the hooks
  that leaves the tray still showing a healthy state.
- **A way to make the server look unreachable** to force the fail-open path.
- Anything that writes the inspected content to disk or sends it anywhere other
  than the configured server.

Out of scope: the fact that a user can uninstall the agent, or edit their own
`settings.json`. This is a guardrail for people who want it, not a mechanism
against the machine's own owner — and saying otherwise would be misleading
about what it does.

Also out of scope as *security* reports, but very welcome as ordinary issues:
a missed entity or a false positive. Those are detection-quality bugs and they
belong in
[jarvis-guardian-server](https://github.com/drona-jarvis-org/jarvis-guardian-server),
where the entity definitions live.

## What the agent sends, and where

Only to the server you configured with `--set-server`, over one
`/api/v1/guardian/inspect` call per reviewed item:

- the content being reviewed
- the IDE and hook that fired
- your API key

There is no telemetry, no analytics, and no second destination. Point it at a
server you run and nothing leaves your network.

Your API key is stored in `~/.jarvis_guardian/`. Changing servers clears the
previous server's key automatically, so a stale key cannot make the client
look signed in against a server it was never issued for.

The local audit log in `~/.jarvis_guardian/` records what was flagged and what
you chose. It is on your machine only, and it can contain excerpts of flagged
content — treat it as you would any file holding the data you were protecting.
