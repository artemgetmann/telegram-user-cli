"""Non-secret account bindings (one default, optional named ones); delegates to the CLI via exec."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sys

from . import __version__

try:
    import fcntl
except ImportError:  # --add-account then refuses rather than racing
    fcntl = None


HELP = """Usage: telegram-user-bound [--account NAME] <command> [arguments]
       telegram-user-bound [--account NAME] --check-binding
       telegram-user-bound --list-accounts
       telegram-user-bound --add-account NAME [--session /absolute/new.session]

Runs the existing telegram-user CLI with one operator-selected binding.
Configuration: $TELEGRAM_USER_BINDING (absolute JSON path), otherwise
$XDG_CONFIG_HOME/telegram-user/binding.json, default ~/.config/telegram-user/binding.json.

Named accounts: --account NAME must come first and selects only
$XDG_CONFIG_HOME/telegram-user/bindings/NAME.json (same schema). Names are 1-32
lowercase letters, digits or hyphens, starting and ending with a letter or digit.
An unknown name fails; there is no fallback to the default binding. --account
together with $TELEGRAM_USER_BINDING is refused. Without --account nothing changes.
--list-accounts prints names and binding paths from that directory only; it opens
no binding, credential, session or lock and never scans for sessions.
--add-account writes only a new binding file: env_file and shared_locks by reference
from the default binding, plus a new session path (default
$XDG_DATA_HOME/telegram-user/accounts/NAME/user.session). It refuses an existing
binding, an existing session path, or a session used by another binding. It never
creates or copies a session, reads credential values, or logs in. Login is a human
step: telegram-user-bound --account NAME login --phone NUMBER in their own terminal.

Required non-secret JSON (version 1):
  {"version": 1, "env_file": "/private/account.env",
   "session": "/private/account.session",
   "shared_locks": ["/private/machine.lock", "/private/legacy.lock"]}

Paths must be absolute; session must end in .session. shared_locks must be explicit
(an empty list is only appropriate after all shared-lock users have transitioned).
Do not put credential values in this file. Existing credentials are read only by
the normal CLI from env_file. Child TELEGRAM_API_ID/TELEGRAM_API_HASH are removed.
Caller --env-file/--session/--lock/--shared-lock overrides are rejected.

--check-binding validates configuration only; it never opens credentials, sessions,
or locks. --help needs no binding. For command options: telegram-user <command> --help.
Examples: telegram-user-bound inbox --unread --limit 200 --scan-limit 3000 --json
          telegram-user-bound read --chat TARGET --limit 5 --format compact
No migration, installation, account discovery, login, or automatic retry occurs.
"""


def fail(code: str, message: str) -> int:
    print(json.dumps({"error": {"code": code, "message": message}}), file=sys.stderr)
    return 2


ACCOUNT_NAME = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?")
NAME_RULE = ("Account names are 1-32 lowercase letters, digits or hyphens, "
             "starting and ending with a letter or digit.")


class AccountError(Exception):
    """A refusal with a fixed code; messages never contain configuration values."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "telegram-user"


def config_path() -> Path:
    explicit = os.environ.get("TELEGRAM_USER_BINDING")
    path = Path(explicit) if explicit is not None else config_home() / "binding.json"
    if not path.is_absolute():
        raise ValueError("Binding configuration path must be absolute.")
    return path


def bindings_directory() -> Path:
    path = config_home() / "bindings"
    if not path.is_absolute():
        raise ValueError("Binding configuration path must be absolute.")
    return path


def account_path(name: str) -> Path:
    # fullmatch: no separators, dots, uppercase, whitespace or trailing newline.
    if not isinstance(name, str) or not ACCOUNT_NAME.fullmatch(name):
        raise AccountError("E_BINDING_ACCOUNT", NAME_RULE)
    return bindings_directory() / (name + ".json")


def configured_accounts() -> list[tuple[str, Path]]:
    # Directory entries only: no binding is opened and nothing else is scanned.
    directory = bindings_directory()
    try:
        names = os.listdir(directory)
    except FileNotFoundError:
        return []
    return [(name[:-5], directory / name) for name in sorted(names)
            if name.endswith(".json") and ACCOUNT_NAME.fullmatch(name[:-5])]


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate binding keys are not allowed.")
        result[key] = value
    return result


def absolute_path(value) -> str:
    if not isinstance(value, str) or not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Binding selectors must be nonempty absolute paths without control characters.")
    if not Path(value).is_absolute():
        raise ValueError("Binding selectors must be absolute paths.")
    return value


def load_binding(path: Path | None = None) -> dict:
    # Only this non-secret config is opened. No existence probes or reads of targets.
    with (path or config_path()).open("rb") as stream:
        raw = stream.read(16_385)
    return parse_binding(raw)


def parse_binding(raw: bytes) -> dict:
    if len(raw) > 16_384:
        raise ValueError("Binding exceeds the 16 KiB configuration limit.")
    data = json.loads(raw, object_pairs_hook=unique_object)
    if not isinstance(data, dict) or set(data) != {"version", "env_file", "session", "shared_locks"}:
        raise ValueError("Binding requires exactly version, env_file, session and shared_locks.")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("Unsupported binding version.")
    for name in ("env_file", "session"):
        data[name] = absolute_path(data[name])
    # Avoid the transport's automatic suffix changing the selected database identity.
    if not data["session"].endswith(".session"):
        raise ValueError("Binding session must end in .session.")
    if not isinstance(data["shared_locks"], list):
        raise ValueError("Binding shared_locks must be an explicit list.")
    data["shared_locks"] = [absolute_path(path) for path in data["shared_locks"]]
    return data


def same_file_identity(path: str) -> str:
    # The file the transport would really use: it appends .session whenever the
    # final suffix differs. Path arithmetic and symlink resolution only; never opened.
    if Path(path).suffix != ".session":
        path += ".session"
    return os.path.realpath(path).casefold()


@contextmanager
def exclusive_additions(directory: Path):
    # One add at a time per bindings directory: the ownership scan and the
    # publication of the new binding must not interleave with another add.
    if fcntl is None:
        raise AccountError("E_BINDING_CONFIG", "--add-account requires POSIX file locking; "
                           "nothing was changed.")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def add_account(arguments: list[str]) -> int:
    usage = AccountError("E_USAGE", "Usage: telegram-user-bound --add-account NAME [--session PATH]")
    values: dict[str, str] = {}
    tokens = iter(arguments)
    for token in tokens:
        flag, separator, value = token.partition("=")
        if flag not in ("--add-account", "--session") or flag in values:
            raise usage
        values[flag] = value if separator else next(tokens, None)
        if values[flag] is None:
            raise usage
    name, session = values["--add-account"], values.get("--session")
    target = account_path(name)
    source = load_binding()  # the default binding: references only, no credential values
    if session is None:
        data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
        session = str(data_home / "telegram-user" / "accounts" / name / "user.session")
    session = absolute_path(session)
    # Stricter than load_binding: reject names such as "/x/.session" that the
    # transport would rewrite, so the path checked here is the path used later.
    # Other spellings of one file ("x.session/", "a/../x.session") are refused too:
    # the string stored is exactly the string checked for ownership and existence.
    if Path(session).suffix != ".session" or not session.endswith(".session") \
            or session != os.path.normpath(session):
        raise ValueError("New session must be a normalized absolute path ending in .session.")
    data = {"version": 1, "env_file": source["env_file"], "session": session,
            "shared_locks": source["shared_locks"]}
    payload = (json.dumps(data, indent=2) + "\n").encode("utf-8")
    # The exact bytes to be written must load: no successful add leaves an unusable binding.
    if parse_binding(payload) != data:
        raise ValueError("New binding would not load unchanged; nothing was changed.")
    def refuse_if_taken():
        if os.path.lexists(target):
            raise AccountError("E_BINDING_EXISTS", "That account already has a binding; nothing was changed.")
        taken = {same_file_identity(source["session"])}
        for _, other in configured_accounts():
            try:
                taken.add(same_file_identity(load_binding(other)["session"]))
            except (OSError, ValueError):
                raise AccountError("E_BINDING_CONFIG", "Another account binding is unreadable or invalid, so "
                                   "session uniqueness cannot be proven; nothing was changed.") from None
        if same_file_identity(session) in taken:
            raise AccountError("E_SESSION_IN_USE", "That session path belongs to another binding. "
                               "Each account needs its own session; nothing was changed.")
        if os.path.lexists(session):
            raise AccountError("E_SESSION_EXISTS", "That session path already exists. --add-account only "
                               "prepares a new, not-yet-logged-in account; nothing was changed.")

    # With no bindings directory yet there are no siblings to race with, so check
    # first and let a refusal create nothing. Otherwise every check runs under the lock.
    if not os.path.lexists(target.parent):
        refuse_if_taken()
    with exclusive_additions(target.parent):
        refuse_if_taken()
        # Publish atomically: readers see either no binding or a complete one,
        # and link() refuses an existing name instead of overwriting it.
        staged = target.with_name(f".{name}.{os.getpid()}.tmp")
        descriptor = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
            os.link(staged, target)
        except FileExistsError:
            raise AccountError("E_BINDING_EXISTS",
                               "That account already has a binding; nothing was changed.") from None
        finally:
            os.unlink(staged)
    # --account refuses to run while the environment selector is set, so the
    # follow-up commands must drop it for that one invocation.
    run = ("env -u TELEGRAM_USER_BINDING " if "TELEGRAM_USER_BINDING" in os.environ else "") \
        + f"telegram-user-bound --account {name}"
    print(json.dumps({
        "ok": True, "account": name, "binding_path": str(target), "binding": data,
        "per_session_lock": session + ".lock", "logged_in": False,
        "login_command": f"{run} login --phone <their number>",
        "status_command": f"{run} status --json",
        "next_step": ("Not logged in yet. The account owner runs this in their own terminal and types "
                      "the Telegram code and any 2FA password at the prompts: "
                      f"{run} login --phone <their number>. "
                      "An agent must not run the login, or read or relay the code or password. "
                      f"Afterwards verify with: {run} status --json")}))
    return 0


def main() -> int:
    argv = sys.argv[1:]
    if not argv or argv in (["--help"], ["-h"]):
        print(HELP, end="")
        return 0
    if argv == ["--version"]:
        print(f"telegram-user-bound {__version__}")
        return 0
    account = selected = None
    try:
        if argv == ["--list-accounts"]:
            accounts = configured_accounts()
            print(json.dumps({"ok": True, "directory": str(bindings_directory()),
                              "accounts": [{"name": name, "binding_path": str(path)}
                                           for name, path in accounts]}))
            return 0
        if argv[0].split("=", 1)[0] == "--add-account":
            return add_account(argv)
        if argv[0].split("=", 1)[0] == "--account":
            # Leading position only, so later payload tokens are never reinterpreted.
            account = argv[0][10:] if "=" in argv[0] else (argv[1] if len(argv) > 1 else "")
            argv = argv[1:] if "=" in argv[0] else argv[2:]
            selected = account_path(account)
            if "TELEGRAM_USER_BINDING" in os.environ:
                raise AccountError("E_BINDING_CONFLICT", "--account and $TELEGRAM_USER_BINDING both "
                                   "select a binding; use exactly one. No operation was started.")
            if not argv:
                raise AccountError("E_USAGE", "Expected a command after --account NAME.")
    except AccountError as error:
        return fail(error.code, str(error))
    except FileNotFoundError:
        return fail("E_BINDING_CONFIG", "Default binding file not found; --add-account takes its "
                    "env_file and shared_locks references from it. Nothing was changed.")
    except (json.JSONDecodeError, UnicodeError):
        return fail("E_BINDING_CONFIG", "Binding is not valid JSON; credential values do not belong in it.")
    except ValueError as error:
        return fail("E_BINDING_CONFIG", str(error))
    except OSError:
        return fail("E_BINDING_CONFIG", "Could not read or write binding configuration; no operation was started.")
    if argv != ["--check-binding"]:
        from .cli import build_parser, normalize_globals

        try:
            # Use the real parser: payloads that resemble options remain payloads,
            # while parsed selector overrides (including abbreviations) fail closed.
            args = build_parser().parse_args(normalize_globals(argv))
        except ValueError:
            return fail("E_USAGE", "Invalid command. Use telegram-user <command> --help.")
        if args.env_file is not None or args.session is not None or args.lock is not None or args.shared_lock:
            return fail("E_BINDING_OVERRIDE", "Account/session/lock overrides are disabled; use telegram-user for explicit selectors.")
    try:
        data = load_binding(selected)
    except FileNotFoundError:
        if account is not None:
            # The name passed strict validation, so echoing it reveals nothing else.
            return fail("E_BINDING_ACCOUNT", f"No account named '{account}' is configured, and no other "
                        "account was used. See --list-accounts, or --add-account to create it.")
        return fail("E_BINDING_CONFIG", "Binding file not found. Run telegram-user-bound --help for configuration.")
    except PermissionError:
        return fail("E_BINDING_CONFIG", "Binding file is not readable; ask its operator to check access.")
    except (json.JSONDecodeError, UnicodeError):
        return fail("E_BINDING_CONFIG", "Binding is not valid JSON; credential values do not belong in it.")
    except ValueError as error:
        # These messages come only from our fixed schema checks, never config values.
        return fail("E_BINDING_CONFIG", str(error))
    except OSError:
        return fail("E_BINDING_CONFIG", "Could not read binding configuration; no operation was started.")
    if argv == ["--check-binding"]:
        named = {} if account is None else {"account": account, "binding_path": str(selected)}
        print(json.dumps({"ok": True, **named, "binding": data,
                          "per_session_lock": data["session"] + ".lock"}))
        return 0
    prefix = ["--env-file", data["env_file"], "--session", data["session"],
              "--lock", data["session"] + ".lock"]
    for lock in data["shared_locks"]:
        prefix.extend(["--shared-lock", lock])
    environment = os.environ.copy()
    environment.pop("TELEGRAM_API_ID", None)
    environment.pop("TELEGRAM_API_HASH", None)
    try:
        # No shell, child supervisor, retry, stdin read, or deadline of our own.
        # exec preserves PID, file descriptors, signals and the caller's deadline.
        # Pin the package root already selected by the console/source launcher.
        # Unlike -m, this replaces Python's implicit cwd search entry without
        # rewriting PYTHONPATH or any unrelated child environment value.
        bootstrap = ("import sys; sys.path[0]=sys.argv.pop(1); import runpy; "
                     "runpy.run_module('telegram_user_cli',run_name='__main__')")
        package_root = str(Path(__file__).resolve().parent.parent)
        os.execve(sys.executable,
                  [sys.executable, "-c", bootstrap, package_root, *prefix, *argv], environment)
    except OSError:
        return fail("E_BINDING_EXEC", "Could not execute the existing CLI; no operation was retried.")
    return 0  # Reachable only when exec is replaced by an offline test double.


if __name__ == "__main__":
    raise SystemExit(main())
