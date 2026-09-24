import os
import shlex


__virtualname__ = 'k0s_worker'

DEFAULT_BINARY = '/usr/local/bin/k0s'
DEFAULT_UNIT_PATH = '/etc/systemd/system/k0sworker.service'


def __virtual__():
    return __virtualname__


def installed(
    name,
    token_file,
    api_server,
    profile,
    data_dir,
    binary=DEFAULT_BINARY,
    unit_path=DEFAULT_UNIT_PATH,
    extra_args=None,
):
    '''
    Install the k0s worker systemd unit with k0s install worker.
    '''
    ret = {
        'name': name,
        'changes': {},
        'result': True,
        'comment': '',
    }

    extra_args_result = __utils__['k0s.normalize_extra_args'](extra_args)
    if not extra_args_result['result']:
        ret['result'] = False
        ret['comment'] = extra_args_result['comment']
        return ret

    extra_argv = extra_args_result['args']
    desired_args = _desired_unit_args(
        token_file=token_file,
        api_server=api_server,
        profile=profile,
        data_dir=data_dir,
        extra_args=extra_argv,
    )

    missing = __utils__['k0s.missing_prerequisites'](binary, token_file)
    if missing:
        ret['result'] = False
        ret['comment'] = 'Missing required file(s): {0}.'.format(', '.join(missing))
        return ret

    if not __utils__['k0s.systemd_available']():
        ret['result'] = False
        ret['comment'] = 'systemd is required to install {0}.'.format(unit_path)
        return ret

    initial_unit_status = __utils__['k0s.unit_status'](unit_path, desired_args)
    if initial_unit_status['result']:
        ret['comment'] = 'k0s worker unit is already installed with the requested arguments.'
        return ret

    force = initial_unit_status['previous'] != 'missing'
    install_command = _install_command(
        binary=binary,
        token_file=token_file,
        profile=profile,
        data_dir=data_dir,
        extra_args=extra_argv,
        force=force,
    )

    if __opts__.get('test'):
        ret['result'] = None
        ret['changes'] = {'unit': {'old': initial_unit_status['previous'], 'new': 'installed'}}
        ret['comment'] = 'k0s worker unit would be installed with: {0}'.format(
            ' '.join(shlex.quote(part) for part in install_command)
        )
        return ret

    result = __salt__['cmd.run_all'](install_command, python_shell=False)
    if result.get('retcode') != 0:
        ret['result'] = False
        ret['comment'] = __utils__['k0s.command_failure_comment'](
            'k0s install worker', result
        )
        return ret

    unit_update_result = _ensure_unit_option(unit_path, '--api-server', api_server)
    if not unit_update_result['result']:
        ret['result'] = False
        ret['comment'] = unit_update_result['comment']
        return ret

    unit_status = __utils__['k0s.unit_status'](unit_path, desired_args)
    if not unit_status['result']:
        ret['result'] = False
        ret['comment'] = (
            'k0s install worker completed, but the unit does not match the '
            'requested arguments: {0}.'.format(unit_status['comment'])
        )
        return ret

    ret['changes'] = {'unit': {'old': initial_unit_status['previous'], 'new': unit_path}}
    ret['comment'] = 'k0s worker unit was installed.'
    return ret


def _install_command(binary, token_file, profile, data_dir, extra_args, force):
    command = [binary, 'install', 'worker']

    if force:
        command.append('--force')

    command.extend([
        '--token-file', token_file,
        '--profile', profile,
        '--data-dir', data_dir,
    ])

    command.extend(extra_args)
    return command


def _desired_unit_args(token_file, api_server, profile, data_dir, extra_args):
    args = [
        ('option', '--token-file', token_file),
        ('option', '--api-server', api_server),
        ('option', '--profile', profile),
        ('option', '--data-dir', data_dir),
    ]

    for arg in extra_args:
        args.append(('token', arg, None))

    return args



def _ensure_unit_option(unit_path, option, value):
    if not os.path.isfile(unit_path):
        return {
            'result': False,
            'comment': '{0} is missing'.format(unit_path),
        }

    with open(unit_path) as unit_file:
        unit_content = unit_file.read()

    lines = unit_content.splitlines()
    changed = False
    updated_lines = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith('ExecStart='):
            exec_args = __utils__['k0s.exec_start_args'](line)
            if not __utils__['k0s.has_option'](exec_args, option, value):
                line = '{0} {1} {2}'.format(line, option, shlex.quote(value))
                changed = True
        updated_lines.append(line)

    if changed:
        with open(unit_path, 'w') as unit_file:
            unit_file.write('\n'.join(updated_lines) + '\n')

    return {'result': True, 'comment': 'unit option is present'}
