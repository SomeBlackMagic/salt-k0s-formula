import os
import re
import time

import jinja2


__virtualname__ = 'k0s_manifest'

DEFAULT_BINARY = '/usr/local/bin/k0s'


def __virtual__():
    return __virtualname__


def applied(name, binary=DEFAULT_BINARY, source=None, content=None, wait=None,
            template=False, template_vars=None, server_side=False):
    '''
    Apply Kubernetes manifests via k0s kubectl apply.

    At least one of source or content must be provided. Both may be given
    simultaneously — their YAML documents are concatenated before applying.

    name
        Arbitrary identifier used as the state name.

    binary
        Path to the k0s binary. Defaults to /usr/local/bin/k0s.

    source
        Path to a manifest file on the local filesystem.

    content
        Inline YAML manifest string.

    wait
        Optional list of pre-conditions that must be satisfied before any
        manifest is applied. All conditions are checked in order before
        kubectl apply runs. Each item is a dict with the following keys:

        for (required)
            The condition expression passed to --for, e.g.
            ``condition=Established`` or ``condition=Ready``.

        resource (required)
            The resource reference, e.g. ``crd/myresources.example.com`` or
            ``deployment/my-app``.

        timeout (optional)
            Timeout duration string passed to --timeout, e.g. ``60s``,
            ``2m``, or ``1m30s``. If omitted, kubectl uses its own
            default (30s).

        namespace (optional)
            Namespace passed to -n. Required for namespace-scoped resources.

    template
        When ``True``, render ``content`` and ``source`` file contents as
        Jinja2 templates before applying. The following variables are
        available inside the template:

        - ``pillar`` — the Salt pillar data (``__pillar__``);
        - ``grains`` — the Salt grains (``__grains__``);
        - ``opts`` — the Salt opts (``__opts__``);
        - ``salt`` — the Salt execution module dunder (``__salt__``).

        Any keys provided via ``template_vars`` are also available as
        top-level variables. Defaults to ``False``.

    template_vars
        Optional dict of additional variables made available inside the
        Jinja2 template when ``template=True``.

    server_side
        When ``True``, pass ``--server-side`` to ``kubectl apply``.
        Server-side apply is recommended for large CRDs (e.g. Istio) and
        avoids client-side ``last-applied-configuration`` annotation
        limits. Defaults to ``False``.

    Example pillar::

        k0s:
          manifests:
            - name: my-crds
              source: /srv/salt/files/crds.yaml
              server_side: true
              wait:
                - for: condition=Established
                  resource: crd/myresources.example.com
                  timeout: 60s
    '''
    if wait is not None:
        wait_error = _validate_wait(wait)
        if wait_error:
            return {
                'name': name,
                'changes': {},
                'result': False,
                'comment': wait_error,
            }

    manifest, ret = _prepare_manifest(
        name, binary, source, content, template, template_vars,
    )
    if manifest is None:
        return ret

    command = [binary, 'kubectl', 'apply', '-f', '-']
    if server_side:
        command.append('--server-side')

    # Run wait conditions before diffing as well as before applying: a diff
    # against a resource provided by a not-yet-established CRD can otherwise
    # fail before the pre-condition gets a chance to succeed.
    if wait and not __opts__.get('test'):
        for condition in wait:
            wait_result = _run_wait(binary, condition)
            if wait_result.get('retcode') != 0:
                ret['result'] = False
                ret['comment'] = _wait_failure_comment(wait_result, condition)
                return ret

    # Server-side apply reports "serverside-applied" even if the resulting
    # object is identical.  Unlike client-side apply, that output therefore
    # cannot be used to determine Salt's ``changes`` reliably.  ``kubectl
    # diff`` has an explicit exit-code contract: 0 means no difference and 1
    # means the object would change.
    if server_side:
        diff_command = [binary, 'kubectl', 'diff', '-f', '-', '--server-side']
        diff_result = __salt__['cmd.run_all'](
            diff_command,
            python_shell=False,
            stdin=manifest,
        )
        diff_retcode = diff_result.get('retcode')
        if diff_retcode == 0:
            if __opts__.get('test'):
                ret['comment'] = (
                    'Dry-run validation passed. Manifests are already up to date.'
                )
            else:
                ret['comment'] = 'Manifests are already up to date.'
            return ret
        if diff_retcode != 1:
            ret['result'] = False
            ret['comment'] = _diff_failure_comment(diff_result)
            return ret
        if __opts__.get('test'):
            ret['result'] = None
            ret['changes'] = {'manifests': {'server-side': 'would be changed'}}
            ret['comment'] = 'Dry-run validation passed. Manifests would be changed.'
            if wait:
                wait_commands = [' '.join(_build_wait_command(binary, c)) for c in wait]
                ret['comment'] += '\nWould wait first: {0}'.format('; '.join(wait_commands))
            return ret

    if __opts__.get('test'):
        # ``apply --dry-run=server`` can print "configured" even when its
        # effective object is identical to the live one.  Use diff's explicit
        # exit status to avoid reporting a false pending change in Salt's
        # test mode.
        diff_command = [binary, 'kubectl', 'diff', '-f', '-']
        diff_result = __salt__['cmd.run_all'](
            diff_command,
            python_shell=False,
            stdin=manifest,
        )
        diff_retcode = diff_result.get('retcode')
        if diff_retcode == 0:
            ret['comment'] = 'Dry-run validation passed. Manifests are already up to date.'
            if wait:
                wait_commands = [' '.join(_build_wait_command(binary, c)) for c in wait]
                ret['comment'] += '\nWould wait first: {0}'.format('; '.join(wait_commands))
            return ret
        if diff_retcode != 1:
            ret['result'] = False
            ret['comment'] = _diff_failure_comment(diff_result)
            return ret

        dry_run_command = command + ['--dry-run=server']
        result = __salt__['cmd.run_all'](
            dry_run_command,
            python_shell=False,
            stdin=manifest,
        )
        if result.get('retcode') != 0:
            ret['result'] = False
            ret['comment'] = 'Dry-run validation failed: {0}'.format(
                (result.get('stderr') or result.get('stdout') or 'no output').strip()
            )
            return ret
        stdout = result.get('stdout') or ''
        changes = _parse_changes(stdout)
        if changes:
            ret['result'] = None
            ret['changes'] = {'manifests': changes}
            ret['comment'] = 'Dry-run validation passed. Manifests would be changed.'
        else:
            # A preceding ``kubectl diff`` has already established that a
            # change exists.  Keep that fact even if this kubectl version
            # produces no parseable resource-status line for dry-run apply.
            ret['result'] = None
            ret['changes'] = {'manifests': {'diff': 'would be changed'}}
            ret['comment'] = 'Dry-run validation passed. Manifests would be changed.'
        if wait:
            wait_commands = [' '.join(_build_wait_command(binary, c)) for c in wait]
            ret['comment'] += '\nWould wait first: {0}'.format('; '.join(wait_commands))
        return ret

    result = __salt__['cmd.run_all'](
        command,
        python_shell=False,
        stdin=manifest,
    )

    if result.get('retcode') != 0:
        ret['result'] = False
        ret['comment'] = _command_failure_comment(result)
        return ret

    stdout = result.get('stdout') or ''
    changes = _parse_changes(stdout)
    if changes:
        ret['changes'] = {'manifests': changes}
        ret['comment'] = 'Manifests were applied.'
    else:
        ret['comment'] = 'Manifests are already up to date.'

    return ret


def absent(name, binary=DEFAULT_BINARY, source=None, content=None,
           template=False, template_vars=None):
    '''
    Delete Kubernetes manifests via k0s kubectl delete.

    Resources that do not exist are silently ignored (``--ignore-not-found``).

    At least one of source or content must be provided. Both may be given
    simultaneously — their YAML documents are concatenated before deleting.

    name
        Arbitrary identifier used as the state name.

    binary
        Path to the k0s binary. Defaults to /usr/local/bin/k0s.

    source
        Path to a manifest file on the local filesystem.

    content
        Inline YAML manifest string.

    template
        When ``True``, render ``content`` and ``source`` file contents as
        Jinja2 templates before deleting. See ``applied`` for available
        template variables. Defaults to ``False``.

    template_vars
        Optional dict of additional variables made available inside the
        Jinja2 template when ``template=True``.

    Example pillar::

        k0s:
          manifests_absent:
            - name: old-app
              content: |
                apiVersion: apps/v1
                kind: Deployment
                metadata:
                  name: old-app
                  namespace: default
    '''
    manifest, ret = _prepare_manifest(
        name, binary, source, content, template, template_vars,
    )
    if manifest is None:
        return ret

    command = [binary, 'kubectl', 'delete', '-f', '-', '--ignore-not-found']

    if __opts__.get('test'):
        dry_run_command = command + ['--dry-run=server']
        result = __salt__['cmd.run_all'](
            dry_run_command,
            python_shell=False,
            stdin=manifest,
        )
        if result.get('retcode') != 0:
            ret['result'] = False
            ret['comment'] = 'Dry-run validation failed: {0}'.format(
                (result.get('stderr') or result.get('stdout') or 'no output').strip()
            )
            return ret
        stdout = result.get('stdout') or ''
        changes = _parse_delete_changes(stdout)
        if changes:
            ret['result'] = None
            ret['changes'] = {'manifests': changes}
            ret['comment'] = 'Dry-run validation passed. Manifests would be deleted.'
        else:
            ret['result'] = True
            ret['comment'] = 'Dry-run validation passed. Manifests are already absent.'
        return ret

    result = __salt__['cmd.run_all'](
        command,
        python_shell=False,
        stdin=manifest,
    )

    if result.get('retcode') != 0:
        ret['result'] = False
        ret['comment'] = _delete_failure_comment(result)
        return ret

    stdout = result.get('stdout') or ''
    changes = _parse_delete_changes(stdout)
    if changes:
        ret['changes'] = {'manifests': changes}
        ret['comment'] = 'Manifests were deleted.'
    else:
        ret['comment'] = 'Manifests are already absent.'

    return ret


def _prepare_manifest(name, binary, source, content, template, template_vars):
    '''Validate inputs, read *source*, render templates and assemble the final
    manifest string.

    Returns ``(manifest, ret)`` where *manifest* is the assembled YAML string
    or ``None`` when validation fails.  *ret* is the state return dict —
    pre-filled with an error when *manifest* is ``None``.
    '''
    ret = {
        'name': name,
        'changes': {},
        'result': True,
        'comment': '',
    }

    if source is None and content is None:
        ret['result'] = False
        ret['comment'] = 'At least one of source or content must be provided.'
        return None, ret

    if content is not None and not isinstance(content, str):
        ret['result'] = False
        ret['comment'] = 'content must be a string.'
        return None, ret

    if content is not None and not _strip_trailing_separator(content).strip():
        ret['result'] = False
        ret['comment'] = 'content must not be empty.'
        return None, ret

    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        ret['result'] = False
        ret['comment'] = 'Missing required file: {0}.'.format(binary)
        return None, ret

    source_content = None
    if source is not None:
        source_result = _read_source(source)
        if not source_result['result']:
            if content is None:
                ret['result'] = False
                ret['comment'] = source_result['comment']
                return None, ret
        else:
            source_content = source_result['content']

    if template:
        render_error = None
        if source_content is not None:
            render_result = _render_template(source_content, template_vars)
            if render_result['result']:
                source_content = render_result['content']
            else:
                render_error = render_result['comment']
        if render_error is None and content is not None:
            render_result = _render_template(content, template_vars)
            if render_result['result']:
                content = render_result['content']
            else:
                render_error = render_result['comment']
        if render_error is not None:
            ret['result'] = False
            ret['comment'] = render_error
            return None, ret

    parts = []
    if source_content is not None:
        parts.append(source_content)
    if content is not None:
        parts.append(content)
    if len(parts) == 1:
        manifest = parts[0]
    else:
        manifest = '\n---\n'.join(_strip_trailing_separator(p) for p in parts)

    return manifest, ret


_WAIT_KNOWN_KEYS = {'for', 'resource', 'timeout', 'namespace'}
_WAIT_STRING_KEYS = ('for', 'resource', 'timeout', 'namespace')


def _validate_wait(wait):
    if not isinstance(wait, list):
        return 'wait must be a list.'
    for i, condition in enumerate(wait):
        if not isinstance(condition, dict):
            return 'wait[{0}] must be a dict.'.format(i)
        unknown = set(condition) - _WAIT_KNOWN_KEYS
        if unknown:
            return 'wait[{0}] contains unknown key(s): {1}.'.format(
                i, ', '.join(sorted(unknown))
            )
        if 'for' not in condition:
            return 'wait[{0}] is missing required key "for".'.format(i)
        if 'resource' not in condition:
            return 'wait[{0}] is missing required key "resource".'.format(i)
        for key in _WAIT_STRING_KEYS:
            if key in condition and not isinstance(condition[key], str):
                return 'wait[{0}]["{1}"] must be a string.'.format(i, key)
        if not condition['for'].strip():
            return 'wait[{0}]["for"] must not be empty.'.format(i)
        if not condition['resource'].strip():
            return 'wait[{0}]["resource"] must not be empty.'.format(i)
    return None


def _build_wait_command(binary, condition):
    command = [binary, 'kubectl', 'wait',
               '--for={0}'.format(condition['for']),
               condition['resource']]
    if 'namespace' in condition:
        command.extend(['-n', condition['namespace']])
    if 'timeout' in condition:
        command.append('--timeout={0}'.format(condition['timeout']))
    return command


_WAIT_RETRY_INTERVAL = 2
_WAIT_NOT_FOUND_PHRASES = ('not found', 'notfound')


def _run_wait(binary, condition, _sleep=None, _time=None):
    '''
    Run kubectl wait for a condition, retrying when the resource does not exist
    yet. ``kubectl wait`` fails immediately with NotFound if the resource has
    not been created yet (e.g. a CRD installed by a Helm chart that is still
    starting up). This wrapper retries until the timeout is exhausted.
    '''
    if _sleep is None:
        _sleep = time.sleep
    if _time is None:
        _time = time.time

    wait_command = _build_wait_command(binary, condition)
    timeout_seconds = _parse_timeout_seconds(condition.get('timeout', '30s'))
    deadline = _time() + timeout_seconds

    while True:
        result = __salt__['cmd.run_all'](wait_command, python_shell=False)
        if result.get('retcode') == 0:
            return result
        output = (result.get('stderr') or result.get('stdout') or '').lower()
        if any(p in output for p in _WAIT_NOT_FOUND_PHRASES) and _time() < deadline:
            _sleep(_WAIT_RETRY_INTERVAL)
            if _time() >= deadline:
                return result
            continue
        return result


def _parse_timeout_seconds(timeout_str):
    '''Parse a kubectl timeout string into seconds.

    Supports single-unit values (``60s``, ``2m``, ``1h``) as well as
    combined formats (``1m30s``, ``1h2m30s``).
    '''
    text = timeout_str.strip()
    total = 0
    found = False
    for match in re.finditer(r'(\d+)(s|m|h)', text):
        found = True
        value, unit = int(match.group(1)), match.group(2)
        total += value * {'s': 1, 'm': 60, 'h': 3600}[unit]
    return total if found else 30


def _wait_failure_comment(result, condition):
    output = result.get('stderr') or result.get('stdout') or 'no output'
    return 'k0s kubectl wait failed for {0} (--for={1}) with exit code {2}: {3}'.format(
        condition['resource'],
        condition['for'],
        result.get('retcode'),
        output.strip(),
    )


def _read_source(source):
    if not os.path.isfile(source):
        return {
            'result': False,
            'comment': 'Source file not found: {0}.'.format(source),
        }

    try:
        with open(source, 'r') as manifest_file:
            return {'result': True, 'content': manifest_file.read()}
    except OSError as exc:
        return {
            'result': False,
            'comment': 'Unable to read source file {0}: {1}.'.format(source, exc),
        }


_CHANGE_SUFFIXES = (
    (' created (server dry run)', 'created'),
    (' configured (server dry run)', 'configured'),
    (' serverside-applied (server dry run)', 'serverside-applied'),
    (' created', 'created'),
    (' configured', 'configured'),
    (' serverside-applied', 'serverside-applied'),
)


def _parse_changes(output):
    changes = {}

    for line in output.splitlines():
        line = line.strip()
        for suffix, key in _CHANGE_SUFFIXES:
            if line.endswith(suffix):
                changes.setdefault(key, []).append(line[: -len(suffix)])
                break

    return changes


_DELETE_SUFFIXES = (
    (' deleted (server dry run)', 'deleted'),
    (' deleted (dry run)', 'deleted'),
    (' deleted', 'deleted'),
)


def _parse_delete_changes(output):
    changes = {}

    for line in output.splitlines():
        line = line.strip()
        for suffix, key in _DELETE_SUFFIXES:
            if line.endswith(suffix):
                changes.setdefault(key, []).append(line[: -len(suffix)])
                break

    return changes


def _strip_trailing_separator(content):
    '''Remove a trailing YAML document separator (---) from a manifest string.'''
    return re.sub(r'\s*---\s*\Z', '', content)


def _command_failure_comment(result):
    output = result.get('stderr') or result.get('stdout') or 'no output'
    return 'k0s kubectl apply failed with exit code {0}: {1}'.format(
        result.get('retcode'),
        output.strip(),
    )


def _diff_failure_comment(result):
    output = result.get('stderr') or result.get('stdout') or 'no output'
    return 'k0s kubectl diff failed with exit code {0}: {1}'.format(
        result.get('retcode'),
        output.strip(),
    )


def _delete_failure_comment(result):
    output = result.get('stderr') or result.get('stdout') or 'no output'
    return 'k0s kubectl delete failed with exit code {0}: {1}'.format(
        result.get('retcode'),
        output.strip(),
    )


def _render_template(text, template_vars=None):
    '''Render *text* as a Jinja2 template with Salt dunders as context variables.

    Returns a dict with ``result`` (bool) and either ``content`` (str) on
    success or ``comment`` (str) on failure.
    '''
    ctx = {
        'pillar': __pillar__,
        'grains': __grains__,
        'opts': __opts__,
        'salt': __salt__,
    }
    if template_vars:
        ctx.update(template_vars)

    try:
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        rendered = env.from_string(text).render(**ctx)
        return {'result': True, 'content': rendered}
    except jinja2.TemplateError as exc:
        return {
            'result': False,
            'comment': 'Failed to render manifest template: {0}'.format(exc),
        }
