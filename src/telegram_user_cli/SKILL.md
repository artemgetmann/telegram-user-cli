---
name: telegram-user-cli
description: Use the standalone telegram-user CLI to read, send, reply, or wait through an account owner's real Telegram account, including DMs and forum topics. This uses a user session rather than a bot token.
---

# Telegram User CLI

Use `telegram-user` for the account owner's authorized Telegram operations.
It requires an existing installation and owner-provided API credentials and login.
Read `telegram-user --help` and the relevant command's help if syntax is uncertain.

If the operator has explicitly configured `telegram-user-bound`, prefer that named
entrypoint consistently for execution against its selected account. It uses the same
command arguments but refuses account/session/lock overrides. Discover it with
`telegram-user-bound --help`; validate only configuration with `--check-binding`.
Do not fall back to unbound defaults when a binding is missing or invalid. The binding
file holds path references only, never credential values. Commands shown below use
the underlying CLI name; substitute the configured bound entrypoint when selected.

## Choosing the account

One machine can hold several accounts under names the owner chose. Every command
runs as exactly one of them:

- `telegram-user-bound <command>` is the default account.
- `telegram-user-bound --account NAME <command>` is the named account. `--account`
  must come first. An unknown name is an error; it never falls back to the default.
- `telegram-user-bound --list-accounts` prints the configured names. It reads only
  the bindings directory. Never search the disk for sessions or other accounts.

Rules:

1. If named accounts exist and the owner did not say which account, and it is not
   obvious from their request, ask. The default account is not the answer to an
   unclear request. Do not guess, and do not decide from which account "has the chat".
   When `--list-accounts` shows no named accounts, the default account is the only one.
2. Never try the same send, reply or other mutation on a second account because the
   first failed or looked wrong. Report the failure and ask.
3. Before the first write on an account in a task, run `status --json` on that same
   account and check it is the identity the owner meant.
4. Chat ids, message ids, topic anchors and read-back results belong to the account
   that returned them. They are not evidence about another account; resolve the
   chat again on the account you will write from.
5. Keep the same `--account` on every command of one exchange, including the read-back.

Adding an account, only when the owner asks (for example "add an account called NAME"):

1. Run `telegram-user-bound --add-account NAME`. It writes one non-secret binding
   file that reuses the default account's credential-file and lock references and
   names a new, empty session path. It does not log in. If it refuses (name taken,
   session path exists or is used by another account), report that; do not work
   around it by editing, copying or moving binding or session files.
2. Tell the owner the exact next step it prints (`next_step`): they run
   `telegram-user-bound --account NAME login --phone NUMBER` in their own terminal
   and type the Telegram code and any 2FA password at the prompts. If the printed
   command differs from this example, the printed one is correct (it drops
   `TELEGRAM_USER_BINDING` when that is set); relay it as is.
3. Do not run that login yourself, and never ask for, read, store or relay a login
   code or 2FA password. Wait for the owner to say login is done.
4. Then run the `status_command` it printed (normally
   `telegram-user-bound --account NAME status --json`), exactly as printed, to confirm.

## Workflow

1. Run `telegram-user doctor` for local setup. `status` verifies actual authentication.
2. If the exact chat is unknown, discover it with `inbox`. Never guess a recipient.
3. Read the exact chat with `read --chat TARGET --limit 5` when context is requested
   or immediately before an authorized reply. Preparing a draft alone does not
   authorize browsing another person's conversations.
4. Preserve the exact approved message in a UTF-8 file with the runtime's native
   file-writing tool. Call `send --chat TARGET --message-file ABSOLUTE_PATH`.
   If the runtime can supply atomic stdin, `--message-file -` also works.
5. Send only within the account owner's explicit recipient, wording, and timing
   authorization. Changes to the draft require renewed approval unless already authorized.
6. Inspect the send result and read back its `message.message_id` in the exact chat.
   A submitted request is not proof that the intended message appears there.

Use `--reply-to MESSAGE_ID` for a reply. For forum topics, resolve an exact title
with `topic-resolve`, then use its `topic_anchor` with read/send. Duplicate titles
are ambiguous; do not select one from neighboring chat messages.

## Useful commands

```sh
telegram-user inbox --unread --dm-only --limit 10
telegram-user read --chat @username --limit 5
telegram-user send --chat @username --message-file /private/path/message.txt
telegram-user send --chat @username --reply-to 123 --message-file /private/path/reply.txt
telegram-user wait --chat @username --after-id 123 --timeout 60
```

Apply `--env-file` or `--session` only when the owner supplied that exact configuration.
Never discover or copy another application's session automatically. Never expose API
hashes, login codes, 2FA passwords, session bytes, or private chats in logs or public output.

`wait` reads only. It does not authorize an automatic reply or a background monitor.
Topic deletion, unread-state changes, joining via URL buttons, and uploads are external
actions and need owner authorization for the exact scope.

## Errors and partial success

Success is JSON on stdout; errors are JSON on stderr with nonzero exit status.
If a mutation times out, disconnects, or reports a send acknowledgement failure,
it may already have succeeded. Read the exact target before considering a retry.
Never automatically resend. Report delivery and dialog read-state as separate outcomes
when one succeeds and the other fails.

## Bounded triage and existing-account adoption

For an authorized broad sweep, use `inbox --unread --scan-limit 5000 --limit 5000`.
Report the filters, observation interval, and coverage fields. Only `exhausted=true`
proves dialog enumeration completed; scan, result, and output limits mean partial
coverage, including zero-match results. Do not silently widen or repeat a sweep.
Use marked `chat_id` for later commands, not the typed `peer_id` identity label.
`read --format compact` is available for context; raw reads retain exact whitespace.

Adoption requires explicit owner-approved account/session and credential selectors.
Use absolute session paths. Where clients share account state, supply every confirmed
transition lock through repeated `--shared-lock` flags. Do not infer those paths,
copy sessions, migrate pending login state, or change callers without cutover approval.
See `docs/adoption.md` in the source project for proof limits and rollout gates.
