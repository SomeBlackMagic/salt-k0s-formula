import importlib.util


MODULE_PATH = '_utils/k0s.py'


def _load_utils_module():
    spec = importlib.util.spec_from_file_location('k0s_utils', MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_normalize_extra_args_parses_shell_string():
    utils = _load_utils_module()

    result = utils.normalize_extra_args('--debug --labels "environment=production"')

    assert result == {
        'result': True,
        'args': ['--debug', '--labels', 'environment=production'],
    }


def test_normalize_extra_args_handles_lists_and_invalid_values():
    utils = _load_utils_module()

    assert utils.normalize_extra_args(['--debug', 1]) == {
        'result': True,
        'args': ['--debug', '1'],
    }
    assert utils.normalize_extra_args({'debug': True}) == {
        'result': False,
        'comment': 'extra_args must be a string or a list.',
    }


def test_missing_prerequisites_requires_executable_binary(tmp_path):
    utils = _load_utils_module()
    binary = tmp_path / 'k0s'
    config = tmp_path / 'k0s.yaml'
    binary.write_text('#!/bin/sh\n')
    config.write_text('apiVersion: k0s.k0sproject.io/v1beta1\n')

    assert utils.missing_prerequisites(str(binary), str(config)) == [str(binary)]

    binary.chmod(0o755)
    assert utils.missing_prerequisites(str(binary), str(config)) == []


def test_unit_status_accepts_options_flags_and_tokens(tmp_path):
    utils = _load_utils_module()
    unit_path = tmp_path / 'k0s.service'
    unit_path.write_text(
        '[Service]\n'
        'ExecStart=/usr/local/bin/k0s controller --config=/etc/k0s/k0s.yaml '
        '--single=true --debug\n'
    )

    desired_args = [
        ('option', '--config', '/etc/k0s/k0s.yaml'),
        ('flag', '--single', None),
        ('token', '--debug', None),
    ]

    assert utils.unit_status(str(unit_path), desired_args) == {
        'result': True,
        'comment': 'unit matches requested arguments',
        'previous': str(unit_path),
    }


def test_unit_status_reports_missing_arguments_and_command_failure(tmp_path):
    utils = _load_utils_module()
    unit_path = tmp_path / 'k0s.service'
    unit_path.write_text('[Service]\nExecStart=/usr/local/bin/k0s worker\n')

    result = utils.unit_status(
        str(unit_path), [('option', '--api-server', 'https://10.0.0.10:6443')]
    )

    assert result['result'] is False
    assert result['comment'] == 'missing argument(s): --api-server https://10.0.0.10:6443'
    assert utils.command_failure_comment(
        'k0s install worker', {'retcode': 1, 'stderr': 'installation failed\n'}
    ) == 'k0s install worker failed with exit code 1: installation failed'
