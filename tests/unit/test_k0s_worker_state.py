import importlib.util


MODULE_PATH = '_states/k0s_worker.py'
UTILS_MODULE_PATH = '_utils/k0s.py'


def _load_utils_module():
    spec = importlib.util.spec_from_file_location('k0s_utils', UTILS_MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_state_module():
    spec = importlib.util.spec_from_file_location('k0s_worker', MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.__opts__ = {'test': False}
    module.__salt__ = {}
    utils = _load_utils_module()
    module.__utils__ = {
        'k0s.normalize_extra_args': utils.normalize_extra_args,
        'k0s.missing_prerequisites': utils.missing_prerequisites,
        'k0s.systemd_available': lambda: True,
        'k0s.unit_status': utils.unit_status,
        'k0s.exec_start_args': utils.exec_start_args,
        'k0s.has_option': utils.has_option,
        'k0s.command_failure_comment': utils.command_failure_comment,
    }
    return module


def _create_prerequisites(tmp_path):
    binary = tmp_path / 'k0s'
    token_file = tmp_path / 'join-token'

    binary.write_text('#!/bin/sh\n')
    binary.chmod(0o755)
    token_file.write_text('join-token\n')
    token_file.chmod(0o600)
    return binary, token_file


def _write_unit(unit_path, binary, token_file, api_server, profile, data_dir, extra_args=''):
    unit_path.write_text(
        '[Service]\n'
        'ExecStart={0} worker --token-file={1} --api-server={2} '
        '--profile={3} --data-dir={4}{5}\n'.format(
            binary,
            token_file,
            api_server,
            profile,
            data_dir,
            extra_args,
        )
    )


def test_installed_reports_pending_change_in_test_mode(tmp_path):
    state = _load_state_module()
    binary, token_file = _create_prerequisites(tmp_path)
    unit_path = tmp_path / 'k0sworker.service'
    state.__opts__ = {'test': True}
    calls = []
    state.__salt__ = {'cmd.run_all': calls.append}

    result = state.installed(
        'k0sworker',
        token_file=str(token_file),
        api_server='https://10.0.0.10:6443',
        profile='default',
        data_dir='/var/lib/k0s',
        binary=str(binary),
        unit_path=str(unit_path),
    )

    assert result['result'] is None
    assert result['changes']['unit']['old'] == 'missing'
    assert result['changes']['unit']['new'] == 'installed'
    assert calls == []


def test_installed_fails_clearly_when_token_file_is_missing(tmp_path):
    state = _load_state_module()
    binary = tmp_path / 'k0s'
    binary.write_text('#!/bin/sh\n')
    binary.chmod(0o755)

    result = state.installed(
        'k0sworker',
        token_file=str(tmp_path / 'missing-token'),
        api_server='https://10.0.0.10:6443',
        profile='default',
        data_dir='/var/lib/k0s',
        binary=str(binary),
        unit_path=str(tmp_path / 'k0sworker.service'),
    )

    assert result['result'] is False
    assert 'Missing required file(s)' in result['comment']
    assert 'missing-token' in result['comment']


def test_installed_creates_unit_with_requested_arguments(tmp_path):
    """Install command must NOT pass --api-server (k0s does not support it).
    The flag is added to the unit file after install via _ensure_unit_option.
    """
    state = _load_state_module()
    binary, token_file = _create_prerequisites(tmp_path)
    unit_path = tmp_path / 'k0sworker.service'
    calls = []

    def run_all(command, python_shell):
        calls.append((command, python_shell))
        # Simulate k0s install worker: create unit WITHOUT --api-server
        unit_path.write_text(
            '[Service]\n'
            'ExecStart={0} worker --token-file={1} '
            '--profile={2} --data-dir={3} --debug\n'.format(
                binary, token_file, 'default', '/var/lib/k0s',
            )
        )
        return {'retcode': 0, 'stdout': '', 'stderr': ''}

    state.__salt__ = {'cmd.run_all': run_all}

    result = state.installed(
        'k0sworker',
        token_file=str(token_file),
        api_server='https://10.0.0.10:6443',
        profile='default',
        data_dir='/var/lib/k0s',
        binary=str(binary),
        unit_path=str(unit_path),
        extra_args='--debug',
    )

    assert result['result'] is True
    assert result['changes']['unit']['old'] == 'missing'
    # Install command must NOT contain --api-server
    assert calls == [
        (
            [
                str(binary),
                'install',
                'worker',
                '--token-file',
                str(token_file),
                '--profile',
                'default',
                '--data-dir',
                '/var/lib/k0s',
                '--debug',
            ],
            False,
        )
    ]
    # --api-server must be added to unit file by _ensure_unit_option
    assert '--api-server' in unit_path.read_text()
    assert 'https://10.0.0.10:6443' in unit_path.read_text()


def test_installed_is_idempotent_when_unit_matches(tmp_path):
    state = _load_state_module()
    binary, token_file = _create_prerequisites(tmp_path)
    unit_path = tmp_path / 'k0sworker.service'
    _write_unit(
        unit_path,
        binary,
        token_file,
        'https://10.0.0.10:6443',
        'default',
        '/var/lib/k0s',
    )
    calls = []
    state.__salt__ = {'cmd.run_all': calls.append}

    result = state.installed(
        'k0sworker',
        token_file=str(token_file),
        api_server='https://10.0.0.10:6443',
        profile='default',
        data_dir='/var/lib/k0s',
        binary=str(binary),
        unit_path=str(unit_path),
    )

    assert result['result'] is True
    assert result['changes'] == {}
    assert calls == []


def test_installed_uses_force_when_existing_unit_arguments_change(tmp_path):
    state = _load_state_module()
    binary, token_file = _create_prerequisites(tmp_path)
    unit_path = tmp_path / 'k0sworker.service'
    _write_unit(
        unit_path,
        binary,
        token_file,
        'https://10.0.0.10:6443',
        'default',
        '/var/lib/k0s',
    )
    calls = []

    def run_all(command, python_shell):
        calls.append((command, python_shell))
        # Simulate k0s install worker --force: create unit WITHOUT --api-server
        unit_path.write_text(
            '[Service]\n'
            'ExecStart={0} worker --token-file={1} '
            '--profile={2} --data-dir={3}\n'.format(
                binary, token_file, 'default', '/var/lib/k0s',
            )
        )
        return {'retcode': 0, 'stdout': '', 'stderr': ''}

    state.__salt__ = {'cmd.run_all': run_all}

    result = state.installed(
        'k0sworker',
        token_file=str(token_file),
        api_server='https://10.0.0.11:6443',
        profile='default',
        data_dir='/var/lib/k0s',
        binary=str(binary),
        unit_path=str(unit_path),
    )

    assert result['result'] is True
    assert calls[0] == (
        [
            str(binary),
            'install',
            'worker',
            '--force',
            '--token-file',
            str(token_file),
            '--profile',
            'default',
            '--data-dir',
            '/var/lib/k0s',
        ],
        False,
    )
    # --api-server must be patched into unit after install
    assert '--api-server' in unit_path.read_text()
    assert 'https://10.0.0.11:6443' in unit_path.read_text()


def test_installed_adds_api_server_to_unit_after_install(tmp_path):
    """--api-server is always added to the unit file after install."""
    state = _load_state_module()
    binary, token_file = _create_prerequisites(tmp_path)
    unit_path = tmp_path / 'k0sworker.service'
    calls = []

    def run_all(command, python_shell):
        calls.append((command, python_shell))
        # Simulate k0s install worker output (no --api-server in ExecStart)
        unit_path.write_text(
            '[Service]\n'
            'ExecStart={0} worker --token-file={1} '
            '--profile={2} --data-dir={3}\n'.format(
                binary, token_file, 'default', '/var/lib/k0s',
            )
        )
        return {'retcode': 0, 'stdout': '', 'stderr': ''}

    state.__salt__ = {'cmd.run_all': run_all}

    result = state.installed(
        'k0sworker',
        token_file=str(token_file),
        api_server='https://10.0.0.10:6443',
        profile='default',
        data_dir='/var/lib/k0s',
        binary=str(binary),
        unit_path=str(unit_path),
    )

    assert result['result'] is True
    # Install command must not contain --api-server
    install_cmd = calls[0][0]
    assert '--api-server' not in install_cmd
    # But the unit file must have it after _ensure_unit_option
    assert '--api-server https://10.0.0.10:6443' in unit_path.read_text()
