"""Agent binding tests use synthetic config and paths, never an account transport."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch

from telegram_user_cli import binding, cli, backend


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.config = self.root / 'binding.json'
        self.data = {'version': 1, 'env_file': str(self.root / 'credential fixture.env'),
                     'session': str(self.root / 'account Ю.session'),
                     'shared_locks': [str(self.root / 'machine.lock'), str(self.root / 'legacy.lock')]}
        self.config.write_text(json.dumps(self.data))
        self.environment = {'HOME': str(self.root), 'TELEGRAM_USER_BINDING': str(self.config)}

    def run_main(self, argv, *, environment=None):
        out, err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, environment or self.environment, clear=True), \
                patch.object(sys, 'argv', ['telegram-user-bound', *argv]), \
                patch.object(binding.os, 'execve') as execute, redirect_stdout(out), redirect_stderr(err):
            before = dict(os.environ)
            code = binding.main()
            self.assertEqual(dict(os.environ), before)
        return code, out.getvalue(), err.getvalue(), execute

    def test_selected_binding_and_all_locks_cannot_be_weakened_by_environment(self):
        env = dict(self.environment, TELEGRAM_USER_SESSION='/wrong.session',
                   TELEGRAM_USER_LOCK_PATH='/wrong.lock', TELEGRAM_API_ID='999',
                   TELEGRAM_API_HASH='fixture-ambient', UNRELATED='keep me')
        for key in ('OPENCLAW_HOME', 'OPENCLAW_STATE_DIR', 'OPENCLAW_CONFIG_PATH',
                    'OPENCLAW_LOG_DIR', 'OPENCLAW_PROFILE', 'OPENCLAW_LAUNCHD_LABEL'):
            env[key] = 'fixture unchanged ' + key
        code, out, err, execute = self.run_main(['inbox', '--json'], environment=env)
        self.assertEqual((code, out, err), (0, '', ''))
        execute.assert_called_once()
        executable, argv, child = execute.call_args.args
        self.assertEqual(executable, sys.executable)
        self.assertEqual(argv[:2], [sys.executable, '-c'])
        self.assertEqual(argv[3], str(Path(binding.__file__).resolve().parent.parent))
        parsed = cli.build_parser().parse_args(cli.normalize_globals(argv[4:]))
        self.assertEqual(parsed.session, self.data['session'])
        self.assertEqual(parsed.env_file, self.data['env_file'])
        self.assertEqual(parsed.lock, self.data['session'] + '.lock')
        self.assertEqual(parsed.shared_lock, self.data['shared_locks'])
        with patch.dict(os.environ, child, clear=True):
            locks = backend.resolve_session_lock_paths(Path(parsed.session), parsed.lock,
                                                       shared_locks=parsed.shared_lock)
        self.assertEqual(set(locks), {Path(parsed.lock), *map(Path, parsed.shared_lock)})
        self.assertEqual(child, {k: v for k, v in env.items()
                                 if k not in ('TELEGRAM_API_ID', 'TELEGRAM_API_HASH')})
        self.assertNotIn('/wrong.lock', list(map(str, locks)))

    def test_argument_tokens_preserved_with_unicode_spaces_option_payload_and_separator(self):
        cases = [
            ['send', '--chat', 'fixture', '--message', 'hello Юникод with spaces'],
            ['send', '--chat', 'fixture', '--message-file', '/fixture/space Ю.txt'],
            ['send', '--chat', 'fixture', '--message=--session'],
            ['send', '--chat', 'fixture', '--message=--shared-lock=/literal'],
            ['wait', '--chat', 'fixture', '--after-id', '12', '--timeout', '0.5'],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                code, _, _, execute = self.run_main(argv)
                self.assertEqual(code, 0)
                self.assertEqual(execute.call_args.args[1][-len(argv):], argv)

    def test_leading_separator_matches_underlying_parser(self):
        argv = ['--', 'inbox']
        try:
            cli.build_parser().parse_args(cli.normalize_globals(argv))
        except ValueError:
            code, out, err, execute = self.run_main(argv)
            self.assertEqual((code, out), (2, ''))
            self.assertEqual(json.loads(err)['error']['code'], 'E_USAGE')
            execute.assert_not_called()
        else:
            code, out, err, execute = self.run_main(argv)
            self.assertEqual((code, out, err), (0, '', ''))
            execute.assert_called_once()
            self.assertEqual(execute.call_args.args[1][-len(argv):], argv)

    def test_caller_selector_overrides_and_abbreviations_fail_before_exec(self):
        cases = [
            ['inbox', '--session', '/wrong.session'],
            ['--session=/wrong.session', 'inbox'],
            ['inbox', '--env-file=/wrong.env'],
            ['--env-f', '/wrong.env', 'inbox'],
            ['--sess', '/wrong.session', 'inbox'],
            ['inbox', '--lock', '/wrong.lock'],
            ['inbox', '--shared-lock=/extra.lock'],
            ['inbox', '--shared-lock='],
            ['inbox', '--ses', '/wrong.session'],
            ['--', 'inbox', '--session', '/wrong.session'],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                code, out, err, execute = self.run_main(argv)
                self.assertEqual(code, 2)
                self.assertEqual(out, '')
                self.assertIn(json.loads(err)['error']['code'], ('E_BINDING_OVERRIDE', 'E_USAGE'))
                execute.assert_not_called()

    def test_help_version_and_command_help_are_noninteractive_and_need_no_config(self):
        self.config.unlink()
        for argv in ([], ['--help'], ['--version']):
            code, out, err, execute = self.run_main(argv)
            self.assertEqual((code, err), (0, ''))
            self.assertTrue(out)
            execute.assert_not_called()
        code, out, _, _ = self.run_main(['--help'])
        self.assertIn('TELEGRAM_USER_BINDING', out)
        self.assertIn('--check-binding', out)
        self.assertIn('shared_locks', out)
        with patch.dict(os.environ, self.environment, clear=True), \
                patch.object(sys, 'argv', ['bound', 'inbox', '--help']), redirect_stdout(io.StringIO()), \
                self.assertRaises(SystemExit) as caught:
            binding.main()
        self.assertEqual(caught.exception.code, 0)

    def test_missing_invalid_duplicate_oversize_and_secret_config_fail_without_echo(self):
        payloads = [None, '{', '[]', json.dumps(dict(self.data, api_hash='DO_NOT_ECHO')),
                    json.dumps(dict(self.data, session='relative.session')),
                    json.dumps(dict(self.data, session='/missing-suffix')),
                    json.dumps(dict(self.data, version=True)),
                    json.dumps(dict(self.data, shared_locks=None)),
                    json.dumps(dict(self.data, shared_locks=['relative'])),
                    json.dumps(dict(self.data, env_file='/control\npath')),
                    '{"version":1,"version":1}', ' ' * 16_385]
        for payload in payloads:
            with self.subTest(payload=payload):
                if payload is None:
                    self.config.unlink(missing_ok=True)
                else:
                    self.config.write_text(payload)
                code, out, err, execute = self.run_main(['inbox'])
                self.assertEqual((code, out), (2, ''))
                self.assertEqual(json.loads(err)['error']['code'], 'E_BINDING_CONFIG')
                self.assertNotIn('DO_NOT_ECHO', err)
                execute.assert_not_called()

    def test_check_binding_opens_no_selected_targets_and_default_is_one_xdg_file(self):
        code, out, err, execute = self.run_main(['--check-binding'])
        self.assertEqual((code, err), (0, ''))
        result = json.loads(out)
        self.assertEqual(result['binding'], self.data)
        self.assertEqual(result['per_session_lock'], self.data['session'] + '.lock')
        self.assertEqual(list(self.root.iterdir()), [self.config])
        execute.assert_not_called()
        directory = self.root / 'configuration' / 'telegram-user'
        directory.mkdir(parents=True)
        self.config.replace(directory / 'binding.json')
        env = {'HOME': str(self.root), 'XDG_CONFIG_HOME': str(directory.parent)}
        self.assertEqual(self.run_main(['--check-binding'], environment=env)[0], 0)
        env['TELEGRAM_USER_BINDING'] = 'relative.json'
        self.assertEqual(self.run_main(['--check-binding'], environment=env)[0], 2)

    def test_config_failure_explains_safe_fix_without_echoing_values(self):
        self.config.unlink()
        self.assertIn('file not found', json.loads(self.run_main(['inbox'])[2])['error']['message'])
        self.config.write_text(json.dumps(dict(self.data, session='DO_NOT_ECHO')))
        error = self.run_main(['--check-binding'])[2]
        self.assertIn('absolute paths', error)
        self.assertNotIn('DO_NOT_ECHO', error)
        self.config.write_text('{DO_NOT_ECHO')
        error = self.run_main(['inbox'])[2]
        self.assertIn('valid JSON', error)
        self.assertNotIn('DO_NOT_ECHO', error)

    def test_exec_failure_is_structured_and_never_retried(self):
        with patch.dict(os.environ, self.environment, clear=True), \
                patch.object(sys, 'argv', ['bound', 'inbox']), \
                patch.object(binding.os, 'execve', side_effect=OSError('DO_NOT_ECHO')) as execute, \
                redirect_stderr(io.StringIO()) as error:
            self.assertEqual(binding.main(), 2)
        execute.assert_called_once()
        self.assertEqual(json.loads(error.getvalue())['error']['code'], 'E_BINDING_EXEC')
        self.assertNotIn('DO_NOT_ECHO', error.getvalue())

    def subprocess_environment(self):
        # Existing source only, no installation; environment and all paths synthetic.
        return dict(self.environment, PATH=os.environ.get('PATH', ''),
                    PYTHONDONTWRITEBYTECODE='1',
                    PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'),
                    TELEGRAM_API_ID='999', TELEGRAM_API_HASH='ambient-fixture')

    def test_real_exec_keeps_pid_exit_status_and_forwards_stdin(self):
        stub = self.root / 'probe.py'
        stub.write_text("import os,sys,json; print(json.dumps({'pid':os.getpid(),'argv':sys.argv[1:],'stdin':sys.stdin.read(),'ambient_hash':'TELEGRAM_API_HASH' in os.environ})); sys.exit(7)")
        code = textwrap.dedent(f'''
            import os,sys
            from telegram_user_cli import binding
            original=os.execve
            print(os.getpid(),flush=True)
            def probe(executable, argv, env):
                original(executable,[executable,{str(stub)!r},*argv[4:]],env)
            binding.os.execve=probe
            sys.argv=['bound','inbox']
            raise SystemExit(binding.main())
        ''')
        result = subprocess.run([sys.executable, '-c', code], input='exact Ю\n',
                                env=self.subprocess_environment(), text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 7, result.stderr)
        pid, output = result.stdout.splitlines()
        data = json.loads(output)
        self.assertEqual(data['pid'], int(pid))
        self.assertEqual(data['argv'][-1], 'inbox')
        self.assertEqual(data['stdin'], 'exact Ю\n')
        self.assertFalse(data['ambient_hash'])

    def test_real_child_doctor_uses_only_selected_fake_env_credentials(self):
        Path(self.data['env_file']).write_text('TELEGRAM_API_ID=123\n')  # hash deliberately absent
        result = subprocess.run([sys.executable, '-m', 'telegram_user_cli.binding', 'doctor', '--json'],
                                env=self.subprocess_environment(), text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['state'], 'missing_credentials')
        self.assertFalse(Path(self.data['session']).exists())
        self.assertFalse(Path(self.data['session'] + '.lock').exists())

    def test_console_launcher_pins_selected_package_despite_shadow_cwd(self):
        # Exercise actual exec with both site-packages-like and src layouts.
        import shutil

        hostile = self.root / 'caller cwd'
        shadow = hostile / 'telegram_user_cli'
        shadow.mkdir(parents=True)
        (shadow / '__init__.py').write_text('')
        (shadow / '__main__.py').write_text("raise SystemExit('SHADOW EXECUTED')")
        source = Path(binding.__file__).resolve().parent
        for layout in ('site-packages', 'src'):
            with self.subTest(layout=layout):
                selected = self.root / layout
                shutil.copytree(source, selected / 'telegram_user_cli')
                launcher = self.root / (layout + '-console.py')
                launcher.write_text(
                    "import sys; sys.path.insert(0," + repr(str(selected)) + "); "
                    "from telegram_user_cli.binding import main; raise SystemExit(main())")
                Path(self.data['env_file']).write_text('TELEGRAM_API_ID=123\n')
                env = self.subprocess_environment()
                # Do not let a globally reordered PYTHONPATH hide the regression.
                env.pop('PYTHONPATH')
                result = subprocess.run(
                    [sys.executable, str(launcher), 'doctor', '--json'], cwd=hostile,
                    env=env, text=True, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)['state'], 'missing_credentials')
                self.assertNotIn('SHADOW', result.stdout + result.stderr)
                self.assertFalse(Path(self.data['session']).exists())

    def test_caller_deadline_terminates_exec_process_without_a_supervisor(self):
        stub = self.root / 'sleep.py'
        stub.write_text('import time; time.sleep(30)')
        code = ("import os,sys; from telegram_user_cli import binding; original=os.execve; "
                f"binding.os.execve=lambda path,argv,env: original(path,[path,{str(stub)!r}],env); "
                "sys.argv=['bound','inbox']; binding.main()")
        process = subprocess.Popen([sys.executable, '-c', code], env=self.subprocess_environment(),
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            with self.assertRaises(subprocess.TimeoutExpired):
                process.communicate(timeout=0.5)
        finally:
            process.kill()
            process.communicate(timeout=5)
        self.assertLess(process.returncode, 0)


class AccountTests(unittest.TestCase):
    """Named accounts: temp config/data homes, no transport, session or lock files."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.home = self.root / 'config' / 'telegram-user'
        self.bindings = self.home / 'bindings'
        self.bindings.mkdir(parents=True)
        self.default = self.binding('default')
        (self.home / 'binding.json').write_text(json.dumps(self.default))
        self.work = self.binding('work')
        (self.bindings / 'work.json').write_text(json.dumps(self.work))
        self.environment = {'HOME': str(self.root / 'home'),
                            'XDG_CONFIG_HOME': str(self.root / 'config'),
                            'XDG_DATA_HOME': str(self.root / 'data')}

    def binding(self, label):
        return {'version': 1, 'env_file': str(self.root / 'shared fixture.env'),
                'session': str(self.root / 'sessions' / label / 'user.session'),
                'shared_locks': [str(self.root / 'machine.lock'), str(self.root / 'legacy.lock')]}

    def snapshot(self):
        return {str(path.relative_to(self.root)): path.read_bytes() if path.is_file() else None
                for path in sorted(self.root.rglob('*'))}

    def run_main(self, argv, *, environment=None):
        out, err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, environment or self.environment, clear=True), \
                patch.object(sys, 'argv', ['telegram-user-bound', *argv]), \
                patch.object(binding.os, 'execve') as execute, redirect_stdout(out), redirect_stderr(err):
            code = binding.main()
        return code, out.getvalue(), err.getvalue(), execute

    def selectors(self, execute):
        parsed = cli.build_parser().parse_args(cli.normalize_globals(execute.call_args.args[1][4:]))
        return {'version': 1, 'env_file': parsed.env_file, 'session': parsed.session,
                'shared_locks': parsed.shared_lock}, parsed

    def refused(self, argv, code, *, environment=None):
        before = self.snapshot()
        status, out, err, execute = self.run_main(argv, environment=environment)
        self.assertEqual((status, out), (2, ''), argv)
        self.assertEqual(json.loads(err)['error']['code'], code, argv)
        execute.assert_not_called()
        self.assertEqual(self.snapshot(), before)
        return json.loads(err)['error']['message']

    def test_no_flag_keeps_the_default_binding_and_its_exact_child_command(self):
        before = self.snapshot()
        code, out, err, execute = self.run_main(['inbox', '--json'])
        self.assertEqual((code, out, err), (0, '', ''))
        self.assertEqual(execute.call_args.args[1][4:], [
            '--env-file', self.default['env_file'], '--session', self.default['session'],
            '--lock', self.default['session'] + '.lock',
            '--shared-lock', self.default['shared_locks'][0],
            '--shared-lock', self.default['shared_locks'][1], 'inbox', '--json'])
        code, out, err, _ = self.run_main(['--check-binding'])
        self.assertEqual(json.loads(out), {'ok': True, 'binding': self.default,
                                           'per_session_lock': self.default['session'] + '.lock'})
        # The environment selector still wins when no account is named.
        other = self.root / 'explicit.json'
        other.write_text(json.dumps(self.binding('explicit')))
        env = dict(self.environment, TELEGRAM_USER_BINDING=str(other))
        _, _, _, execute = self.run_main(['inbox'], environment=env)
        self.assertEqual(self.selectors(execute)[0], self.binding('explicit'))
        other.unlink()
        self.assertEqual(self.snapshot(), before)

    def test_account_selects_only_its_named_binding(self):
        for argv in (['--account', 'work', 'send', '--chat', 'fixture', '--message=--account'],
                     ['--account=work', 'send', '--chat', 'fixture', '--message=--account']):
            with self.subTest(argv=argv):
                code, out, err, execute = self.run_main(argv)
                self.assertEqual((code, out, err), (0, '', ''))
                data, parsed = self.selectors(execute)
                self.assertEqual(data, self.work)
                self.assertEqual(parsed.lock, self.work['session'] + '.lock')
                self.assertEqual(execute.call_args.args[1][-4:], argv[-4:])
                self.assertNotIn('--account', execute.call_args.args[1][:-1])
        code, out, err, execute = self.run_main(['--account', 'work', '--check-binding'])
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out), {
            'ok': True, 'account': 'work', 'binding_path': str(self.bindings / 'work.json'),
            'binding': self.work, 'per_session_lock': self.work['session'] + '.lock'})
        execute.assert_not_called()
        self.assertFalse((self.root / 'sessions').exists())

    def test_unknown_account_fails_closed_without_falling_back_to_default(self):
        for argv in (['--account', 'missing', 'inbox'], ['--account', 'missing', '--check-binding']):
            message = self.refused(argv, 'E_BINDING_ACCOUNT')
            self.assertIn("'missing'", message)
            self.assertIn('no other account was used', message)

    def test_invalid_account_names_never_reach_the_filesystem(self):
        outside = self.root / 'config' / 'telegram-user' / 'binding.json'
        self.assertTrue(outside.exists())
        names = ['', '../binding', 'a/b', 'a.b', 'Work', 'work.json', '-work', 'work-', 'a b',
                 'work\n', 'wörk', '.', '..', 'a' * 33, '/abs', 'a\\b', 'DO_NOT_ECHO']
        for name in names:
            with self.subTest(name=name):
                for argv in (['--account', name, 'inbox'], ['--account=' + name, 'inbox'],
                             ['--add-account', name]):
                    message = self.refused(argv, 'E_BINDING_ACCOUNT')
                    self.assertNotIn('DO_NOT_ECHO', message)
        self.refused(['--account'], 'E_BINDING_ACCOUNT')
        self.refused(['--account', 'work'], 'E_USAGE')

    def test_account_with_environment_binding_is_refused(self):
        for value in (str(self.home / 'binding.json'), str(self.bindings / 'work.json'), ''):
            env = dict(self.environment, TELEGRAM_USER_BINDING=value)
            for argv in (['--account', 'work', 'inbox'], ['--account', 'work', '--check-binding']):
                self.refused(argv, 'E_BINDING_CONFLICT', environment=env)

    def test_misplaced_or_abbreviated_account_flag_never_runs_the_default_account(self):
        for argv in (['inbox', '--account', 'work'], ['inbox', '--account=work'],
                     ['--acc', 'work', 'inbox'], ['--json', '--account', 'work', 'inbox'],
                     ['--account', 'work', '--account', 'work', 'inbox'],
                     ['--account', 'work', '--list-accounts'],
                     ['--account', 'work', '--add-account', 'other'],
                     ['--list-accounts', 'inbox'], ['inbox', '--list-accounts']):
            self.refused(argv, 'E_USAGE')

    def test_named_account_still_rejects_selector_overrides(self):
        for argv in (['inbox', '--session', '/wrong.session'], ['--session=/wrong.session', 'inbox'],
                     ['inbox', '--env-file=/wrong.env'], ['--sess', '/wrong.session', 'inbox'],
                     ['inbox', '--lock', '/wrong.lock'], ['inbox', '--shared-lock=/extra.lock']):
            self.refused(['--account', 'work', *argv], 'E_BINDING_OVERRIDE')

    def test_invalid_named_binding_fails_like_the_default_one(self):
        (self.bindings / 'work.json').write_text(json.dumps(dict(self.work, api_hash='DO_NOT_ECHO')))
        self.assertNotIn('DO_NOT_ECHO', self.refused(['--account', 'work', 'inbox'], 'E_BINDING_CONFIG'))

    def test_list_reads_directory_names_only(self):
        (self.bindings / 'alpha-2.json').write_text('{not json, never opened')
        (self.bindings / 'Bad.json').write_text('{}')
        (self.bindings / 'notes.txt').write_text('ignored')
        (self.bindings / 'dotted.name.json').write_text('{}')
        before = self.snapshot()
        with patch.object(binding, 'load_binding', side_effect=AssertionError('binding opened')), \
                patch('builtins.open', side_effect=AssertionError('file opened')), \
                patch.object(Path, 'open', side_effect=AssertionError('file opened')):
            code, out, err, execute = self.run_main(['--list-accounts'])
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out), {
            'ok': True, 'directory': str(self.bindings),
            'accounts': [{'name': 'alpha-2', 'binding_path': str(self.bindings / 'alpha-2.json')},
                         {'name': 'work', 'binding_path': str(self.bindings / 'work.json')}]})
        execute.assert_not_called()
        self.assertEqual(self.snapshot(), before)
        # Works alongside the environment selector and with no bindings directory at all.
        empty = dict(self.environment, XDG_CONFIG_HOME=str(self.root / 'absent'),
                     TELEGRAM_USER_BINDING=str(self.home / 'binding.json'))
        code, out, _, _ = self.run_main(['--list-accounts'], environment=empty)
        self.assertEqual((code, json.loads(out)['accounts']), (0, []))
        self.assertEqual(self.snapshot(), before)

    def test_add_writes_one_binding_by_reference_and_nothing_else(self):
        Path(self.default['env_file']).write_text('TELEGRAM_API_HASH=DO_NOT_ECHO\n')
        before = self.snapshot()
        with patch.object(Path, 'read_text', side_effect=AssertionError('file content read')):
            code, out, err, execute = self.run_main(['--add-account', 'side-2'])
        self.assertEqual((code, err), (0, ''))
        execute.assert_not_called()
        result = json.loads(out)
        session = str(self.root / 'data' / 'telegram-user' / 'accounts' / 'side-2' / 'user.session')
        expected = dict(self.default, session=session)
        created = self.bindings / 'side-2.json'
        self.assertEqual(result['binding'], expected)
        self.assertEqual(result['binding_path'], str(created))
        self.assertEqual(result['per_session_lock'], session + '.lock')
        self.assertIs(result['logged_in'], False)
        self.assertIn('telegram-user-bound --account side-2 login --phone', result['next_step'])
        self.assertNotIn('env -u', result['next_step'])
        self.assertEqual(result['status_command'], 'telegram-user-bound --account side-2 status --json')
        self.assertIn('their own terminal', result['next_step'])
        self.assertNotIn('DO_NOT_ECHO', out)
        self.assertEqual(json.loads(created.read_text()), expected)
        self.assertEqual(created.stat().st_mode & 0o777, 0o600)
        after = self.snapshot()
        self.assertEqual(after.pop(str(created.relative_to(self.root))), created.read_bytes())
        self.assertEqual(after, before)  # no session, lock, data directory or other file appeared
        # The new binding is immediately selectable and lists; a second add is refused.
        _, _, _, execute = self.run_main(['--account', 'side-2', 'status', '--json'])
        self.assertEqual(self.selectors(execute)[0], expected)
        self.assertEqual([a['name'] for a in json.loads(self.run_main(['--list-accounts'])[1])['accounts']],
                         ['side-2', 'work'])
        self.refused(['--add-account', 'side-2'], 'E_BINDING_EXISTS')

    def test_add_accepts_an_explicit_new_session_path(self):
        session = str(self.root / 'elsewhere' / 'second.session')
        for argv in (['--add-account', 'one', '--session', session + '1.session'],
                     ['--add-account=two', '--session=' + session]):
            code, out, _, _ = self.run_main(argv)
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)['binding']['session'], argv[-1].split('=')[-1])
            # Every successful add is immediately loadable.
            name = argv[0].split('=')[-1] if '=' in argv[0] else argv[1]
            code, checked, err, _ = self.run_main(['--account', name, '--check-binding'])
            self.assertEqual((code, err), (0, ''))
            self.assertEqual(json.loads(checked)['binding'], json.loads(out)['binding'])
        self.assertFalse((self.root / 'elsewhere').exists())

    def test_add_refuses_other_spellings_of_a_session_file(self):
        existing = self.root / 'held' / 'user.session'
        existing.parent.mkdir()
        existing.write_bytes(b'FIXTURE SESSION BYTES')
        fresh = str(self.root / 'fresh' / 'user.session')
        for session in (fresh + '/', fresh + '/.', fresh + '//', str(existing) + '/', str(existing) + '/.',
                        str(self.root) + '/fresh/./user.session',
                        str(self.root) + '/x/../fresh/user.session',
                        str(Path(self.work['session']).parent) + '/../work/user.session',
                        str(self.root) + '//fresh/user.session'):
            with self.subTest(session=session):
                message = self.refused(['--add-account', 'side', '--session', session], 'E_BINDING_CONFIG')
                self.assertIn('normalized', message)
        self.assertEqual(existing.read_bytes(), b'FIXTURE SESSION BYTES')

    def test_add_takes_references_from_the_environment_selected_default(self):
        other = self.root / 'explicit.json'
        other.write_text(json.dumps(dict(self.binding('explicit'), shared_locks=[])))
        env = dict(self.environment, TELEGRAM_USER_BINDING=str(other))
        code, out, _, _ = self.run_main(['--add-account', 'side'], environment=env)
        self.assertEqual((code, json.loads(out)['binding']['shared_locks']), (0, []))
        # The printed follow-up must work from this same environment: --account still
        # refuses while the selector is set, so the commands drop it for one invocation.
        step = json.loads(out)['next_step']
        self.assertIn('env -u TELEGRAM_USER_BINDING telegram-user-bound --account side login --phone', step)
        self.assertIn('env -u TELEGRAM_USER_BINDING telegram-user-bound --account side status --json', step)
        self.assertEqual(json.loads(out)['status_command'],
                         'env -u TELEGRAM_USER_BINDING telegram-user-bound --account side status --json')
        self.assertTrue(json.loads(out)['login_command'].startswith(
            'env -u TELEGRAM_USER_BINDING telegram-user-bound --account side login --phone'))
        self.refused(['--account', 'side', 'status', '--json'], 'E_BINDING_CONFLICT', environment=env)
        shell_env = dict(env, PATH=os.environ.get('PATH', ''), PYTHONDONTWRITEBYTECODE='1',
                         PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'))
        result = subprocess.run(['env', '-u', 'TELEGRAM_USER_BINDING', sys.executable, '-m',
                                 'telegram_user_cli.binding', '--account', 'side', '--check-binding'],
                                env=shell_env, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['account'], 'side')
        self.refused(['--add-account', 'dup', '--session', self.binding('explicit')['session']],
                     'E_SESSION_IN_USE', environment=env)

    def test_add_refuses_existing_binding_without_overwriting(self):
        self.refused(['--add-account', 'work'], 'E_BINDING_EXISTS')
        self.refused(['--add-account', 'work', '--session', str(self.root / 'new.session')],
                     'E_BINDING_EXISTS')
        (self.bindings / 'link.json').symlink_to(self.root / 'dangling.json')
        self.refused(['--add-account', 'link'], 'E_BINDING_EXISTS')

    def test_add_refuses_sessions_that_exist_or_belong_to_another_binding(self):
        default, work = self.default['session'], self.work['session']
        for session in (default, work, work.upper().replace('.SESSION', '.session')):
            self.refused(['--add-account', 'side', '--session', session], 'E_SESSION_IN_USE')
        alias = self.root / 'alias'
        alias.symlink_to(Path(work).parent, target_is_directory=True)
        self.refused(['--add-account', 'side', '--session', str(alias / 'user.session')],
                     'E_SESSION_IN_USE')
        existing = self.root / 'data' / 'telegram-user' / 'accounts' / 'side' / 'user.session'
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b'FIXTURE SESSION BYTES')
        self.refused(['--add-account', 'side'], 'E_SESSION_EXISTS')
        self.refused(['--add-account', 'other', '--session', str(existing)], 'E_SESSION_EXISTS')
        dangling = self.root / 'dangling.session'
        dangling.symlink_to(self.root / 'nowhere.session')
        self.refused(['--add-account', 'other', '--session', str(dangling)], 'E_SESSION_EXISTS')

    def test_add_refuses_invalid_session_usage_and_unprovable_uniqueness(self):
        for session in ('relative.session', str(self.root / 'no-suffix'), str(self.root / 'a\nb.session'), ''):
            self.refused(['--add-account', 'side', '--session', session], 'E_BINDING_CONFIG')
        for argv in (['--add-account'], ['--add-account', 'side', '--session'],
                     ['--add-account', 'side', 'inbox'], ['--add-account', 'side', '--env-file', '/x.env'],
                     ['--add-account', 'side', '--add-account', 'side'],
                     ['--add-account', 'side', '--session', '/a.session', '--session', '/b.session']):
            self.refused(argv, 'E_USAGE')
        (self.bindings / 'broken.json').write_text('{DO_NOT_ECHO')
        self.assertNotIn('DO_NOT_ECHO', self.refused(['--add-account', 'side'], 'E_BINDING_CONFIG'))
        (self.bindings / 'broken.json').unlink()
        (self.home / 'binding.json').unlink()
        self.assertIn('Default binding', self.refused(['--add-account', 'side'], 'E_BINDING_CONFIG'))

    def test_first_add_refusals_do_not_create_the_bindings_directory(self):
        (self.bindings / 'work.json').unlink()
        self.bindings.rmdir()
        existing = self.root / 'held' / 'user.session'
        existing.parent.mkdir()
        existing.write_bytes(b'FIXTURE SESSION BYTES')
        self.refused(['--add-account', 'side', '--session', self.default['session']], 'E_SESSION_IN_USE')
        self.refused(['--add-account', 'side', '--session', str(existing)], 'E_SESSION_EXISTS')
        self.refused(['--add-account', 'side', '--session', 'relative.session'], 'E_BINDING_CONFIG')
        self.assertFalse(self.bindings.exists())
        code, out, _, _ = self.run_main(['--add-account', 'side'])  # a valid first add creates it
        self.assertEqual(code, 0)
        self.assertEqual(self.bindings.stat().st_mode & 0o777, 0o700)

    def test_add_checks_the_session_path_the_transport_would_really_use(self):
        # The transport appends .session unless the final suffix is already .session.
        hidden = self.root / 'odd' / '.session'
        self.assertEqual(backend.resolve_session_path(str(hidden)).name, '.session.session')
        self.refused(['--add-account', 'side', '--session', str(hidden)], 'E_BINDING_CONFIG')
        # An existing binding written that way owns the rewritten path.
        (self.bindings / 'odd.json').write_text(json.dumps(dict(self.work, session=str(hidden))))
        self.refused(['--add-account', 'side', '--session', str(hidden) + '.session'],
                     'E_SESSION_IN_USE')

    def test_add_refuses_a_binding_that_would_exceed_the_size_limit(self):
        default = dict(self.default, shared_locks=[])
        while len(json.dumps(default)) < 16_100:  # compact form stays under the limit
            default['shared_locks'].append(str(self.root / f'lock-{len(default["shared_locks"]):04}'))
        raw = json.dumps(default)
        self.assertLessEqual(len(raw), 16_384)  # the default itself is still loadable
        (self.home / 'binding.json').write_text(raw)
        self.assertEqual(self.run_main(['--check-binding'])[0], 0)
        message = self.refused(['--add-account', 'side'], 'E_BINDING_CONFIG')
        self.assertIn('16 KiB', message)
        self.assertFalse((self.bindings / 'side.json').exists())

    def test_concurrent_adds_cannot_both_claim_one_session(self):
        import fcntl
        session = str(self.root / 'contested' / 'user.session')
        env = dict(self.environment, PATH=os.environ.get('PATH', ''), PYTHONDONTWRITEBYTECODE='1',
                   PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'))
        command = [sys.executable, '-m', 'telegram_user_cli.binding', '--add-account']
        # Deterministic interleaving: while another add holds the directory, this one
        # must wait, and must see what that add published before deciding.
        holder = os.open(self.bindings, os.O_RDONLY)
        try:
            fcntl.flock(holder, fcntl.LOCK_EX)
            waiting = subprocess.Popen([*command, 'one', '--session', session], env=env, text=True,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            with self.assertRaises(subprocess.TimeoutExpired):
                waiting.wait(timeout=1)
            self.assertFalse((self.bindings / 'one.json').exists())
            (self.bindings / 'two.json').write_text(json.dumps(dict(self.work, session=session)))
        finally:
            os.close(holder)
        out, err = waiting.communicate(timeout=10)
        self.assertEqual((waiting.returncode, out), (2, ''))
        self.assertEqual(json.loads(err)['error']['code'], 'E_SESSION_IN_USE')
        self.assertFalse((self.bindings / 'one.json').exists())
        # Unsynchronized race: many simultaneous adds for one session, exactly one winner.
        raced = str(self.root / 'raced' / 'user.session')
        racers = [subprocess.Popen([*command, f'racer-{i}', '--session', raced], env=env, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE) for i in range(8)]
        results = [(process.communicate(timeout=20), process.returncode) for process in racers]
        self.assertEqual(sorted(code for _, code in results), [0] + [2] * 7)
        for (_, err), code in results:
            if code:
                self.assertEqual(json.loads(err)['error']['code'], 'E_SESSION_IN_USE')
        owners = [path for path in self.bindings.glob('racer-*.json')
                  if json.loads(path.read_text())['session'] == raced]
        self.assertEqual(len(owners), 1)
        self.assertFalse((self.root / 'raced').exists())

    def test_overlapping_adds_never_see_a_partial_binding(self):
        env = dict(self.environment, PATH=os.environ.get('PATH', ''), PYTHONDONTWRITEBYTECODE='1',
                   PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'))
        command = [sys.executable, '-m', 'telegram_user_cli.binding', '--add-account']
        publish, seen = binding.os.link, {}

        def paused_publish(staged, target):
            # The first add has written its file but not published it. A second add for a
            # different session starts now: it must wait, and must not misread anything.
            seen['visible'] = sorted(path.name for path in self.bindings.glob('*.json'))
            seen['listed'] = [name for name, _ in binding.configured_accounts()]
            seen['other'] = subprocess.Popen([*command, 'second'], env=env, text=True,
                                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            with self.assertRaises(subprocess.TimeoutExpired):
                seen['other'].wait(timeout=1)
            return publish(staged, target)

        with patch.object(binding.os, 'link', side_effect=paused_publish):
            code, out, err, _ = self.run_main(['--add-account', 'first'])
        self.assertEqual((code, err), (0, ''))
        self.assertEqual((seen['visible'], seen['listed']), (['work.json'], ['work']))
        other_out, other_err = seen['other'].communicate(timeout=10)
        self.assertEqual((seen['other'].returncode, other_err), (0, ''))
        self.assertEqual(sorted(path.name for path in self.bindings.iterdir()),
                         ['first.json', 'second.json', 'work.json'])  # no staging file left
        # Unsynchronized: simultaneous adds with different sessions all succeed.
        racers = [subprocess.Popen([*command, f'free-{i}'], env=env, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE) for i in range(8)]
        for process in racers:
            _, racer_err = process.communicate(timeout=20)
            self.assertEqual((process.returncode, racer_err), (0, ''))
        for path in self.bindings.glob('*.json'):
            json.loads(path.read_text())

    def test_hand_placed_binding_adopts_an_existing_session_without_add(self):
        # Adoption path: an already logged-in session is selected by placing its binding file.
        session = Path(self.work['session'])
        session.parent.mkdir(parents=True)
        session.write_bytes(b'FIXTURE SESSION BYTES')
        code, _, err, execute = self.run_main(['--account', 'work', 'status', '--json'])
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(self.selectors(execute)[0], self.work)
        self.assertEqual(session.read_bytes(), b'FIXTURE SESSION BYTES')

    def test_real_child_for_named_account_uses_only_its_binding(self):
        Path(self.work['env_file']).write_text('TELEGRAM_API_ID=123\n')  # hash deliberately absent
        env = dict(self.environment, PATH=os.environ.get('PATH', ''), PYTHONDONTWRITEBYTECODE='1',
                   PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'))
        result = subprocess.run([sys.executable, '-m', 'telegram_user_cli.binding', '--account', 'work',
                                 'doctor', '--json'], env=env, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['state'], 'missing_credentials')
        self.assertFalse((self.root / 'sessions').exists())

    def test_bundled_skill_states_the_account_rules(self):
        text = (Path(binding.__file__).parent / 'SKILL.md').read_text(encoding='utf-8')
        for phrase in ('## Choosing the account', '--account', '--list-accounts', '--add-account',
                       'status --json', 'ask', '2FA'):
            self.assertIn(phrase, text)


if __name__ == '__main__':
    unittest.main()
