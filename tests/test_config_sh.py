"""infra/config.sh with a stub gcloud: the account is optional, the project is not."""
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


def source(tmp_path, **env):
    stub = tmp_path / "gcloud"
    stub.write_text('#!/bin/sh\necho "$*" >> "$STUB_LOG"\necho 1\n')
    stub.chmod(0o755)
    base = {k: v for k, v in os.environ.items() if k not in ("PROJECT_ID", "MEDSENSE_ACCOUNT", "CLOUDSDK_CORE_ACCOUNT")}
    r = subprocess.run(["bash", "-c", '. infra/config.sh && echo "account=${CLOUDSDK_CORE_ACCOUNT-unset}"'], cwd=ROOT,
                       env=base | {"PATH": f"{tmp_path}:{os.environ['PATH']}", "STUB_LOG": str(tmp_path / "log")} | env,
                       capture_output=True, text=True)
    return r, (tmp_path / "log").read_text() if (tmp_path / "log").exists() else ""


@pytest.mark.parametrize("account,want", [({}, "account=unset"), ({"MEDSENSE_ACCOUNT": "acct"}, "account=acct")])
def test_account_is_optional(tmp_path, account, want):
    r, calls = source(tmp_path, PROJECT_ID="p", **account)
    assert r.returncode == 0 and r.stdout.strip().endswith(want)  # unset: gcloud's active account
    assert "projects describe p " in calls


def test_the_forbidden_project_is_refused(tmp_path):
    r, calls = source(tmp_path, PROJECT_ID="tikthrough")
    assert r.returncode == 1 and "tikthrough" in r.stderr and calls == ""


def test_project_is_required(tmp_path):
    r, calls = source(tmp_path, MEDSENSE_ACCOUNT="acct")
    assert r.returncode == 1 and "Set PROJECT_ID" in r.stderr and calls == ""
