"""Minimal Prism client and readiness checks for a dedicated NCP training lab."""

from __future__ import annotations

import base64
import hashlib
import http.client
import ipaddress
import json
import re
import secrets
import ssl
import uuid

V3 = "/api/nutanix/v3/"
CLUSTERS = "/api/clustermgmt/v4.0/config/clusters"
PRODUCT = "/api/prism/v4.2/resource-manager/products/prismops"
APP = "ntnx-infiltration-game"
RUNBOOK = "EG-Prereguisites"  # Name in the exported prerequisites runbook.


class Stop(RuntimeError):
    """A public diagnostic, never a raw Prism response or credential."""


def require(condition, message):
    if not condition:
        raise Stop(message)


def exactly(entries, description):
    matches = list(entries)
    require(len(matches) == 1, f"Expected exactly one {description}, found {len(matches)}.")
    return matches[0]


def uid(value):
    try:
        result = str(uuid.UUID(value))
    except (TypeError, ValueError, AttributeError):
        raise Stop("Missing or invalid Prism object ID.") from None
    require(result == value, "Unexpected Prism object ID.")
    return result


def address(value):
    try:
        ip = ipaddress.IPv4Address(value)
    except ValueError:
        raise Stop("Use an IPv4 address for the dedicated lab.") from None
    require(ip.is_private and not (ip.is_loopback or ip.is_link_local or ip.is_reserved
                                   or ip.is_multicast or ip.is_unspecified), "Expected a private lab address.")
    return str(ip)


def multipart(name, project, file):
    boundary = secrets.token_hex(24)
    parts = [
        f'Content-Disposition: form-data; name="name"\r\n\r\n{name}'.encode(),
        f'Content-Disposition: form-data; name="project_uuid"\r\n\r\n{uid(project)}'.encode(),
        b'Content-Disposition: form-data; name="file"; filename="artifact.json"\r\n'
        b'Content-Type: application/json\r\n\r\n' + json.dumps(file).encode(),
    ]
    marker = b"--" + boundary.encode()
    return (b"".join(marker + b"\r\n" + part + b"\r\n" for part in parts) + marker + b"--\r\n",
            f"multipart/form-data; boundary={boundary}")


class Prism:
    """One verified HTTPS origin. Mutations are never followed or retried."""

    def __init__(self, host, username, password, pin=None):
        self.host = address(host)
        self.auth = "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()
        self.pin = pin
        if pin:
            require(re.fullmatch("[0-9a-f]{64}", pin), "Use a lowercase SHA-256 certificate fingerprint.")

    def request(self, path, data=None, method=None):
        require(path.startswith("/api/") and ".." not in path, "Invalid Prism route.")
        method = method or ("GET" if data is None else "POST")
        context = ssl.create_default_context()
        if self.pin:
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE  # Compare the exact certificate before sending credentials.
        client = http.client.HTTPSConnection(self.host, 9440, timeout=75, context=context)
        try:
            client.connect()
            if self.pin:
                digest = hashlib.sha256(client.sock.getpeercert(binary_form=True)).hexdigest()
                require(digest == self.pin, "Prism certificate changed. Verify it before continuing.")
            body, ctype = data if isinstance(data, tuple) else (
                None if data is None else json.dumps(data).encode(), "application/json")
            client.request(method, path, body, {
                "Content-Type": ctype, "Accept": "application/json", "Authorization": self.auth,
            })
            response = client.getresponse()
            if not 200 <= response.status < 300:
                raise Stop(f"{method} {path} returned HTTP {response.status}. Review the task in Prism.")
            return json.loads(response.read(32 << 20))
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise Stop(f"{method} {path} failed ({type(exc).__name__}). Check Prism before retrying.") from None
        finally:
            client.close()

    def entries(self, kind):
        page = self.request(V3 + kind + "s/list", {"kind": kind, "length": 100, "offset": 0})
        rows = page["entities"]
        total = page["metadata"].get("total_matches")
        require(isinstance(rows, list) and len(rows) < 100 and (total is None or int(total) == len(rows)),
                f"Incomplete {kind} inventory. Review it manually.")
        return rows


def name_of(row):
    return ((row.get("status") or {}).get("name") or (row.get("spec") or {}).get("name")
            or (row.get("metadata") or {}).get("name") or "")


def cluster(pc):
    items = pc.request(CLUSTERS)["data"]
    chosen = exactly((x for x in items if "AOS" in x["config"]["clusterFunction"]), "AOS cluster")
    return {"name": chosen["name"], "uuid": uid(chosen["extId"])}


def check_inventory(pc, project):
    aos = cluster(pc)
    hosts = pc.request(f"{CLUSTERS}/{aos['uuid']}/hosts")["data"]
    require(len(hosts) == 4 and all(h.get("nodeStatus") == "NORMAL" and
                                    h.get("maintenanceState") == "normal" for h in hosts),
            "This workflow requires four healthy hosts outside maintenance.")
    exactly((h for h in hosts if h.get("hostName", "").endswith("-4")), "fourth host ending in -4")
    projects = pc.entries("project")
    selected = exactly((p for p in projects if name_of(p) == project), "matching project")
    require(selected["status"]["state"] == "COMPLETE", "Project is not ready.")
    project_id = uid(selected["metadata"]["uuid"])
    resources = pc.request(V3 + "projects_internal/" + project_id)["spec"]["project_detail"]["resources"]
    require(resources.get("account_reference_list"), "Project has no account.")
    networks = pc.entries("subnet")

    def subnet(label):
        return exactly((n for n in networks if name_of(n) in (label, label + "-" + aos["name"])
                        and n["status"].get("state") == "COMPLETE"), f"ready {label} subnet")

    primary = subnet("primary")
    secondary = subnet("secondary")
    primary_id = uid(primary["metadata"]["uuid"])
    require(any(s.get("uuid") == primary_id for s in resources.get("subnet_reference_list", [])),
            "Project does not allow the primary network.")
    for kind, occupied in (
            ("project", {"production"}), ("runbook", {RUNBOOK}), ("endpoint", {"AD", "jumphost"}),
            ("blueprint", {APP, "CloneProd", "BlankVM-source"}), ("app", {APP})):
        rows = projects if kind == "project" else pc.entries(kind)
        require(not any(name_of(row).casefold() in {name.casefold() for name in occupied} for row in rows),
                f"Existing game {kind} found. Review it in Prism. Nothing will be replaced.")
    vms = pc.entries("vm")
    require(not any(name_of(v).casefold().startswith(("ntnx-infiltration-", "prod", "prd-", "beta-ransom-")) for v in vms),
            "Existing training VM found. Use a fresh dedicated lab.")
    flow = pc.request(V3 + "services/microseg/status")
    require(flow.get("service_enablement_status") == "ENABLED" and not flow.get("is_trial_period_expired"), "Enable Flow Network Security first.")
    require(pc.request(PRODUCT)["data"].get("isEnabled") is True,
            "Enable Intelligent Operations in Prism Settings and wait for activation.")
    return {"cluster": aos, "project": project_id, "primary": {"uuid": primary_id, "name": name_of(primary)},
            "secondary": name_of(secondary), "vm_count": len(vms)}
