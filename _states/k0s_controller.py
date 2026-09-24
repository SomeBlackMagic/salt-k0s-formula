import shlex


__virtualname__ = 'k0s_controller'

DEFAULT_BINARY = '/usr/local/bin/k0s'
DEFAULT_UNIT_PATH = '/etc/systemd/system/k0scontroller.service'


def __virtual__():
    return __virtualname__


def installed(
    name,
    config,
    data_dir,
    binary=DEFAULT_BINARY,
    unit_path=DEFAULT_UNIT_PATH,
    single=False,
    enable_worker=False,
    no_taints=False,
    extra_args=None,
):
    '''
    Install the k0s controller systemd unit with k0s install controller.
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
    install_command = _install_command(
        binary=binary,
        config=config,
        data_dir=data_dir,
        single=single,
        enable_worker=enable_worker,
        no_taints=no_taints,
        extra_args=extra_argv,
        force=False,
    )
    desired_args = _desired_unit_args(
        config=config,
        data_dir=data_dir,
        single=single,
        enable_worker=enable_worker,
        no_taints=no_taints,
        extra_args=extra_argv,
    )

    missing = __utils__['k0s.missing_prerequisites'](binary, config)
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
        ret['comment'] = 'k0s controller unit is already installed with the requested arguments.'
        return ret

    if initial_unit_status['previous'] != 'missing':
        install_command = _install_command(
            binary=binary,
            config=config,
            data_dir=data_dir,
            single=single,
            enable_worker=enable_worker,
            no_taints=no_taints,
            extra_args=extra_argv,
            force=True,
        )

    if __opts__.get('test'):
        ret['result'] = None
        ret['changes'] = {'unit': {'old': initial_unit_status['previous'], 'new': 'installed'}}
        ret['comment'] = 'k0s controller unit would be installed with: {0}'.format(
            ' '.join(shlex.quote(part) for part in install_command)
        )
        return ret

    result = __salt__['cmd.run_all'](install_command, python_shell=False)
    if result.get('retcode') != 0:
        ret['result'] = False
        ret['comment'] = __utils__['k0s.command_failure_comment'](
            'k0s install controller', result
        )
        return ret

    unit_status = __utils__['k0s.unit_status'](unit_path, desired_args)
    if not unit_status['result']:
        ret['result'] = False
        ret['comment'] = (
            'k0s install controller completed, but the unit does not match the '
            'requested arguments: {0}.'.format(unit_status['comment'])
        )
        return ret

    ret['changes'] = {'unit': {'old': initial_unit_status['previous'], 'new': unit_path}}
    ret['comment'] = 'k0s controller unit was installed.'
    return ret


def _install_command(binary, config, data_dir, single, enable_worker, no_taints, extra_args, force):
    command = [binary, 'install', 'controller']

    if force:
        command.append('--force')

    command.extend([
        '--config',
        config,
        '--data-dir',
        data_dir,
    ])

    if single:
        command.append('--single')

    if enable_worker:
        command.append('--enable-worker')

    if no_taints:
        command.append('--no-taints')

    command.extend(extra_args)
    return command


def _desired_unit_args(config, data_dir, single, enable_worker, no_taints, extra_args):
    args = [
        ('option', '--config', config),
        ('option', '--data-dir', data_dir),
    ]

    if single:
        args.append(('flag', '--single', None))

    if enable_worker:
        args.append(('flag', '--enable-worker', None))

    if no_taints:
        args.append(('flag', '--no-taints', None))

    for arg in extra_args:
        args.append(('token', arg, None))

    return args
