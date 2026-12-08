import jinja2
import yaml

MANIFEST_SLS_PATH = 'k0s/manifest.sls'


def _render(pillar_data):
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader('.'),
        extensions=['jinja2.ext.do'],
    )

    def pillar_get(key, default=None):
        keys = key.split(':')
        val = pillar_data
        for k in keys:
            if isinstance(val, dict) and k in val:
                val = val[k]
            else:
                return default
        return val

    template = env.get_template(MANIFEST_SLS_PATH)
    return template.render(salt={'pillar.get': pillar_get})


def _state_ids(rendered):
    """Return top-level state IDs from rendered SLS (YAML keys)."""
    parsed = yaml.safe_load(rendered)
    if not parsed:
        return set()
    return set(parsed.keys())


def _state_block(rendered, state_id):
    parsed = yaml.safe_load(rendered)
    return parsed[state_id]


def _params(rendered, state_id):
    block = _state_block(rendered, state_id)
    return {k: v for item in block['k0s_manifest.applied'] for k, v in item.items()}


_B64_TOKEN = 'c29tZXZlcnlsb25nYmFzZTY0ZW5jb2RlZHN0cmluZw=='

_SECRET_CONTENT = (
    'apiVersion: v1\n'
    'kind: Secret\n'
    'metadata:\n'
    '  name: my-secret\n'
    'data:\n'
    f'  token: {_B64_TOKEN}\n'
)


def test_no_manifests_renders_empty():
    rendered = _render({'k0s': {}})

    assert yaml.safe_load(rendered) is None


def test_map_key_becomes_state_id():
    rendered = _render({'k0s': {'manifests': {
        'my-crds': {'source': '/srv/salt/crds.yaml'},
    }}})

    assert 'k0s_manifest_my-crds' in _state_ids(rendered)


def test_map_key_becomes_name_field():
    rendered = _render({'k0s': {'manifests': {
        'my-crds': {'source': '/srv/salt/crds.yaml'},
    }}})

    assert _params(rendered, 'k0s_manifest_my-crds')['name'] == 'my-crds'


def test_map_multiple_keys_produce_distinct_state_ids():
    rendered = _render({'k0s': {'manifests': {
        'crds': {'source': '/srv/salt/crds.yaml'},
        'connectors': {'source': '/srv/salt/connectors.yaml'},
    }}})

    ids = _state_ids(rendered)
    assert 'k0s_manifest_crds' in ids
    assert 'k0s_manifest_connectors' in ids


def test_map_source_is_passed_through():
    rendered = _render({'k0s': {'manifests': {
        'crds': {'source': '/srv/salt/crds.yaml'},
    }}})

    assert _params(rendered, 'k0s_manifest_crds')['source'] == '/srv/salt/crds.yaml'


def test_map_wait_is_passed_through():
    rendered = _render({'k0s': {'manifests': {
        'crds': {
            'source': '/srv/salt/crds.yaml',
            'wait': [{'for': 'condition=Established', 'resource': 'crd/foo', 'timeout': '60s'}],
        },
    }}})

    assert _params(rendered, 'k0s_manifest_crds')['wait'] == [
        {'for': 'condition=Established', 'resource': 'crd/foo', 'timeout': '60s'},
    ]


def test_map_content_source_and_wait_all_passed_through():
    rendered = _render({'k0s': {'manifests': {
        'external-secrets-connectors': {
            'source': '/etc/k0s/external-secrets-connectors.yaml',
            'content': 'apiVersion: external-secrets.io/v1\nkind: ClusterSecretStore\n',
            'wait': [{'for': 'condition=Established',
                      'resource': 'crd/clustersecretstores.external-secrets.io',
                      'timeout': '60s'}],
        },
    }}})

    params = _params(rendered, 'k0s_manifest_external-secrets-connectors')
    assert params['name'] == 'external-secrets-connectors'
    assert params['source'] == '/etc/k0s/external-secrets-connectors.yaml'
    assert 'ClusterSecretStore' in params['content']
    assert params['wait'][0]['resource'] == 'crd/clustersecretstores.external-secrets.io'


def _extract_content(rendered, state_id):
    return _params(rendered, state_id)['content']


def test_content_base64_value_preserved_in_map_format():
    rendered = _render({'k0s': {'manifests': {
        'my-secrets': {'content': _SECRET_CONTENT},
    }}})

    assert f'token: {_B64_TOKEN}' in _extract_content(rendered, 'k0s_manifest_my-secrets')


def test_map_manifest_template_true_is_passed_through():
    """template: true from a map entry must appear in the rendered state."""
    rendered = _render({'k0s': {'manifests': {
        'my-cm': {'content': 'apiVersion: v1\nkind: ConfigMap\n', 'template': True},
    }}})

    assert _params(rendered, 'k0s_manifest_my-cm')['template'] is True


def test_map_manifest_without_template_omits_template_param():
    """When template is not set in a map entry, it must be absent from the state."""
    rendered = _render({'k0s': {'manifests': {
        'my-cm': {'content': 'apiVersion: v1\nkind: ConfigMap\n'},
    }}})

    assert 'template' not in _params(rendered, 'k0s_manifest_my-cm')


def test_map_manifest_template_vars_are_passed_through():
    """template_vars from a map entry must be passed to the rendered state."""
    rendered = _render({'k0s': {'manifests': {
        'my-cm': {
            'content': 'apiVersion: v1\nkind: ConfigMap\n',
            'template': True,
            'template_vars': {'zone': 'eu-west'},
        },
    }}})

    params = _params(rendered, 'k0s_manifest_my-cm')
    assert params['template_vars'] == {'zone': 'eu-west'}
