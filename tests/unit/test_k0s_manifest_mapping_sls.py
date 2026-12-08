import jinja2
import yaml


def _render(pillar):
    def pillar_get(path, default=None):
        value = pillar
        for key in path.split(':'):
            if not isinstance(value, dict) or key not in value:
                return default
            value = value[key]
        return value

    environment = jinja2.Environment(
        loader=jinja2.FileSystemLoader('.'),
        extensions=['jinja2.ext.do'],
    )
    result = environment.get_template('k0s/manifest.sls').render(
        salt={'pillar.get': pillar_get},
    )
    return yaml.safe_load(result) or {}


def _params(states, name):
    entries = states['k0s_manifest_' + name]['k0s_manifest.applied']
    return {key: value for entry in entries for key, value in entry.items()}


def test_mapping_key_sets_state_id_and_name():
    states = _render({'k0s': {'manifests': {
        'provider': {'content': 'kind: ConfigMap'},
    }}})

    assert set(states) == {'k0s_manifest_provider'}
    assert _params(states, 'provider')['name'] == 'provider'


def test_mapping_key_cannot_be_overridden_by_entry_name():
    states = _render({'k0s': {'manifests': {
        'first': {'name': 'duplicate', 'content': 'kind: ConfigMap'},
        'second': {'name': 'duplicate', 'content': 'kind: Secret'},
    }}})

    assert set(states) == {'k0s_manifest_first', 'k0s_manifest_second'}
    assert _params(states, 'first')['name'] == 'first'
    assert _params(states, 'second')['name'] == 'second'


def test_mapping_requires_uses_prefixed_state_id():
    states = _render({'k0s': {'manifests': {
        'provider': {'content': 'kind: ConfigMap'},
        'consumer': {'content': 'kind: Secret', 'requires': ['provider']},
    }}})

    assert _params(states, 'consumer')['require'] == [
        {'k0s_manifest': 'k0s_manifest_provider'},
    ]


def test_missing_dependency_is_preserved_for_salt_error():
    states = _render({'k0s': {'manifests': {
        'consumer': {'content': 'kind: Secret', 'requires': ['missing']},
    }}})

    assert _params(states, 'consumer')['require'] == [
        {'k0s_manifest': 'k0s_manifest_missing'},
    ]


def test_manifests_extra_is_ignored():
    states = _render({'k0s': {'manifests_extra': {
        'legacy': {'content': 'kind: ConfigMap'},
    }}})

    assert states == {}


def test_empty_mapping_renders_no_states():
    assert _render({'k0s': {'manifests': {}}}) == {}


def test_default_pillar_uses_mapping_format():
    with open('k0s/defaults.yaml') as defaults_file:
        defaults = yaml.safe_load(defaults_file)

    assert defaults['k0s']['manifests'] == {}
    assert 'manifests_extra' not in defaults['k0s']


def test_duplicate_requires_are_collapsed():
    states = _render({'k0s': {'manifests': {
        'consumer': {'content': 'kind: Secret', 'requires': ['first', 'first', 'second']},
    }}})

    assert _params(states, 'consumer')['require'] == [
        {'k0s_manifest': 'k0s_manifest_first'},
        {'k0s_manifest': 'k0s_manifest_second'},
    ]


def test_self_dependency_is_not_silently_removed():
    states = _render({'k0s': {'manifests': {
        'consumer': {'content': 'kind: Secret', 'requires': ['consumer']},
    }}})

    assert _params(states, 'consumer')['require'] == [
        {'k0s_manifest': 'k0s_manifest_consumer'},
    ]


def test_long_secret_content_is_preserved():
    token = 'A' * 300
    states = _render({'k0s': {'manifests': {
        'secret': {'content': 'kind: Secret\ndata:\n  token: ' + token + '\n'},
    }}})

    assert 'token: ' + token in _params(states, 'secret')['content']
