# Copyright: (c) 2026, Richard Lynch
# GNU General Public License v3.0+ (see https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""The secrets_manager role never puts a secret value into a process's arguments.

A command's argv is visible to every process on the controller that can list processes, and
``no_log`` does not cover it. A ``shell`` task that receives the value through ``environment:`` is
no better: the shell expands ``${VAR}`` into the argv of the program it runs.

So this test renders every ``command``/``shell`` task in the role's ``tasks/main.yml`` with a
SENTINEL as the new value and others as the current values, the way a process listing would see
them:

- a ``command`` task's argv is its rendered ``argv`` list, or its rendered ``cmd`` string;
- a ``shell`` task's argv is its rendered command string after ``$VAR``/``${VAR}`` expansion from
  its rendered ``environment``, since that is what the shell hands to the program it starts.

The sentinels must appear in no task's argv. The new value must appear in the ``stdin`` of the
create and edit tasks, so a role that stopped writing the value at all cannot pass. The roll
template is built by running the role's own field-building expression over a sample item.
"""

from __future__ import annotations

import json
import os
import re

import pytest
import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

_HERE = os.path.dirname(os.path.abspath(__file__))
TASKS = os.path.join(
    _HERE, "..", "..", "..", "roles", "secrets_manager", "tasks", "main.yml"
)

NEW = "SENTINEL-NEW-9f3c2a7e"
OLD = "SENTINEL-OLD-41b8d6c0"
OTHER = "SENTINEL-OTHER-concealed-5e1d"
TITLE = "service/example-app/admin-password"
VAULT = "Example-Vault"

COMMAND_MODULES = (
    "ansible.builtin.command",
    "command",
    "ansible.builtin.shell",
    "shell",
)
SHELL_MODULES = ("ansible.builtin.shell", "shell")


def _trust(value):
    if isinstance(value, str):
        return trust_as_template(value)
    if isinstance(value, list):
        return [_trust(v) for v in value]
    if isinstance(value, dict):
        return {k: _trust(v) for k, v in value.items()}
    return value


def _tasks(nodes):
    """Every task in the file, blocks flattened, in file order."""
    for node in nodes or []:
        if "block" in node:
            yield from _tasks(node["block"])
            yield from _tasks(node.get("rescue"))
            yield from _tasks(node.get("always"))
        else:
            yield node


def _load():
    with open(TASKS, encoding="utf-8") as fh:
        return list(_tasks(yaml.safe_load(fh)))


def _module(task):
    for name in COMMAND_MODULES:
        if name in task:
            return name
    return None


def _sample_item(category="PASSWORD", field="password"):
    """An item as `op item get --format json --reveal` returns it."""
    value_field = {"id": field, "type": "CONCEALED", "label": field, "value": OLD}
    if field == "password":
        value_field["purpose"] = "PASSWORD"
    return {
        "id": "abcdefghijklmnopqrstuvwxyz",
        "title": TITLE,
        "version": 3,
        "vault": {"id": "vaultid", "name": VAULT},
        "category": category,
        "fields": [
            value_field,
            {
                "id": "notesPlain",
                "type": "STRING",
                "purpose": "NOTES",
                "label": "notesPlain",
            },
            {"id": "x1", "type": "STRING", "label": "notes", "value": "what it is for"},
            {
                "id": "x2",
                "type": "STRING",
                "label": "last_rotation",
                "value": "2000-01-01",
            },
            {"id": "x3", "type": "CONCEALED", "label": "recovery", "value": OTHER},
        ],
    }


def _base_vars(**over):
    v = {
        "secrets_manager_title": TITLE,
        "secrets_manager_vault": VAULT,
        "secrets_manager_allowed_vaults": [VAULT],
        "secrets_manager_category": "password",
        "secrets_manager_field": "password",
        "secrets_manager_value": NEW,
        "secrets_manager_notes": "",
        "secrets_manager_purpose": "example purpose",
        "secrets_manager_rotation_days": "90",
        "secrets_manager_tags": "service, example-app",
        "secrets_manager_list_tag": "",
        "secrets_manager_permanent_delete": False,
        "_sm_new_value": NEW,
        "_sm_current_value": OLD,
        "_sm_today": "2026-01-02",
        "_sm_exists": True,
        "_sm_item_read": {"rc": 0, "stdout": json.dumps(_sample_item())},
        "_sm_roll_fields": [],
    }
    v.update(over)
    return v


def _render(variables, value):
    return Templar(loader=DataLoader(), variables=variables).template(_trust(value))


def _task_vars(task, variables):
    merged = dict(variables)
    merged.update(task.get("vars") or {})
    return _trust(merged)


def _shell_expand(cmd, env):
    """What the shell hands to the program: $NAME and ${NAME} replaced from the environment."""
    return re.sub(
        r"\$\{(\w+)\}|\$(\w+)",
        lambda m: str(env.get(m.group(1) or m.group(2), "")),
        cmd,
    )


def _process_args(task, variables):
    """The task's process arguments as one string, as `ps -o args` would show them."""
    tv = _task_vars(task, variables)
    mod = _module(task)
    spec = task[mod]
    if mod in SHELL_MODULES:
        cmd = (
            spec
            if isinstance(spec, str)
            else spec.get("cmd", spec.get("_raw_params", ""))
        )
        env = _render(tv, task.get("environment") or {})
        return _shell_expand(str(_render(tv, cmd)), env)
    if isinstance(spec, str):
        return str(_render(tv, spec))
    if "argv" in spec:
        return " ".join(str(a) for a in _render(tv, spec["argv"]))
    return str(_render(tv, spec.get("cmd", "")))


def _stdin(task, variables):
    spec = task[_module(task)]
    if not isinstance(spec, dict) or "stdin" not in spec:
        return ""
    return str(_render(_task_vars(task, variables), spec["stdin"]))


def _environment(task, variables):
    """The task's rendered environment, as the process it starts would inherit it."""
    return _render(_task_vars(task, variables), task.get("environment") or {})


def _set_fact(facts, variables):
    """One set_fact: every key is rendered against the values BEFORE the task, then all are set."""
    rendered = {k: _render(_trust(variables), expr) for k, expr in facts.items()}
    variables.update(rendered)


def _run_roll_facts(tasks, variables):
    """Run the role's own roll set_fact tasks over the sample item, in file order, as Ansible does
    (a loop sets the facts once per item, each iteration seeing the previous one's values).
    """
    v = dict(variables)
    roll_facts = [
        t
        for t in tasks
        if "_sm_roll_fields" in (t.get("ansible.builtin.set_fact") or {})
    ]
    assert len(roll_facts) == 2, [t.get("name") for t in roll_facts]
    for task in roll_facts:
        facts = task["ansible.builtin.set_fact"]
        if "loop" in task:
            for field in json.loads(v["_sm_item_read"]["stdout"])["fields"]:
                v["item"] = field
                _set_fact(facts, v)
            v.pop("item", None)
        else:
            _set_fact(facts, v)
    return v


def _gate_holds(tasks, variables):
    """The roll HARD GATE's own conditions, evaluated against the built facts."""
    gate = _named(tasks, "Roll — HARD GATE")
    return all(
        _render(_trust(variables), "{{ %s }}" % cond)
        for cond in gate["ansible.builtin.assert"]["that"]
    )


def _named(tasks, prefix):
    found = [t for t in tasks if t.get("name", "").startswith(prefix)]
    assert len(found) == 1, (prefix, [t.get("name") for t in found])
    return found[0]


@pytest.fixture(scope="module")
def tasks():
    return _load()


def test_every_op_task_is_found(tasks):
    # A file this test could not parse into op tasks would pass every check below vacuously.
    op_tasks = [t for t in tasks if _module(t)]
    assert len(op_tasks) >= 5, [t.get("name") for t in op_tasks]


def test_no_secret_value_in_any_process_arguments(tasks):
    # The roll template is built here only when the role builds one, so this test judges argv
    # alone: a role that passed the value another way still fails HERE, on the argv it exposes.
    variables = _base_vars()
    if any(
        "_sm_roll_fields" in (t.get("ansible.builtin.set_fact") or {}) for t in tasks
    ):
        variables = _run_roll_facts(tasks, variables)
    for task in tasks:
        if not _module(task):
            continue
        args = _process_args(task, variables)
        for sentinel in (NEW, OLD, OTHER):
            assert sentinel not in args, "%r puts a secret value in argv" % task.get(
                "name"
            )


def test_no_secret_value_in_any_op_task_environment(tasks):
    # A child inherits its environment, and /proc/<pid>/environ (or `ps eww`) shows it to the same
    # user; a value there is exposed even when argv is clean.
    variables = _base_vars()
    if any(
        "_sm_roll_fields" in (t.get("ansible.builtin.set_fact") or {}) for t in tasks
    ):
        variables = _run_roll_facts(tasks, variables)
    for task in tasks:
        if not _module(task):
            continue
        env = json.dumps(_environment(task, variables), default=str)
        for sentinel in (NEW, OLD, OTHER):
            assert sentinel not in env, "%r puts a secret value in the environment" % (
                task.get("name")
            )


def test_no_op_task_runs_through_a_shell(tasks):
    for task in tasks:
        assert (
            _module(task) not in SHELL_MODULES
        ), "%r runs op through a shell, which expands values into argv" % task.get(
            "name"
        )


@pytest.mark.parametrize(
    "category,field,expected_category,expected_field",
    [
        ("password", "password", "PASSWORD", {"id": "password", "purpose": "PASSWORD"}),
        ("API Credential", "credential", "API_CREDENTIAL", {"id": "credential"}),
    ],
)
def test_create_carries_the_value_on_stdin_in_the_same_item_shape(
    tasks, category, field, expected_category, expected_field
):
    task = _named(tasks, "Generate — create the item")
    variables = _base_vars(
        secrets_manager_category=category, secrets_manager_field=field
    )
    assert task[_module(task)].get("stdin_add_newline") is False
    doc = json.loads(_stdin(task, variables))
    assert doc["title"] == TITLE
    assert doc["category"] == expected_category
    assert doc["tags"] == ["service", "example-app"]
    value_field = doc["fields"][0]
    assert value_field["value"] == NEW
    assert value_field["label"] == field
    assert value_field["type"] == "CONCEALED"
    for key, want in expected_field.items():
        assert value_field[key] == want
    by_label = {f["label"]: f for f in doc["fields"][1:]}
    assert set(by_label) == {
        "notes",
        "purpose",
        "last_rotation",
        "rotation_schedule_days",
    }
    assert all(f["type"] == "STRING" for f in by_label.values())
    assert (
        by_label["notes"]["value"] == "example purpose"
    )  # notes falls back to purpose
    assert by_label["last_rotation"]["value"] == "2026-01-02"
    assert by_label["rotation_schedule_days"]["value"] == "90"


def test_create_argv_reads_the_template_from_stdin(tasks):
    task = _named(tasks, "Generate — create the item")
    args = _process_args(task, _base_vars()).split()
    assert args[:3] == ["op", "item", "create"]
    assert args[-1] == "-"
    assert "--vault" in args and VAULT in args


def test_roll_edits_from_the_whole_item_on_stdin(tasks):
    variables = _run_roll_facts(tasks, _base_vars())
    assert _gate_holds(tasks, variables)
    task = _named(tasks, "Roll — replace the value + stamp last_rotation")
    assert task[_module(task)].get("stdin_add_newline") is False
    doc = json.loads(_stdin(task, variables))
    labels = [f["label"] for f in doc["fields"]]
    # every field kept, in the item's order, and nothing added when last_rotation exists
    assert labels == ["password", "notesPlain", "notes", "last_rotation", "recovery"]
    by_label = {f["label"]: f for f in doc["fields"]}
    assert by_label["password"]["value"] == NEW
    assert by_label["password"]["purpose"] == "PASSWORD"
    assert by_label["last_rotation"]["value"] == "2026-01-02"
    # another concealed field is written back as it was read, not lost or replaced
    assert by_label["recovery"]["value"] == OTHER
    assert doc["id"] == "abcdefghijklmnopqrstuvwxyz"
    assert doc["category"] == "PASSWORD"


def test_roll_adds_last_rotation_when_the_item_has_none(tasks):
    item = _sample_item(category="API_CREDENTIAL", field="credential")
    item["fields"] = [f for f in item["fields"] if f["label"] != "last_rotation"]
    variables = _base_vars(
        secrets_manager_category="API Credential",
        secrets_manager_field="credential",
        _sm_item_read={"rc": 0, "stdout": json.dumps(item)},
    )
    variables = _run_roll_facts(tasks, variables)
    task = _named(tasks, "Roll — replace the value + stamp last_rotation")
    doc = json.loads(_stdin(task, variables))
    by_label = {f["label"]: f for f in doc["fields"]}
    assert by_label["credential"]["value"] == NEW
    assert by_label["last_rotation"] == {
        "label": "last_rotation",
        "type": "STRING",
        "value": "2026-01-02",
    }


def _roll_doc(tasks, item, **over):
    variables = _run_roll_facts(
        tasks, _base_vars(_sm_item_read={"rc": 0, "stdout": json.dumps(item)}, **over)
    )
    task = _named(tasks, "Roll — replace the value + stamp last_rotation")
    return variables, json.loads(_stdin(task, variables))


def test_roll_finds_a_built_in_field_whose_label_was_renamed(tasks):
    # The built-in password field keeps its id when its label is changed in the app.
    item = _sample_item()
    item["fields"][0]["label"] = "Database password"
    variables, doc = _roll_doc(tasks, item)
    assert _gate_holds(tasks, variables)
    by_id = {f["id"]: f for f in doc["fields"]}
    assert by_id["password"]["value"] == NEW
    assert by_id["password"]["label"] == "Database password"
    assert OLD not in json.dumps(doc)


def test_roll_falls_back_to_the_label_when_no_field_has_the_id(tasks):
    item = _sample_item()
    item["fields"][0]["id"] = "abc123generated"
    variables, doc = _roll_doc(tasks, item)
    assert _gate_holds(tasks, variables)
    assert doc["fields"][0]["value"] == NEW


def test_roll_gate_refuses_an_item_with_no_rotated_field(tasks):
    item = _sample_item()
    item["fields"][0].update({"id": "abc123generated", "label": "something else"})
    variables, doc = _roll_doc(tasks, item)
    assert not _gate_holds(tasks, variables)
    assert NEW not in json.dumps(doc)


def test_roll_stamps_only_its_own_last_rotation_not_one_in_a_section(tasks):
    item = _sample_item()
    item["fields"].insert(
        1,
        {
            "id": "s1",
            "type": "STRING",
            "label": "last_rotation",
            "section": {"id": "upstream", "label": "Upstream"},
            "value": "1999-09-09",
        },
    )
    doc = _roll_doc(tasks, item)[1]
    stamps = [
        (f.get("section", {}).get("id"), f["value"])
        for f in doc["fields"]
        if f["label"] == "last_rotation"
    ]
    assert stamps == [("upstream", "1999-09-09"), (None, "2026-01-02")]


def test_roll_adds_its_own_last_rotation_when_only_a_sectioned_one_exists(tasks):
    item = _sample_item()
    for f in item["fields"]:
        if f["label"] == "last_rotation":
            f["section"] = {"id": "upstream", "label": "Upstream"}
            f["value"] = "1999-09-09"
    doc = _roll_doc(tasks, item)[1]
    stamps = [
        (f.get("section", {}).get("id"), f["value"])
        for f in doc["fields"]
        if f["label"] == "last_rotation"
    ]
    assert stamps == [("upstream", "1999-09-09"), (None, "2026-01-02")]


def test_roll_stamps_only_the_first_of_two_unsectioned_last_rotation_fields(tasks):
    item = _sample_item()
    item["fields"].append(
        {"id": "x9", "type": "STRING", "label": "last_rotation", "value": "1999-09-09"}
    )
    doc = _roll_doc(tasks, item)[1]
    values = [f["value"] for f in doc["fields"] if f["label"] == "last_rotation"]
    assert values == ["2026-01-02", "1999-09-09"]


def test_the_environment_check_catches_a_value_passed_in_env():
    # Near-miss for the harness: a command task (no shell) that hands op the value in its
    # environment has a clean argv and must still be caught.
    task = {
        "name": "env form",
        "ansible.builtin.command": {"argv": ["op", "item", "create", "-"]},
        "environment": {"OP_VALUE": "{{ _sm_new_value }}"},
    }
    assert NEW not in _process_args(task, _base_vars())
    assert NEW in json.dumps(_environment(task, _base_vars()), default=str)


def test_the_shell_expansion_model_catches_an_environment_passed_value():
    # Near-miss for the harness itself: the form this role used to have must be caught, or the
    # argv test above proves nothing about a shell task.
    task = {
        "name": "old form",
        "ansible.builtin.shell": 'op item edit x "password=${_SM_VAL}" </dev/null',
        "environment": {"_SM_VAL": "{{ _sm_new_value }}"},
    }
    assert NEW in _process_args(task, _base_vars())
