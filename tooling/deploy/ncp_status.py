"""Inspect only the guest linked to this launch and test its served game."""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import socket
import ssl
import time

from ncp_image import push_archive
from ncp_prism import APP, V3, Prism, Stop, address, exactly, name_of, require, uid


class AwaitingRegistration(Stop):
    """The application list is complete, but an accepted launch has not appeared yet."""


INSTALLING = {"provisioning", "installing", "pending", "executing", "deploying", "starting"}
FAILED = {"FAILED", "FAILURE", "ABORTED", "ERROR", "TIMED_OUT", "CANCELED", "CANCELLED"}


def application(pc, record):
    bp = uid(record.get("blueprint_id"))
    matches = [row for row in pc.entries("app") if name_of(row) == APP]
    if not matches and not record.get("app_id") and record["phase"] in ("launch requested", "launch accepted"):
        raise AwaitingRegistration("Launch is not yet visible. Check Self-Service before retrying status.")
    app = exactly(matches, "game application")
    app_id = uid(app["metadata"]["uuid"])
    require(record.get("app_id", app_id) == app_id, "The application was replaced.")
    full = pc.request(V3 + "apps/" + app_id)
    res = full["status"]["resources"]
    require(full["metadata"]["uuid"] == app_id and name_of(full) == APP and
            full["metadata"]["project_reference"]["uuid"] == record["site"]["project"] and
            res["app_blueprint_reference"]["uuid"] == bp and
            res["app_profile_config_reference"]["name"] == "NCP", "Application ownership mismatch.")
    values = {v["name"]: v.get("value") for v in res["variable_list"]}
    require(values["GAME_PACK"] == "ntnx-infiltration" and values["CLUSTER_PROFILE"] == "hpoc"
            and values["MODE"] == record["mode"] and values["PC_IP"] == pc.host and
            values["IMAGE_REPO"] + ":" + values["IMAGE_TAG"] == record["image"] and
            not values.get("NIG_CENTRAL_URL"), "The application settings differ from this launch.")
    return full


def activities(pc, app_id):
    path = V3 + "apps/" + uid(app_id) + "/app_runlogs/list"
    rows = pc.request(path, {"length": 200, "filter": "application_reference==" + app_id})["entities"]
    actions = [row for row in rows if row["status"]["type"] == "action_runlog"]
    if not actions:
        return {}
    latest = max(actions, key=lambda a: int(a["metadata"]["creation_time"]))
    root = uid(latest["metadata"]["uuid"])
    tasks = pc.request(path, {"length": 200, "filter": "root_reference==" + root})["entities"]
    result = {}
    for task in sorted(tasks, key=lambda x: int(x["metadata"]["creation_time"])):
        status = task["status"]
        label = (status.get("task_reference") or {}).get("name") or ""
        if re.fullmatch(r"[A-Za-z][a-zA-Z0-9 /_.()-]{0,75}", label) and not label.startswith("SYS_GEN"):
            result[label] = status["state"]
    return result


def guest_vm(pc, record, app):
    site = record["site"]
    deployments = app["status"]["resources"]["deployment_list"]
    substrate = exactly((d["substrate_configuration"] for d in deployments
                         if d["type"] == "GREENFIELD"), "NCP VM deployment")
    guest = exactly(substrate["element_list"], "NCP VM element")
    require(guest.get("instance_id") and guest.get("address"), "VM identity or address is pending.")
    vm_id = uid(guest["instance_id"])
    require(record.get("vm_id", vm_id) == vm_id, "The game VM was replaced.")
    vm = pc.request(V3 + "vms/" + vm_id)
    meta = vm["metadata"]
    data = vm["status"]
    require(uid(meta["uuid"]) == vm_id and meta["project_reference"]["uuid"] == site["project"]
            and meta["categories"]["CalmApplication"] == APP
            and data["cluster_reference"]["uuid"] == site["cluster"]["uuid"]
            and name_of(vm).startswith("ntnx-infiltration-")
            and data["resources"]["power_state"] == "ON", "Unexpected VM or power state.")
    nic = exactly(data["resources"]["nic_list"], "VM network adapter")
    ip = address(guest["address"])
    require(nic["subnet_reference"]["uuid"] == site["primary"]["uuid"]
            and ip in [endpoint.get("ip") for endpoint in nic["ip_endpoint_list"]] and ip != pc.host,
            "The VM address or network differs between Self-Service and AHV.")
    return vm_id, ip


def check_build(health, pack, version, record):
    require(health["pack"] == pack["id"] == "ntnx-infiltration" and health["status"] == "ok"
            and health["mode"] == pack["mode"] == record["mode"] in ("test", "live")
            and health["transport"] == "live"
            and health["clusterProfile"] == pack["clusterProfile"] == "hpoc", "Wrong game, transport or profile.")
    require(version.get("gitSha") == record["revision"], "The served build differs from the requested revision.")
    require(health["stages"] == len(pack["stages"]) == 39, "Review the NCP catalog for this build.")
    require({"en", "fr"} <= set(pack["supportedLocales"]), "The required languages are unavailable.")


def verify_https(ip, record, pin):
    host = f"game.{address(ip)}.sslip.io"
    require(set(socket.gethostbyname_ex(host)[2]) == {ip}, "Game DNS does not resolve to this VM.")
    context = ssl.create_default_context()
    if pin:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    results = []
    for path in ("health", "pack", "version"):
        con = http.client.HTTPSConnection(host, timeout=12, context=context)
        try:
            con.connect()
            require(con.sock.getpeername()[0] == ip, "The game DNS destination changed.")
            if pin:
                require(hashlib.sha256(con.sock.getpeercert(True)).hexdigest() == pin,
                        "Unexpected game TLS certificate.")
            con.request("GET", "/api/" + path)
            response = con.getresponse()
            require(response.status == 200, f"HTTPS /api/{path} failed ({response.status}).")
            results.append(json.loads(response.read(2 << 20)))
        finally:
            con.close()
    check_build(*results, record)
    print(f"Verified https://{host}/ serving NCP {record['revision']} in {record['mode']} mode.")
    print("39 catalog stages. Check effective availability and run a separate player test.")


def status(args, password, receipt):
    record = receipt.values
    require(address(args.pc) == record["host"] and args.pin == record["pin"],
            "This receipt belongs to a different cluster or certificate.")
    print("Last recorded step:", record["phase"])
    pc = Prism(args.pc, args.user, password("Prism password"), args.pin)
    if not record.get("blueprint_id"):
        if record.get("runlog_id"):
            log = pc.request(V3 + "runbooks/runlogs/" + uid(record["runlog_id"]))
            print("Prerequisite runbook:", log["status"]["state"])
        raise Stop("Incomplete preparation. Review the recorded objects in Self-Service.")
    upload = args.command == "preload"
    if upload:
        require(record["image_id"] and not record.get("uploaded") and record.get("phase") != "verified", "No outstanding archive upload.")
        guest = password("Dedicated VM password")
    last = {}
    started = time.monotonic()
    wait = getattr(args, "wait", False)
    while True:
        try:
            app = application(pc, record)
        except AwaitingRegistration:
            if not wait or time.monotonic() - started >= 5 * 60:
                raise
            if not last:
                print("Waiting for Self-Service to list this launch.", flush=True)
                last = {"state": "registering"}
            time.sleep(10)
            continue
        app_id = uid(app["metadata"]["uuid"])
        require(record.get("app_id", app_id) == app_id, "The application was replaced.")
        if upload and "app_id" not in record:
            receipt.record(app_id=app_id)
        else:
            # A status reader can run alongside the uploader without writing the shared file.
            record = {**record, "app_id": app_id}
        app_state = app["status"]["state"]
        if last.get("state") != app_state:
            print(f"NCP application {app_id} is {app_state}.", flush=True)
        tasks = activities(pc, app_id)
        for name, result in tasks.items():
            if result not in ("PENDING", "WAITING") and last.get(name) != result:
                print(f"  {result}  {name}", flush=True)
        last = {**tasks, "state": app_state}
        if upload or wait:
            require(app_state in INSTALLING or (app_state == "running" and not upload),
                    "Application is no longer installing. Review its tasks in Prism.")
            require(not any(state.upper() in FAILED for state in tasks.values()),
                    "A Self-Service task failed. Inspect the current run before resuming.")
        ready = tasks.get("Install Docker") == "SUCCESS" if upload else app_state == "running"
        if ready or not wait:
            break
        require(time.monotonic() - started < 90 * 60, "Wait expired. The installation may still be running.")
        time.sleep(25)
    if args.command == "status" and app_state != "running":
        return
    vm_id, ip = guest_vm(pc, record, app)
    print(f"Verified game VM on the primary network at {ip}.", flush=True)
    if upload:
        require(ready and app_state != "running", "Wait for Install Docker to succeed on the new guest.")
        fresh = application(pc, record)
        require(uid(fresh["metadata"]["uuid"]) == app_id and fresh["status"]["state"] in INSTALLING,
                "Application changed before upload.")
        require(guest_vm(pc, record, fresh) == (vm_id, ip), "VM changed before upload.")
        receipt.record(vm_id=vm_id, app_id=app_id, phase="upload started")
        known_hosts = args.state.with_name(args.state.name + ".hosts")
        push_archive(ip, known_hosts, guest, args.archive, record["image"], record["image_id"], record["revision"])
        receipt.record(phase="image verified", uploaded=True)
        print("The guest has the expected image ID. Check the remaining install tasks.")
    elif args.command == "verify":
        require(app_state == "running", "Application is not running.")
        verify_https(ip, record, args.game_pin)
        receipt.record(phase="verified", vm_id=vm_id, app_id=app_id, verified_ip=ip)
