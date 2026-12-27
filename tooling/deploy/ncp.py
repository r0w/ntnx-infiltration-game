#!/usr/bin/env python3
"""Check, install and monitor the NCP game on a fresh, dedicated four-node HPoC."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from ncp_status import status
import sys
import time
import tarfile
import subprocess

from ncp_image import image_ref, inspect_archive, use_local_image
from ncp_prism import (APP, RUNBOOK, V3, Prism, Stop, address, check_inventory, exactly,
                       multipart, name_of, require, uid)

TOOLING = Path(__file__).resolve().parent.parent
# A blank suffix re-enables the default recipient domain. Prism's report
# schema limits the final label to five letters, so use the reserved .test.
REPORT_SUFFIX = "@example.test"
AD_CHECK = r"""
$ErrorActionPreference = 'Stop'
if ((Get-ADDomain).DNSRoot -ne '{domain}') {{ exit 3 }}
foreach ($name in 'TheBadGuy', 'TheProjectManager') {{
    if (Get-ADUser -Filter "SamAccountName -eq '$name'") {{ exit 4 }}
}}
'ready'
"""


def ad_identity(user):
    account, _, domain = user.partition("@")
    require(re.fullmatch(r"[A-Za-z0-9_.-]+", account) and
            re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", domain),
            "Use the AD administrator UPN.")
    return account, domain


def validate_ad(host, user, password):
    account, domain = ad_identity(user)
    import winrm
    try:
        session = winrm.Session("http://" + address(host) + ":5985/wsman",
                                auth=(domain.split(".")[0] + "\\" + account, password),
                                transport="ntlm", message_encryption="always",
                                operation_timeout_sec=25, read_timeout_sec=35)
        result = session.run_ps(AD_CHECK.format(domain=domain))
    except Exception as exc:
        raise Stop(f"AD preflight failed ({type(exc).__name__}). Check UPN, domain and WinRM.") from None
    require(result.status_code != 4, "An exercise account already exists in AD. Review the previous lab.")
    require(result.status_code == 0 and result.std_out.strip() == b"ready", "Could not verify the AD domain.")


def profile_of(resources):
    profile = exactly((p for p in resources["app_profile_list"] if p["name"] == "NCP"), "NCP profile")
    variables = {v["name"]: v for v in profile["variable_list"]}
    require(variables["GAME_PACK"]["value"] == "ntnx-infiltration", "Wrong game pack.")
    return profile


def load_plan(args):
    image_ref(args.image)
    require(re.fullmatch("[0-9a-f]{40}", args.revision), "Use the full game commit ID.")
    require(bool(args.planner) == bool(args.planner_user), "Specify both Planner fields or neither.")
    body = args.blueprint.read_bytes()
    bp = json.loads(body)
    resources = bp["spec"]["resources"]
    profile = profile_of(resources)
    packages = resources["package_definition_list"]
    tasks = {t["name"] for p in packages if p["name"] == "Game Content"
             for t in p["options"]["install_runbook"]["task_definition_list"]}
    require({"Remove 4th host on HPoC", "Add AD users", "Setup subnets", "Install Docker",
             "Run game container"} <= tasks, "Use the full NCP blueprint, compiled with PATCH=1.")
    require(not bp["metadata"].get("owner_reference") and not bp["metadata"].get("project_reference"),
            "Use the portable patched blueprint.")
    require(not any(p["type"] == "CUSTOM" for p in packages), "Unpatched blueprint.")
    image_id = None
    if args.archive:
        require(shutil.which("sshpass") and shutil.which("ssh"), "Install sshpass and OpenSSH first.")
        image_id = inspect_archive(args.archive, args.image, args.revision)
        use_local_image(resources, profile, args.image, image_id)
    settings = {"NIG_CENTRAL_URL": "", "NIG_CENTRAL_TOKEN": "", "GAME_EMAIL_REPORT": REPORT_SUFFIX,
                "GAME_OLD_PC": args.planner or "", "GAME_OLD_PC_USERNAME": args.planner_user or ""}
    for v in profile["variable_list"]:
        if v["name"] in settings:
            v["value"] = settings.pop(v["name"])
    require(not settings, "Review the new optional integrations in the NCP profile.")
    rb = json.loads(args.runbook.read_bytes())
    require(rb["spec"]["name"] == RUNBOOK and rb.get("contains_secrets") is False,
            "Use the clean prerequisites runbook in the game repository.")
    return bp, rb, {"source_sha256": hashlib.sha256(body).hexdigest(), "image_id": image_id,
                    "image": args.image, "revision": args.revision}


def launch_fields(resources, settings, guest_password):
    """Activate only NCP. Retain the username and unrelated credentials from the artifact."""
    profile = profile_of(resources)
    credential = exactly((c for c in resources["credential_definition_list"] if c["name"] == "NUTANIX"),
                         "guest login")
    require(credential.get("username") == "nutanix", "Unexpected guest user.")
    credential["secret"] = {"attrs": {"is_secret_modified": True}, "value": guest_password}
    matched = set()
    for v in profile["variable_list"]:
        if v["name"] in settings:
            matched.add(v["name"])
            v["value"] = settings[v["name"]]
            if v["type"] == "SECRET":
                v.setdefault("attrs", {})["is_secret_modified"] = True
    require(matched == settings.keys(), "The NCP launch variable contract changed.")


def launch_spec(entries, settings, guest_password, site):
    entry = exactly((e for e in entries if e["app_profile_reference"]["name"] == "NCP"), "NCP launch form")
    runtime = entry["runtime_editables"]
    for v in runtime.get("variable_list", []):
        if v["name"] in settings:
            v["value"] = {"value": settings[v["name"]]}
    for c in runtime.get("credential_list", []):
        if c["name"] == "NUTANIX":
            c.setdefault("value", {})["secret"] = {"attrs": {"is_secret_modified": True}, "value": guest_password}
    substrate = exactly((s for s in runtime.get("substrate_list", [])
                         if "resources" in s.get("value", {}).get("spec", {})), "new VM")
    spec = substrate["value"]["spec"]
    spec["cluster_reference"] = {"kind": "cluster", **site["cluster"]}
    spec["resources"]["nic_list"]["0"]["subnet_reference"] = {"kind": "subnet", **site["primary"]}
    return {"spec": {"app_name": APP, "app_description": "",
                     "app_profile_reference": entry["app_profile_reference"], "runtime_editables": runtime}}


class Receipt:
    """Reserve the state file before writes. A lost response must never cause a second launch."""

    def __init__(self, path, initial=None):
        self.path = path
        require(path.parent.is_dir() and path.parent.stat().st_mode & 0o077 == 0 and
                path.parent.stat().st_uid == os.getuid(), "Use a private operator directory (mode 700).")
        if initial:
            try:
                with path.open("x") as out:
                    os.fchmod(out.fileno(), 0o600)
                    json.dump(initial, out)
                    out.flush()
                    os.fsync(out.fileno())
            except FileExistsError:
                raise Stop("Receipt already exists. Use status and inspect the previous operation.") from None
        require(path.is_file() and not path.is_symlink() and path.stat().st_mode & 0o077 == 0,
                "Expected a private operator receipt.")
        self.values = json.loads(path.read_bytes())

    def record(self, **changes):
        self.values.update(changes)
        tmp = self.path.with_name(self.path.name + ".pending")
        with tmp.open("x") as out:
            os.fchmod(out.fileno(), 0o600)
            json.dump(self.values, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, self.path)


def install(pc, receipt, rb, bp, ad_settings, settings, guest):
    site = receipt.values["site"]
    project = site["project"]
    print("Importing the prerequisites runbook.", flush=True)
    created = pc.request(V3 + "runbooks/import_file", multipart(RUNBOOK, project, rb))
    runbook_id = uid(created["metadata"]["uuid"])
    receipt.record(runbook_id=runbook_id, phase="runbook imported")
    path = V3 + "runbooks/" + runbook_id
    variables = pc.request(path)["spec"]["resources"]["runbook"]["variable_list"]
    keys = [v["name"] for v in variables if v.get("editables", {}).get("value")]
    require(set(keys) == ad_settings.keys(), "Review the prerequisites variable contract.")
    args = [{"name": k, "value": ad_settings[k]} for k in keys]
    receipt.record(phase="runbook requested")
    run = pc.request(path + "/execute", {"spec": {"args": args}})
    runlog_id = uid(run["status"]["runlog_uuid"])
    receipt.record(phase="waiting for AD endpoint", runlog_id=runlog_id)
    for _ in range(60):
        result = pc.request(V3 + "runbooks/runlogs/" + runlog_id)["status"]["state"]
        if result == "SUCCESS":
            break
        require(result in {"WAITING", "QUEUED", "PENDING", "RUNNING", "EXECUTING"}, "Check the AD endpoint runlog.")
        time.sleep(5)
    else:
        raise Stop("Timed out waiting for the prerequisite runbook. Check Prism before continuing.")
    endpoint = exactly((r for r in pc.entries("endpoint") if name_of(r) == "AD"), "AD endpoint")
    require(endpoint["metadata"]["project_reference"]["uuid"] == project, "AD endpoint project mismatch.")
    receipt.record(phase="AD endpoint ready", endpoint_id=uid(endpoint["metadata"]["uuid"]))
    print("Importing NCP and selecting its launch form by name.", flush=True)
    created = pc.request("/api/calm/v3.0/blueprints/import_file", multipart(APP, project, bp))
    bp_id = uid(created["metadata"]["uuid"])
    receipt.record(phase="blueprint imported", blueprint_id=bp_id)
    path = V3 + "blueprints/" + bp_id
    fresh = pc.request(path)
    require(fresh["metadata"]["project_reference"]["uuid"] == project, "Blueprint project mismatch.")
    launch_fields(fresh["spec"]["resources"], settings, guest)
    response = pc.request(path, {k: fresh[k] for k in ("metadata", "spec", "api_version")}, "PUT")
    require(response["status"]["state"] == "ACTIVE", "Blueprint activation failed. Check Prism.")
    entries = pc.request(path + "/runtime_editables")["resources"]
    spec = launch_spec(entries, settings, guest, site)
    receipt.record(phase="launch requested")
    pc.request(path + "/simple_launch", spec)
    receipt.record(phase="launch accepted")
    print("Launch accepted. A separate status check is required.", flush=True)


def secret(prompt):
    require(sys.stdin.isatty(), "Use an interactive terminal for password prompts.")
    value = getpass.getpass(prompt + ": ")
    require(value, "A password was not supplied.")
    return value


def safe_macro(value):
    # These become literals in Calm escripts, shell heredocs and the Compose env file.
    require(re.fullmatch(r"[A-Za-z0-9!%_+,./:=@^-]{1,180}", value), "Input contains unsupported Calm macro characters.")
    return value


def provision(args, password=secret):
    bp, rb, source = load_plan(args)
    host = address(args.pc)
    require(address(args.ad) != host, "AD and Prism must be distinct hosts.")
    safe_macro(args.user)
    ad_identity(args.ad_user)
    safe_macro(args.project)
    if args.planner:
        address(args.planner)
        safe_macro(args.planner_user)
        require(args.planner not in (host, args.ad), "Specify the separate training Planner.")
    if args.command == "launch":
        require(args.confirm_hpoc == host, "To prepare the dedicated HPoC, confirm its Prism IP.")
        require(not args.state.exists(), "State already exists. Inspect the previous run with status.")
    pc_password = safe_macro(password("Prism password"))
    ad_password = safe_macro(password("AD password"))
    pc = Prism(host, args.user, pc_password, args.pin)
    site = check_inventory(pc, args.project)
    validate_ad(args.ad, args.ad_user, ad_password)
    print(f"Preflight passed for {site['cluster']['name']}. Four hosts, {site['vm_count']} existing VMs.")
    print(f"Profile NCP, mode {args.mode}, project {args.project}, VM network {site['primary']['name']}.")
    print(f"Build {args.revision}, blueprint SHA-256 {source['source_sha256']}.")
    print("The full installer removes host -4, configures networks, AD, users, policies and exercise VMs.")
    if args.command == "check":
        print("Read-only checks complete. No launch submitted.")
        return
    guest = safe_macro(password("Dedicated VM password"))
    require(guest not in (pc_password, ad_password) and re.fullmatch("[A-Za-z][A-Za-z0-9_-]{19,79}", guest),
            "Use a separate 20-80 character guest password starting with a letter (letters, digits, - and _).")
    repo, tag = image_ref(args.image)
    settings = {
        "IMAGE_TAG": tag, "IMAGE_REPO": repo, "PC_IP": host, "PC_USERNAME": args.user,
        "PC_PASSWORD": pc_password, "CLUSTER_PROFILE": "hpoc", "MODE": args.mode, "GAME_SECONDARY_NETWORK": "secondary",
        "GAME_OLD_PC": args.planner or "", "GAME_OLD_PC_USERNAME": args.planner_user or "",
        "NIG_CENTRAL_URL": "", "NIG_CENTRAL_TOKEN": "", "GAME_EMAIL_REPORT": REPORT_SUFFIX,
    }
    if args.planner:
        planner_password = safe_macro(password("Read-only training Planner password (visible to participants)"))
        require(planner_password not in (pc_password, ad_password, guest), "Planner needs separate credentials.")
        settings["GAME_OLD_PC_PASSWORD"] = planner_password
    prereqs = {"PC_IP": host, "PC_USER": args.user, "PC_PASSWORD": pc_password, "PROJECT_NAME": args.project,
               "AD_IP": args.ad, "AD_USER": args.ad_user, "AD_PASSWORD": ad_password}
    receipt = Receipt(args.state, {"host": host, "pin": args.pin, "mode": args.mode, "site": site, **source,
                                   "phase": "reserved"})
    install(pc, receipt, rb, bp, prereqs, settings, guest)


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    for command in ("check", "launch", "status", "preload", "verify"):
        p = commands.add_parser(command)
        p.add_argument("--pc", required=True, help="Prism Central IP, HTTPS on 9440")
        p.add_argument("--user", default="admin")
        p.add_argument("--pin", help="Independently verified SHA-256 of a private lab's HTTPS leaf certificate")
        if command != "check":
            p.add_argument("--state", type=Path, required=True, help="Private operator receipt")
        if command in ("check", "launch", "preload"):
            p.add_argument("--archive", type=Path, required=command == "preload",
                           help="Local linux/amd64 docker save archive")
        if command in ("check", "launch"):
            p.add_argument("--project", required=True)
            p.add_argument("--ad", required=True)
            p.add_argument("--ad-user", required=True, help="Lab UPN")
            p.add_argument("--mode", required=True, choices=("test", "live"))
            p.add_argument("--image", required=True, help="registry/repository:version")
            p.add_argument("--revision", required=True, help="Full Git commit in the image")
            p.add_argument("--planner")
            p.add_argument("--planner-user")
            p.add_argument("--blueprint", type=Path, default=TOOLING / "blueprint/blueprint.patched.json")
            p.add_argument("--runbook", type=Path, default=TOOLING / "runbook_prerequisites.json")
        if command in ("status", "preload"):
            p.add_argument("--wait", action="store_true", help="Watch for up to 90 minutes")
        if command == "verify":
            p.add_argument("--game-pin", help="SHA-256 of the verified game HTTPS leaf certificate")
        if command == "launch":
            p.add_argument("--confirm-hpoc", required=True, help="Repeat the dedicated PC IP after review")
    return root


def main(argv=None, password=secret):
    os.umask(0o077)
    args = parser().parse_args(argv)
    if args.command in ("check", "launch"):
        provision(args, password)
    else:
        status(args, password, Receipt(args.state))


if __name__ == "__main__":
    try:
        main()
    except Stop as exc:
        sys.exit(str(exc))
    except (KeyError, TypeError, ValueError, OSError, IndexError, tarfile.TarError,
            subprocess.SubprocessError, ImportError) as exc:
        sys.exit(f"Unexpected input or service response ({type(exc).__name__}). Inspect Prism before retrying.")
