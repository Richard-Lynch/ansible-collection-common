# Copyright: (c) 2026, Richard Lynch
# GNU General Public License v3.0+ (see https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for plugins/lookup/onepassword_cached.py — where the cache file lives.

The cache path is NOT fixed: a relative ``cache_file`` resolves against the directory of the active
ansible.cfg when there is one, and against the WORKING DIRECTORY when there is not. That second
case is the one that surprises: the same play started from two directories reads two different
caches, so a warm cache looks cold and every read becomes a real `op` call. These tests pin the
documented behaviour, including through ``run()`` itself, so the docs and the code cannot drift.
"""

from __future__ import annotations

import json
import os
import stat

import pytest

from ansible_collections.richard_lynch.common.plugins.lookup import onepassword_cached as opc

TERM, VAULT, FIELD = "service/example-app/db-password", "Example-Vault", "password"
KEY = f"{VAULT}:{TERM}:{FIELD}:"


def test_relative_path_resolves_against_the_ansible_cfg_directory(tmp_path):
    cfg = tmp_path / "project" / "ansible.cfg"
    got = opc.resolve_cache_path(".credentials_cache.json", {"ansible_config_file": str(cfg)})
    assert got == str(tmp_path / "project" / ".credentials_cache.json")


def test_without_a_config_file_it_resolves_against_the_working_directory(tmp_path):
    got = opc.resolve_cache_path(".credentials_cache.json", {}, cwd=str(tmp_path))
    assert got == str(tmp_path / ".credentials_cache.json")


def test_without_variables_at_all_it_uses_the_real_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert opc.resolve_cache_path(".credentials_cache.json") == os.path.join(
        os.getcwd(), ".credentials_cache.json"
    )


def test_an_empty_config_file_variable_falls_back_to_the_working_directory(tmp_path):
    # ansible_config_file is None/'' when Ansible runs with no config file; that must not resolve
    # to a path relative to '' (i.e. silently the cwd of whatever imported the plugin).
    for empty in (None, ""):
        got = opc.resolve_cache_path("c.json", {"ansible_config_file": empty}, cwd=str(tmp_path))
        assert got == str(tmp_path / "c.json")


def test_an_absolute_path_is_used_as_given(tmp_path):
    absolute = str(tmp_path / "elsewhere" / "cache.json")
    cfg = str(tmp_path / "project" / "ansible.cfg")
    assert opc.resolve_cache_path(absolute, {"ansible_config_file": cfg}) == absolute
    assert opc.resolve_cache_path(absolute, {}, cwd="/nonexistent") == absolute


def test_no_name_means_the_documented_default():
    got = opc.resolve_cache_path(None, {}, cwd="/x")
    assert got == os.path.join("/x", opc.DEFAULT_CACHE_FILE)


def test_documented_default_matches_the_code():
    import yaml

    doc = yaml.safe_load(opc.DOCUMENTATION)
    assert doc["options"]["cache_file"]["default"] == opc.DEFAULT_CACHE_FILE


@pytest.fixture
def lookup(monkeypatch):
    """A LookupModule whose module-level cache starts empty for each test."""
    monkeypatch.setattr(opc, "CACHE", {})
    module = opc.LookupModule()
    # Instantiated directly rather than through the plugin loader, so it has no option
    # definitions; stand in the documented defaults for the options run() reads.
    defaults = {"cache_file": opc.DEFAULT_CACHE_FILE, "missing": "fail", "refresh": False}
    monkeypatch.setattr(module, "set_options", lambda **_k: None)
    monkeypatch.setattr(module, "get_option", defaults.get)
    return module


def test_run_reads_a_cache_hit_from_the_cwd_when_no_config_file_is_set(
    tmp_path, monkeypatch, lookup
):
    # End to end through run(): a value cached in the cwd is returned WITHOUT any 1Password
    # call. The upstream loader is replaced with one that fails the test if it is ever reached.
    (tmp_path / ".credentials_cache.json").write_text(json.dumps({KEY: "from-cwd-cache"}))
    monkeypatch.chdir(tmp_path)

    def no_op_calls(*_a, **_k):
        raise AssertionError("cache hit must not reach community.general.onepassword")

    monkeypatch.setattr("ansible.plugins.loader.lookup_loader.get", no_op_calls)
    assert lookup.run([TERM], variables={}, vault=VAULT, field=FIELD) == ["from-cwd-cache"]


def test_run_prefers_the_config_directory_over_the_cwd(tmp_path, monkeypatch, lookup):
    project, elsewhere = tmp_path / "project", tmp_path / "elsewhere"
    project.mkdir()
    elsewhere.mkdir()
    (project / ".credentials_cache.json").write_text(json.dumps({KEY: "from-project"}))
    (elsewhere / ".credentials_cache.json").write_text(json.dumps({KEY: "from-cwd"}))
    monkeypatch.chdir(elsewhere)
    variables = {"ansible_config_file": str(project / "ansible.cfg")}
    assert lookup.run([TERM], variables=variables, vault=VAULT, field=FIELD) == ["from-project"]


ENV_VAR = "OP_CREDENTIALS_CACHE_FILE"


@pytest.fixture
def loaded(tmp_path, monkeypatch):
    """The lookup with Ansible's real option handling, fed from the plugin's own documentation.

    Registered by hand instead of through the plugin loader, which finds a collection only under
    ``ansible-test`` and not under plain ``pytest``. The upstream 1Password lookup is replaced with
    one that returns a fixed value.
    """
    import yaml
    from ansible import constants
    from ansible.plugins.loader import lookup_loader

    monkeypatch.setattr(opc, "CACHE", {})
    monkeypatch.delenv(ENV_VAR, raising=False)
    name = "richard_lynch.common.onepassword_cached"
    options = yaml.safe_load(opc.DOCUMENTATION)["options"]
    constants.config.initialize_plugin_configuration_definitions("lookup", name, options)
    module = opc.LookupModule()
    module._load_name = name

    class Upstream:
        def run(self, _terms, **_kwargs):
            return ["fetched"]

    monkeypatch.setattr(lookup_loader, "get", lambda *_a, **_k: Upstream())
    project = tmp_path / "project"
    project.mkdir()
    variables = {"ansible_config_file": str(project / "ansible.cfg")}

    def read(**kwargs):
        return module.run([TERM], variables=variables, vault=VAULT, field=FIELD, **kwargs)

    return read


def written(root):
    """Every cache file under ``root``, after checking that each holds the fetched value."""
    files = sorted(p for p in root.rglob("*") if p.is_file())
    assert all(json.loads(p.read_text()) == {KEY: "fetched"} for p in files)
    return files


def test_without_argument_or_environment_the_default_path_is_used(tmp_path, loaded):
    assert loaded() == ["fetched"]
    assert written(tmp_path) == [tmp_path / "project" / opc.DEFAULT_CACHE_FILE]


def test_the_environment_variable_moves_the_cache(tmp_path, monkeypatch, loaded):
    monkeypatch.setenv(ENV_VAR, str(tmp_path / "from-env.json"))
    assert loaded() == ["fetched"]
    assert written(tmp_path) == [tmp_path / "from-env.json"]


def test_an_explicit_argument_wins_over_the_environment(tmp_path, monkeypatch, loaded):
    monkeypatch.setenv(ENV_VAR, str(tmp_path / "from-env.json"))
    assert loaded(cache_file=str(tmp_path / "from-argument.json")) == ["fetched"]
    assert written(tmp_path) == [tmp_path / "from-argument.json"]


@pytest.mark.parametrize("already_there", [False, True])
def test_the_cache_is_only_readable_by_its_owner(tmp_path, monkeypatch, loaded, already_there):
    path = tmp_path / "from-env.json"
    if already_there:
        path.write_text("{}")
        path.chmod(0o644)
    monkeypatch.setenv(ENV_VAR, str(path))
    old = os.umask(0)
    try:
        loaded()
    finally:
        os.umask(old)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
