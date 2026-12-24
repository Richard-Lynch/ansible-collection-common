# Copyright: (c) 2026, Richard Lynch
# GNU General Public License v3.0+ (see https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""The secrets_manager role treats an item as absent only when 1Password says it is absent.

``ensure`` and ``generate`` create an item they read as absent. If any failed read (a rate limit,
a network error, an auth failure) counted as absent, a transient failure followed by a create that
succeeds would mint a second item with a new value for a credential that is in use.

This test renders the role's own classification task (``tasks/main.yml``, "Classify the lookup")
against the stderr that op 2.x prints for each case, and checks:

- only op's not-found sentence classifies as ``absent``;
- every other failed read classifies as ``failed``, with the error class the failure message names;
- a successful read is ``present`` whatever its stderr says.
"""

from __future__ import annotations

import os

import pytest
import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

_HERE = os.path.dirname(os.path.abspath(__file__))
TASKS = os.path.join(
    _HERE, "..", "..", "..", "roles", "secrets_manager", "tasks", "main.yml"
)
CLASSIFY = "Classify the lookup (present, absent, or a failed read)"
FAIL = "Lookup — a failed read is not an absent item: stop, and create nothing"
PREFIX = "[ERROR] 2026/01/01 00:00:00 "

# (stderr, expected read state, expected error class). The messages are op's own wording.
CASES = [
    (
        PREFIX + '"service/example/x" isn\'t an item in the "Example-Vault" vault. '
        "Specify the item with its UUID, name, or domain.",
        "absent",
        "not_found",
    ),
    (
        PREFIX + '"service/example/x" isn\'t an item. '
        "Specify the item with its UUID, name, or domain.",
        "absent",
        "not_found",
    ),
    (
        PREFIX
        + "Too many requests. Your client has been rate-limited. Try again in  seconds",
        "failed",
        "rate_limited",
    ),
    (
        PREFIX + '"Example-Vault" isn\'t a vault in this account. '
        "Specify the vault with its ID or name.",
        "failed",
        "vault_not_found",
    ),
    (
        PREFIX + 'More than one item matches "service/example/x". '
        "Try again and specify the item by its ID:",
        "failed",
        "ambiguous_title",
    ),
    (
        PREFIX + '"password" isn\'t a field in the "service/example/x" item.',
        "failed",
        "field_missing",
    ),
    (
        PREFIX + "You are not currently signed in. Please run `op signin --help`",
        "failed",
        "auth",
    ),
    (
        PREFIX + 'Get "https://example.invalid/api": dial tcp: lookup example.invalid: '
        "no such host",
        "failed",
        "network",
    ),
    ("", "failed", "unknown"),
    (PREFIX + "something op has never said before", "failed", "unknown"),
]


def _task_list():
    with open(TASKS, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _tasks():
    return {t.get("name"): t for t in _task_list()}


def _trust(value):
    if isinstance(value, str):
        return trust_as_template(value)
    if isinstance(value, dict):
        return {k: _trust(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_trust(v) for v in value]
    return value


def _classify(rc, stderr, stdout=""):
    task = _tasks()[CLASSIFY]
    variables = {
        "_current": {"rc": rc, "stderr": stderr, "stdout": stdout},
        "secrets_manager_action": "ensure",
    }
    variables.update(task.get("vars") or {})
    templar = Templar(loader=DataLoader(), variables=_trust(variables))
    facts = task["ansible.builtin.set_fact"]
    return {k: str(templar.template(_trust(v))).strip() for k, v in facts.items()}


@pytest.mark.parametrize("stderr,state,error_class", CASES)
def test_failed_read_classification(stderr, state, error_class):
    got = _classify(1, stderr)
    assert got == {"_sm_read": state, "_sm_read_error_class": error_class}


def test_successful_read_is_present_whatever_stderr_says():
    got = _classify(0, "a warning on stderr", stdout='{"value": "x"}')
    assert got == {"_sm_read": "present", "_sm_read_error_class": "none"}


def test_failed_read_stops_before_any_write():
    """The fail task sits before the check-mode stop and every write, and fires on 'failed'."""
    names = [t.get("name") for t in _task_list()]
    fail_at = names.index(FAIL)
    assert names.index(CLASSIFY) < fail_at
    assert fail_at < names.index(
        "Check mode — report the write this action would make, and stop"
    )
    assert fail_at < names.index("Generate — create the item")
    when = _tasks()[FAIL]["when"]
    assert "_sm_read == 'failed'" in when


def test_classification_and_failure_never_read_stdout():
    """A successful read's stdout IS the value; only stderr may decide or be shown."""
    tasks = _tasks()
    for name in (CLASSIFY, FAIL):
        assert "stdout" not in yaml.safe_dump(tasks[name])
