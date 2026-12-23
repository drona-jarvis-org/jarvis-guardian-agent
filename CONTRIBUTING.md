# Contributing

## Setting up

```bash
git clone https://github.com/drona-jarvis-org/jarvis-guardian-agent.git
cd jarvis-guardian-agent
python -m venv .venv && source .venv/bin/activate
pip install -e .
```

You need a server to talk to. Run one from
[jarvis-guardian-server](https://github.com/drona-jarvis-org/jarvis-guardian-server)
— `JG_MODE=regex` starts in about a second and needs no model download, which
makes it the right target for agent development. The agent talks to the
**control plane**, on `:8610`; the detection engine behind it is internal and
is not published:

```bash
jarvis-guardian --set-server http://localhost:8610
jarvis-guardian --status
```

`pip install -e .` points the `jarvis-guardian` binary at the working tree, so
an edit takes effect on the next invocation. That matters here: the hooks
spawn the binary fresh for every event, so there is nothing to restart.

### Seeing what a hook actually did

The hooks run inside the IDE with no terminal attached, so `print` goes
nowhere. Use the debug log:

```bash
tail -f ~/.jarvis_guardian/debug.log
jarvis-guardian --logs --logs-n 20      # the audit log
jarvis-guardian --last-block            # the most recent block
```

You can also drive a hook directly, which is far faster than reproducing
through the editor:

```bash
echo '{"prompt":"my aadhaar is 3456 7890 9014"}' \
  | jarvis-guardian --claude_hook UserPromptSubmit
```

The hook name is the argument; the event payload is JSON on stdin.

## Where to start

**The numbered-menu fallback for Cursor and Codex.** On Linux and Windows
there is no native dialog, so `ask_remediation` returns `unavailable`.
`cli/claude_hook.py` handles that by blocking with a numbered menu and
remembering the pending decision, so the user's next message carries the
answer. `cli/cursor_hook.py` and `cli/codex_hook.py` do not handle it at all,
which makes them block-only off macOS. Copying that pattern is the single most
valuable change available here.

**Linux and Windows notifications.** `notify()` in `cli/_audit.py` returns
early on anything but macOS. `notify-send` and a Windows toast would be a
contained addition.

**Another editor.** The hook layer is three files over one shared decision
path. A fourth is mostly a matter of that editor's hook format and where its
global config lives.

**A case where the agent got in your way.** A prompt that should not have been
flagged, or a dialog at the wrong moment, is a real bug. A security tool that
people route around protects nobody, so friction reports are treated as
seriously as misses.

## The one rule

**Once content is flagged, never treat "could not ask" as consent.** If a
dialog cannot be drawn, a timeout fires, or anything raises after a flag, the
content does not go to the model.

Note what this rule is *not*: when the agent cannot inspect at all — no server
configured, or the server unreachable — the hooks deliberately pass the
content through and log `fail-open`. That is a product decision (an IDE that
breaks when a scanner is down gets uninstalled), not an oversight, and
[SECURITY.md](SECURITY.md) states it plainly. Do not "fix" it silently; if you
want a strict mode, add it as an opt-in setting so the behaviour stays
something a deployer chose.

There is a real difference between `stop` (the user said no) and `unavailable`
(we could not ask), and the code keeps them apart deliberately — `unavailable`
is the signal to find another way to ask. Please preserve that distinction;
collapsing them is how a fallback quietly becomes a dead end.

## Code

- Python 3.10+. The agent ships as a self-contained binary and runs on
  developers' machines, so the dependency list stays tiny — `requests` and
  `psutil`. A new runtime dependency needs a reason in the pull request.
- Standard library over a package wherever it is close.
- Comments explain **why**. The non-obvious reasoning is the part worth
  writing down.
- Platform-specific code goes behind an explicit `sys.platform` check with a
  defined behaviour for the other platforms — not an exception, and not a
  silent pass that lets content through.

## Testing a change end to end

1. `jarvis-guardian --guard` to install the hooks.
2. Open the IDE and send something that should be flagged.
3. `tail -f ~/.jarvis_guardian/debug.log` in another terminal.
4. `jarvis-guardian --unguard` when you are done.

Use synthetic values. **Never put real personal data in an issue, a test or a
commit** — the server repository's `config/entities/` lists the formats, so a
value of the right shape is easy to construct.

## Pull requests

One logical change each. Say what changed and why it was wrong before — and
for anything touching the decision path, say explicitly what happens when it
fails.

## Security

Do not open a public issue for a bypass. See [SECURITY.md](SECURITY.md).
