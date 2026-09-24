"""Shared utility functions for k0s state modules."""

import os
import shlex
import shutil


def normalize_extra_args(extra_args):
    """Normalize extra arguments to a list of strings."""
    if extra_args is None or extra_args == '':
        return {'result': True, 'args': []}

    if isinstance(extra_args, list):
        return {'result': True, 'args': [str(arg) for arg in extra_args]}

    if not isinstance(extra_args, str):
        return {
            'result': False,
            'comment': 'extra_args must be a string or a list.',
        }

    try:
        return {'result': True, 'args': shlex.split(extra_args)}
    except ValueError as exc:
        return {
            'result': False,
            'comment': 'Unable to parse extra_args: {0}.'.format(exc),
        }


def missing_prerequisites(*paths):
    """Return required paths that are missing or not executable."""
    missing = []

    for index, path in enumerate(paths):
        if not os.path.isfile(path):
            missing.append(path)
        elif index == 0 and not os.access(path, os.X_OK):
            missing.append(path)

    return missing


def systemd_available():
    """Return whether systemd and systemctl are available."""
    return os.path.isdir('/run/systemd/system') and shutil.which('systemctl') is not None


def exec_start_args(unit_content):
    """Extract the ExecStart arguments from systemd unit content."""
    for line in unit_content.splitlines():
        line = line.strip()
        if not line.startswith('ExecStart='):
            continue

        command = line.split('=', 1)[1]
        try:
            return shlex.split(command)
        except ValueError:
            return command.split()

    return []


def has_option(args, option, value):
    """Return whether arguments contain an option with the requested value."""
    if '{0}={1}'.format(option, value) in args:
        return True

    for index, arg in enumerate(args):
        if arg == option and index + 1 < len(args) and args[index + 1] == value:
            return True

    return False


def has_flag(args, option):
    """Return whether arguments contain a flag in either supported form."""
    return option in args or '{0}=true'.format(option) in args


def unit_status(unit_path, desired_args):
    """Return whether a systemd unit contains all desired arguments."""
    if not os.path.isfile(unit_path):
        return {
            'result': False,
            'comment': '{0} is missing'.format(unit_path),
            'previous': 'missing',
        }

    with open(unit_path) as unit_file:
        unit_content = unit_file.read()

    exec_args = exec_start_args(unit_content)
    if not exec_args:
        return {
            'result': False,
            'comment': 'ExecStart is missing',
            'previous': unit_path,
        }

    missing_args = missing_unit_args(exec_args, desired_args)
    if missing_args:
        return {
            'result': False,
            'comment': 'missing argument(s): {0}'.format(', '.join(missing_args)),
            'previous': unit_path,
        }

    return {
        'result': True,
        'comment': 'unit matches requested arguments',
        'previous': unit_path,
    }


def missing_unit_args(exec_args, desired_args):
    """Return desired arguments that are absent from ExecStart arguments."""
    missing = []

    for kind, option, value in desired_args:
        if kind == 'option' and not has_option(exec_args, option, value):
            missing.append('{0} {1}'.format(option, value))
        elif kind == 'flag' and not has_flag(exec_args, option):
            missing.append(option)
        elif kind == 'token' and option not in exec_args:
            missing.append(option)

    return missing


def command_failure_comment(command_name, result):
    """Return a concise error message for a failed command result."""
    output = result.get('stderr') or result.get('stdout') or 'no output'
    return '{0} failed with exit code {1}: {2}'.format(
        command_name,
        result.get('retcode'),
        output.strip(),
    )
