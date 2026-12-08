{%- set manifests = salt['pillar.get']('k0s:manifests', {}) %}
{%- set binary = salt['pillar.get']('k0s:binary', '/usr/local/bin/k0s') %}

{%- for manifest_name, manifest in manifests.items() %}
k0s_manifest_{{ manifest_name }}:
  k0s_manifest.applied:
    - name: {{ manifest_name | tojson }}
    - binary: {{ binary }}
    {%- if manifest.requires is defined %}
      {%- set dependencies = [] %}
      {%- for dependency in manifest.requires %}
        {%- if dependency not in dependencies %}
          {%- do dependencies.append(dependency) %}
        {%- endif %}
      {%- endfor %}
      {%- if dependencies %}
    - require:
        {%- for dependency in dependencies %}
      - k0s_manifest: {{ ('k0s_manifest_' ~ dependency) | tojson }}
        {%- endfor %}
      {%- endif %}
    {%- endif %}
    {%- if manifest.source is defined %}
    - source: {{ manifest.source }}
    {%- endif %}
    {%- if manifest.content is defined %}
    - content: |
        {{ manifest.content | indent(8, first=False, blank=True) }}
    {%- endif %}
    {%- if manifest.wait is defined %}
    - wait: {{ manifest.wait | tojson }}
    {%- endif %}
    {%- if manifest.template is defined %}
    - template: {{ manifest.template | tojson }}
    {%- endif %}
    {%- if manifest.template_vars is defined %}
    - template_vars: {{ manifest.template_vars | tojson }}
    {%- endif %}
{%- endfor %}
