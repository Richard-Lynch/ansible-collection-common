from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]


def _run_ensure(tmp_path: Path, op_script: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_file = tmp_path / "op_calls.log"
    op_path = bin_dir / "op"
    op_path.write_text(
        f"#!{sys.executable}\n"
        f"import os, sys\n"
        f"with open({str(log_file)!r}, 'a', encoding='utf-8') as f:\n"
        f"    f.write(' '.join(sys.argv[1:]) + '\\n')\n"
        + op_script,
        encoding="utf-8",
    )
    op_path.chmod(op_path.stat().st_mode | stat.S_IEXEC)

    playbook = tmp_path / "play.yml"
    playbook.write_text(
        f"""---
- hosts: localhost
  connection: local
  gather_facts: false
  roles:
    - role: {REPO_ROOT / "roles" / "secrets_manager"}
      vars:
        secrets_manager_action: ensure
        secrets_manager_title: my-secret
        secrets_manager_vault: TestVault
        secrets_manager_allowed_vaults:
          - TestVault
        secrets_manager_field: password
        secrets_manager_value: s3cr3t-test-val
""",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    env["ANSIBLE_LOCALHOST_WARNING"] = "False"
    env["ANSIBLE_INVENTORY_UNPARSED_WARNING"] = "False"
    ansible_pb = str(Path(sys.executable).parent / "ansible-playbook")
    proc = subprocess.run(
        [ansible_pb, str(playbook)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    calls = log_file.read_text(encoding="utf-8").splitlines() if log_file.exists() else []
    return proc, calls


def test_ensure_creates_item_only_when_not_found(tmp_path: Path) -> None:
    op_script = r"""
args = sys.argv[1:]
if args[:2] == ['item', 'get']:
    sys.stderr.write('[ERROR] 2026/12/20 "my-secret" isn\'t an item in the "TestVault" vault\n')
    sys.exit(1)
if args[:2] == ['item', 'create']:
    print('{"id": "new-123", "title": "my-secret"}')
    sys.exit(0)
sys.exit(0)
"""
    proc, calls = _run_ensure(tmp_path, op_script)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    create_calls = [c for c in calls if c.startswith("item create")]
    assert len(create_calls) == 1


def test_ensure_fails_without_creating_when_existing_item_lacks_field(tmp_path: Path) -> None:
    op_script = r"""
args = sys.argv[1:]
if args[:2] == ['item', 'get'] and '--fields' not in args:
    print('{"id": "existing-1", "title": "my-secret"}')
    sys.exit(0)
if args[:2] == ['item', 'get'] and '--fields' in args:
    sys.stderr.write('[ERROR] field "password" not found on item "my-secret"\n')
    sys.exit(1)
sys.exit(0)
"""
    proc, calls = _run_ensure(tmp_path, op_script)
    assert proc.returncode != 0
    assert "my-secret" in proc.stdout
    assert "password" in proc.stdout
    assert not any(c.startswith("item create") for c in calls)


def test_ensure_fails_without_creating_on_duplicate_titles(tmp_path: Path) -> None:
    op_script = r"""
args = sys.argv[1:]
if args[:2] == ['item', 'get']:
    sys.stderr.write('[ERROR] More than one item matches "my-secret" in vault "TestVault": id1, id2\n')
    sys.exit(1)
sys.exit(0)
"""
    proc, calls = _run_ensure(tmp_path, op_script)
    assert proc.returncode != 0
    assert "ambiguous" in proc.stdout.lower()
    assert "id1, id2" in proc.stdout
    assert not any(c.startswith("item create") for c in calls)


def test_ensure_fails_without_creating_on_auth_error(tmp_path: Path) -> None:
    op_script = r"""
args = sys.argv[1:]
if args[:2] == ['item', 'get']:
    sys.stderr.write('[ERROR] 401 unauthorized: service account token expired\n')
    sys.exit(1)
sys.exit(0)
"""
    proc, calls = _run_ensure(tmp_path, op_script)
    assert proc.returncode != 0
    assert "service account token expired" in proc.stdout
    assert "s3cr3t-test-val" not in proc.stdout
    assert not any(c.startswith("item create") for c in calls)
