#!/usr/bin/env python3
"""Compile the full game blueprint against an isolated, offline Calm configuration."""

import hashlib
from importlib.metadata import version
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

SOURCE = Path(__file__).resolve().parent.parent / "blueprint"
PLACEHOLDERS = (
    "BP_CRED_NUTANIX_PASSWORD",
    "Profile_Default_variable_PC_PASSWORD",
    "Profile_Default_variable_ADMIN_PASSWORD",
    "Profile_Default_variable_GAME_PROD_PASSWORD",
    "Profile_Default_variable_GAME_OLD_PC_PASSWORD",
    "Profile_Default_variable_GIT_TOKEN",
)
# Same local, non-routable seed as the release workflow.
CONFIG = """[SERVER]
pc_ip = 127.0.0.1
pc_port = 9440
pc_username = admin
pc_password = stub
api_key_location = -

[NCM_SERVER]
ncm_enabled = False
host = None
port = None

[NC_SERVER]
enabled = False
host = None
username = admin
password = stub

[PROJECT]
name = production

[LOG]
level = INFO

[POLICY]
policy_status = False

[APPROVAL_POLICY]
approval_policy_status = True

[STRATOS]
stratos_status = False

[CLOUD_PROVIDERS]
cp_status = True

[CONNECTION]
retries_enabled = True
connection_timeout = 5
read_timeout = 30

[CATEGORIES]
"""


def seed(home):
    root = home / ".calm"
    private = root / ".local"
    private.mkdir(mode=0o700, parents=True)
    (root / "config.ini").write_text(CONFIG)
    (root / "init.ini").write_text(
        f"[CONFIG]\nlocation = {root}/config.ini\n\n[DB]\nlocation = {root}/dsl.db\n\n"
        f"[LOCAL_DIR]\nlocation = {private}\n"
    )
    for name in PLACEHOLDERS:
        (private / name).touch(mode=0o600)


def build():
    env_dir = Path(sys.prefix)
    if (sys.prefix == sys.base_prefix or not (env_dir / "bin/calm").is_file()
            or version("ntnx-ncm-dsl") != "4.2.1"):
        sys.exit("Run with the build virtual environment described in tooling/deploy/README.md.")
    with TemporaryDirectory(prefix="ncp-build-") as folder:
        home = Path(folder)
        seed(home)
        env = {"HOME": folder, "PATH": f"{env_dir}/bin:{os.environ['PATH']}", "CALM_VENV": str(env_dir),
               "PATCH": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
        subprocess.run([sys.executable, "seed_ci_cache.py"], cwd=SOURCE, env=env, check=True)
        if not (home / ".calm/dsl.db").is_file():
            sys.exit("Calm did not create its isolated cache.")
        subprocess.run(["bash", "compile.sh", "blueprint.py"], cwd=SOURCE, env=env, check=True)
    output = SOURCE / "blueprint.patched.json"
    print("Compiled", output.name, "SHA-256", hashlib.sha256(output.read_bytes()).hexdigest())


if __name__ == "__main__":
    os.umask(0o077)
    build()
