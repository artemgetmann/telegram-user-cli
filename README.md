# Telegram User CLI

Let your agent read and send messages through your own Telegram account.

`telegram-user` is a standalone command line tool built on [Telethon](https://docs.telethon.dev).
It works with any agent that can run shell commands. No OpenClaw gateway or background
service is required. Operations return JSON, including message IDs for readback and replies.

```mermaid
flowchart LR
    agent["Your agent"] <-->|Commands / JSON| cli["telegram-user CLI"]
    cli <-->|Read / send| account["Your Telegram account<br/>DMs and forum topics"]
```

## Install

Python 3.10 or later. macOS and Linux are the initial supported platforms.

```sh
git clone https://github.com/artemgetmann/telegram-user-cli.git
cd telegram-user-cli
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/telegram-user --help
```

Or install the tagged release directly into an isolated environment:

```sh
uv tool install 'git+https://github.com/artemgetmann/telegram-user-cli.git@v0.1.0'
```

This release is distributed through GitHub. It is not published on PyPI.

## Connect your account

Create your own API application at [my.telegram.org/apps](https://my.telegram.org/apps).
[Telegram's instructions](https://core.telegram.org/api/obtaining_api_id) explain the API ID
and hash. These are application credentials. Login also needs your Telegram phone number,
the code Telegram sends you, and your 2FA password if enabled.

```sh
cp .env.example .env
chmod 600 .env
# Fill in TELEGRAM_API_ID and TELEGRAM_API_HASH in .env with your editor.
.venv/bin/telegram-user --env-file .env doctor
.venv/bin/telegram-user --env-file .env login --phone '+15550000000'
.venv/bin/telegram-user --env-file .env status --json
```

On a terminal, login prompts privately for the code and 2FA password. For staged agent
login, use `login --phone ... --secret-stdin code` or `--secret-stdin password` and supply
that one secret through stdin. A noninteractive login without a secret returns the
current `awaiting_code` or `awaiting_password` state.

Credentials can also be supplied through environment variables. Environment values win
over an explicitly selected env file. The CLI never auto-loads a nearby `.env` or adopts
credentials from another application.

The default session lives at `~/.local/share/telegram-user/user.session`, or under
`$XDG_DATA_HOME/telegram-user/`. Set `--session /absolute/path/account.session` or
`TELEGRAM_USER_SESSION` for a separate account. Session access is serialized by a lock.

## Use it

Examples assume `telegram-user` is on PATH and credentials are in your environment.
With the local virtual environment, use `.venv/bin/telegram-user --env-file .env` instead.

```sh
# Discover dialogs, then read one exact chat.
telegram-user inbox --unread --dm-only --limit 10
telegram-user read --chat @username --limit 5

# Start with Saved Messages, Telegram's chat with yourself.
telegram-user send --chat me --message 'hello from the terminal'
telegram-user read --chat me --limit 1

# Send exact generated text, including whitespace and literal backslashes.
telegram-user send --chat @username --message-file /path/to/message.txt
printf '%s' 'hello from my agent' | telegram-user send --chat me --message-file -

# Reply to a message ID returned by read.
telegram-user send --chat @username --reply-to 123 --message 'got it'

# Filter history or wait for a new inbound reply.
telegram-user read --chat @username --contains invoice --after-id 123
telegram-user wait --chat @username --after-id 123 --timeout 60

# Upload a document with an exact caption.
telegram-user send --chat me --media /path/to/document.pdf --caption-file /path/to/caption.txt

# Resolve a forum topic title, then use its returned topic_anchor.
telegram-user topic-resolve --chat=-1001234567890 --title 'Development'
telegram-user read --chat=-1001234567890 --topic-anchor 456 --limit 10
telegram-user send --chat=-1001234567890 --topic-anchor 456 --message 'hello topic'
```

Other commands: `precheck`, `topic-create`, `topic-delete`, `mark-read`, `mark-unread`,
`download`, `button-click`, and `logout`. Use `<command> --help` for exact arguments.
`skill` prints the bundled agent instructions. `doctor` checks local setup without
network access; `status` checks actual authentication with Telegram.

## Bounded inbox coverage (local candidate)

`inbox --scan-limit 5000 --limit 5000 --unread --json` opts into bounded coverage.
The result reports `scanned_count`, `returned_count`, both limits, a UTC observation
interval, `exhausted`, and `stop_reason` (`exhausted`, `scan_limit`, `result_limit`,
or `output_limit`). Reaching a budget never proves full enumeration. Without
`--scan-limit`, the existing result shape and limits remain unchanged.
Typed `peer_id` values identify namespaces; keep using marked `chat_id` for commands.

`read --format compact` prints the existing compact agent view; append `--json`
for its compact JSON projection. Default reads still return raw JSON and exact text.
Explicit session paths must be absolute. Repeated `--shared-lock /absolute/path`
options can serialize access with another client using those same lock files;
they never discover or adopt another application's account automatically.

See the [adoption checklist and gated rollout](docs/adoption.md) before changing
an installed caller. These source changes do not perform a cutover.

## Connect an agent

For agents that repeatedly use one account, the optional `telegram-user-bound`
entrypoint reads one operator-controlled, non-secret binding file. It pins the env
file, session and shared locks, rejects caller selector overrides, and delegates to
the existing CLI without a shell. `telegram-user-bound --help` needs no configuration;
`--check-binding` validates configuration without opening any selected target.
See [agent binding](docs/agent-binding.md). Existing `telegram-user` commands and
defaults are unchanged. This source addition does not install or activate a binding.

### Choosing the account

`telegram-user-bound` can hold several accounts under names you choose. No flag means
the default binding, exactly as before. A named account is one more non-secret binding
file in `~/.config/telegram-user/bindings/NAME.json` (or under `$XDG_CONFIG_HOME`).

```sh
telegram-user-bound inbox --unread --limit 10               # default account
telegram-user-bound --account NAME inbox --unread --limit 10
telegram-user-bound --account NAME --check-binding           # config only
telegram-user-bound --list-accounts                          # names and binding paths
telegram-user-bound --add-account NAME                       # prepare a new account
```

`--account` must be the first argument. Names are 1-32 lowercase letters, digits or
hyphens. An unknown name fails; nothing falls back to the default account. Using
`--account` while `$TELEGRAM_USER_BINDING` is set is refused, because both select a binding.

To add an account, tell your agent "add an account called NAME". It runs
`--add-account NAME`, which writes only the new binding file: the same credential
file and shared locks as the default account (by reference, nothing is copied) and a
new session path, by default `~/.local/share/telegram-user/accounts/NAME/user.session`.
`--session /absolute/new.session` picks another new path. It refuses to overwrite a
binding or to use a session path that exists or belongs to another account. It never
logs in. You then log in yourself, in your own terminal:

```sh
telegram-user-bound --account NAME login --phone '+15550000000'
```

Type the code and any 2FA password at the prompts; the agent never sees them.

What the agent is told: ask when the account is unclear, never try the same send on
two accounts, run `status --json` on the chosen account before the first write, and
treat chat and message ids from one account as meaningless on another.
To use a session that is already logged in under a name, place its binding file in
the bindings directory by hand; `--add-account` is only for new, empty sessions.

Give your agent the output of `telegram-user skill`, or the bundled
[SKILL.md](src/telegram_user_cli/SKILL.md). The basic workflow is:
resolve the intended recipient, read the relevant chat, prepare exact text in a file,
get the account owner's authorization, send once, and read back the returned message ID.

Agents should use `--message-file` and `--caption-file`. Inline text is a convenience
for simple human input and rejects ambiguous multiline or backslash content.

For a runnable, account-free demonstration of that workflow:

```sh
.venv/bin/python examples/demo.py
```

The demo uses synthetic messages and clearly labels its transport fixture. It does
not connect to Telegram and is not evidence of live message delivery.
An [asciinema replay](examples/demo.cast) of the same fixture output is also included.

## Output and failure behavior

Success is one JSON record on stdout (except explicit compact text reads). Errors are JSON on stderr with a nonzero exit.
`--json` is accepted for clarity, but JSON is already the default. The `skill` command
prints Markdown instead. `--rpc-timeout` bounds each operation; `wait --timeout` bounds
the overall wait. `wait` returns `matched: false, timed_out: true` when no reply arrives.

Reading history does not mark it read. `mark-read` is explicit; a successful send
also acknowledges the dialog. An acknowledgement failure after sending is reported
as uncertain delivery. Read the exact target before deciding whether to retry.

A timeout or connection failure can happen after Telegram accepts a mutation.
The CLI does not automatically retry requests. Never blindly retry a send, topic
creation, or button action. Inspect the target first.

## Account security

Keep API hashes, login codes, passwords, and `.session` files private. A session file
grants account access. Use your own account with the owner's permission, respect
[Telegram's API terms](https://core.telegram.org/api/terms), and do not use this for spam.
`logout` clears only this CLI's selected local session artifacts. To revoke a remote
authorization, use Telegram Settings → Devices.

## Development

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pip install --no-deps -e .
.venv/bin/ruff check src tests
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m build --no-isolation
```

Tests use fake clients and temporary sessions. They never message real contacts.
See [architecture](docs/architecture/overview.md) for ownership and proof boundaries.

## License and provenance

MIT. The transport was extracted from the Telegram user tooling in a local OpenClaw
fork, then adapted for standalone installation and account storage. Telethon owns
the protocol implementation. Original MIT attribution is retained in [LICENSE](LICENSE).
See [PROVENANCE.md](PROVENANCE.md).
