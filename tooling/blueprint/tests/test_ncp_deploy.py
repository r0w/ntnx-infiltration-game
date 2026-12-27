"""NCP launcher contracts. These tests never contact a lab."""

from __future__ import annotations

from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from types import SimpleNamespace
from uuid import uuid4

import pytest

TOOLS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TOOLS / "deploy"))
try:
    import ncp
    import ncp_image
    import ncp_prism
    import ncp_status
finally:
    sys.path.pop(0)

Stop = ncp_prism.Stop
REF = "registry.example.org/training/app:1.0.0"
SHA = "a" * 40
PC = "192.0.2.10"
VM = "192.0.2.12"
OPTIONS = ["--pc", PC, "--ad", "192.0.2.11", "--ad-user", "admin@lab.invalid",
           "--project", "demo", "--mode", "test", "--image", REF, "--revision", SHA]


def args(*extra):
    return ncp.parser().parse_args(["check", *OPTIONS, *extra])


def source():
    if not args().blueprint.exists():
        pytest.skip("Run tooling/deploy/build.py first")
    return json.loads(args().blueprint.read_bytes())


def archive(tmp_path, revision=SHA, machine="amd64", tag=REF):
    path = tmp_path / "game.tar"
    with tarfile.open(path, "w") as tf:
        for name, data in [
            ("manifest.json", [{"Config": "config.json", "RepoTags": [tag], "Layers": ["layer.tar"]}]),
            ("config.json", {"architecture": machine, "os": "linux",
                             "config": {"Labels": {"org.opencontainers.image.revision": revision}}}),
            ("layer.tar", {}),
        ]:
            blob = json.dumps(data).encode()
            member = tarfile.TarInfo(name)
            member.size = len(blob)
            tf.addfile(member, BytesIO(blob))
    return path


def test_exact_profile_and_offline_image_isolation(tmp_path, monkeypatch):
    monkeypatch.setattr(ncp.shutil, "which", lambda name: name)
    original = source()["spec"]["resources"]
    plan, _, state = ncp.load_plan(args("--archive", str(archive(tmp_path))))
    r = plan["spec"]["resources"]
    assert state["image_id"].startswith("sha256:")
    for key, name in [("app_profile_list", "NCP"), ("package_definition_list", "Game Content")]:
        before, after = original[key], r[key]
        assert [v for v in before if v["name"] != name] == [v for v in after if v["name"] != name]
    assert json.dumps(r).count("--pull never") == 2
    assert json.dumps(r).count("docker compose pull https") == 2
    assert json.dumps(r).count("check_game_image()") == 2
    assert json.dumps(r).count("docker compose config --images") == 2
    assert ncp.profile_of(r)["name"] == "NCP"
    assert source()["spec"]["resources"] == original


@pytest.mark.parametrize("store", [
    "classic", "containerd", "wrong-image", "wrong-tag", "replaced", "extra-tag",
    "other-config", "extra-manifest", "malformed", "save-error", "inspect-error"
])
def test_guest_image_check(tmp_path, store):
    """Exercise the actual guest pipeline with an isolated Docker stand-in."""
    path = archive(tmp_path)
    expected = ncp_image.inspect_archive(path, REF, SHA)
    config = "blobs/sha256/" + expected.split(":")[1]
    with tarfile.open(path) as source_tar:
        data = source_tar.extractfile("config.json").read()
    tag = "registry.example.org/other:1" if store == "wrong-tag" else REF
    manifest = [{"Config": config, "RepoTags": [tag], "Layers": ["layer.tar"]}]
    if store == "extra-tag":
        manifest[0]["RepoTags"].append("registry.example.org/other:1")
    if store == "other-config":
        manifest[0]["Config"] = "other.json"
    if store == "extra-manifest":
        manifest.append(manifest[0])
    with tarfile.open(path, "w") as tf:
        for name, payload in (
            (config, data + (b" " if store == "wrong-image" else b"")),
            ("other.json", b"{}"),
            ("layer.tar", b"0" * (4 << 20)),
            ("manifest.json", b"{}" if store == "malformed" else json.dumps(manifest).encode()),
        ):
            member = tarfile.TarInfo(name)
            member.size = len(payload)
            tf.addfile(member, BytesIO(payload))
    shell = """
set -euo pipefail
sudo() {
    [[ "$1 $2 $3" = "-n docker image" ]] || exit 42
    if [[ "$4" = inspect ]]; then
        [[ "$7" = "$TAG" ]] || exit 42
        [[ "$STORE" != inspect-error ]] || return 1
        if [[ "$STORE" = classic ]]; then
            echo "$EXPECTED"
        elif [[ "$STORE" = replaced && -e exported ]]; then
            echo "sha256:changed"
        else
            echo "sha256:manifest"
        fi
    else
        [[ "$4" = save && "$5" = "$TAG" ]] || exit 42
        touch exported
        cat game.tar
        [[ "$STORE" != save-error ]]
    fi
}
""" + ncp_image.guest_image_check(REF, expected) + "\ncheck_game_image"
    result = subprocess.run(["bash", "-c", shell], cwd=tmp_path,
                            env={"PATH": os.environ["PATH"], "TAG": REF, "STORE": store, "EXPECTED": expected},
                            capture_output=True, timeout=15)
    assert (result.returncode == 0) == (store in ("classic", "containerd")), result.stderr
    assert (tmp_path / "exported").exists() == (store not in ("classic", "inspect-error"))


def test_public_import_preserves_pull_and_disconnects_optional_endpoints():
    original = source()["spec"]["resources"]
    plan, rb, state = ncp.load_plan(args())
    r = plan["spec"]["resources"]
    assert rb["spec"]["name"] == ncp.RUNBOOK
    assert state["image_id"] is None
    assert r["package_definition_list"] == original["package_definition_list"]
    profile = ncp.profile_of(r)
    values = {v["name"]: v.get("value") for v in profile["variable_list"]}
    assert values["GAME_PACK"] == "ntnx-infiltration"
    assert not any(values[k] for k in ("GAME_OLD_PC", "GAME_OLD_PC_USERNAME", "NIG_CENTRAL_URL", "NIG_CENTRAL_TOKEN"))
    # The PC report schema rejects TLDs longer than five letters.
    assert values["GAME_EMAIL_REPORT"] == "@example.test"


def test_shared_artifact_cannot_prepare_cluster(tmp_path):
    d = source()
    package = next(x for x in d["spec"]["resources"]["package_definition_list"] if x["name"] == "Game Content")
    package["options"]["install_runbook"]["task_definition_list"] = []
    path = tmp_path / "shared.json"
    path.write_text(json.dumps(d))
    with pytest.raises(Stop, match="full NCP"):
        ncp.load_plan(args("--blueprint", str(path)))


@pytest.mark.parametrize("bad", ["registry/image:latest", "image", "registry/repo:dev;exit", "a/b:$(id)", "a/b:main"])
def test_unsafe_or_moving_reference(bad):
    with pytest.raises(Stop):
        ncp_image.image_ref(bad)


@pytest.mark.parametrize("kwargs", [{"tag": "wrong"}, {"revision": "b" * 40}, {"machine": "arm64"}])
def test_image_identity_before_upload(tmp_path, kwargs):
    with pytest.raises(Stop):
        ncp_image.inspect_archive(archive(tmp_path, **kwargs), REF, SHA)


@pytest.mark.parametrize("unsafe", ["", "bad'quote", 'bad"dq', "x\nMASK=oops", "foo$BAR", "foo\\", "@@{PC_IP}@@"])
def test_no_unescaped_macro_input(unsafe):
    with pytest.raises(Stop):
        ncp.safe_macro(unsafe)


def test_preflight_runs_without_writes_or_secrets_on_command_line(monkeypatch, capsys):
    source()
    calls = []
    monkeypatch.setattr(ncp, "validate_ad", lambda *a: calls.append("ad"))
    monkeypatch.setattr(ncp, "check_inventory", lambda *a: {
        "cluster": {"name": "demo"}, "vm_count": 2, "primary": {"name": "primary"}})
    monkeypatch.setattr(ncp, "install", lambda *a: pytest.fail("unexpected mutation"))
    def password(label):
        calls.append(label)
        return "local-test-only"
    ncp.main(["check", *OPTIONS], password)
    assert calls == ["Prism password", "AD password", "ad"]
    assert "local-test-only" not in capsys.readouterr().out


def test_confirmation_and_receipt_are_required_before_password(tmp_path):
    source()
    path = tmp_path / "state"
    def never(prompt):
        pytest.fail("Requested credentials before target validation")
    with pytest.raises(Stop, match="confirm"):
        ncp.main(["launch", *OPTIONS, "--state", str(path), "--confirm-hpoc", VM], never)
    path.write_text("kept")
    with pytest.raises(Stop, match="already exists"):
        ncp.main(["launch", *OPTIONS, "--state", str(path), "--confirm-hpoc", PC], never)
    assert path.read_text() == "kept"


def test_receipt_is_private_and_never_clobbered(tmp_path):
    path = tmp_path / "state"
    tmp_path.chmod(0o755)
    with pytest.raises(Stop, match="private"):
        ncp.Receipt(path, {"phase": "first"})
    tmp_path.chmod(0o700)
    receipt = ncp.Receipt(path, {"phase": "first"})
    receipt.record(phase="reserved")
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(Stop, match="already exists"):
        ncp.Receipt(path, {"phase": "second"})
    assert ncp.Receipt(path).values == {"phase": "reserved"}


class Lab:
    """Small Prism inventory with live-shaped IDs and no HTTP transport."""

    def __init__(self):
        self.host = PC
        self.hosts = [{"nodeStatus": "NORMAL", "maintenanceState": "normal", "hostName": f"node-{n}"}
                      for n in range(1, 5)]
        self.aos = {"extId": str(uuid4()), "name": "test", "config": {"clusterFunction": ["AOS"]}}
        self.flow = {"service_enablement_status": "ENABLED", "is_trial_period_expired": False}
        self.ops = {"data": {"isEnabled": True}}
        self.names = {k: [] for k in ("endpoint", "app", "vm", "blueprint", "runbook")}
        self.names.update({"project": ["demo"], "subnet": ["primary-test", "secondary-test"]})
        self.ids = {k: str(uuid4()) for k in ("demo", "primary-test", "secondary-test")}
        self.network = self.ids["primary-test"]

    def entries(self, kind):
        return [{"metadata": {"uuid": self.ids.get(n)}, "status": {"state": "COMPLETE", "name": n}}
                for n in self.names[kind]]

    def request(self, path):
        if path == ncp_prism.CLUSTERS:
            return {"data": [{"config": {"clusterFunction": ["PRISM_CENTRAL"]}}, self.aos]}
        if path == ncp_prism.CLUSTERS + "/" + self.aos["extId"] + "/hosts":
            return {"data": self.hosts}
        if path == ncp_prism.PRODUCT:
            return self.ops
        if path == ncp_prism.V3 + "projects_internal/" + self.ids["demo"]:
            return {"spec": {"project_detail": {"resources": {
                "account_reference_list": [{"kind": "account"}],
                "subnet_reference_list": [{"uuid": self.network}]}}}}
        if path == ncp_prism.V3 + "services/microseg/status":
            return self.flow
        pytest.fail("Preflight issued an unexpected request")


@pytest.mark.parametrize("kind,name", [
    ("project", "production"), ("runbook", ncp.RUNBOOK), ("endpoint", "AD"), ("endpoint", "jumphost"),
    ("app", ncp.APP), ("blueprint", "CloneProd"), ("blueprint", "BlankVM-source"),
    ("blueprint", ncp.APP), ("vm", "ntnx-infiltration-123"), ("vm", "prd-mail"),
])
def test_existing_inventory_stops_without_mutating(kind, name):
    lab = Lab()
    lab.names[kind].append(name)
    with pytest.raises(Stop, match="Existing"):
        ncp.check_inventory(lab, "demo")


@pytest.mark.parametrize("invalid", ["missing", "busy", "unsupported", "wrong", "duplicate", "flow", "ops"])
def test_prerequisite_guards(invalid):
    lab = Lab()
    if invalid == "missing":
        lab.hosts.pop()
    if invalid == "busy":
        lab.hosts[-1]["maintenanceState"] = "in_maintenance"
    if invalid == "unsupported":
        lab.hosts[-1]["hostName"] = "unrecognized"
    if invalid == "wrong":
        lab.network = lab.ids["secondary-test"]
    if invalid == "duplicate":
        lab.names["subnet"].append("primary")
    if invalid == "flow":
        lab.flow["is_trial_period_expired"] = True
    if invalid == "ops":
        lab.ops["data"]["isEnabled"] = False
    with pytest.raises(Stop):
        ncp.check_inventory(lab, "demo")


def test_launch_selects_exact_ncp_and_primary():
    lab = Lab()
    site = ncp.check_inventory(lab, "demo")
    runtime = {"substrate_list": [{"value": {"spec": {"resources": {"nic_list": {"0": {}}}}}}],
               "variable_list": [{"name": "MODE"}],
               "credential_list": [{"name": "NUTANIX", "value": {"username": "nutanix"}}]}
    other = {"app_profile_reference": {"name": "other"}, "runtime_editables": deepcopy(runtime)}
    entry = {"app_profile_reference": {"name": "NCP"}, "runtime_editables": deepcopy(runtime)}
    plan = ncp.launch_spec([other, entry], {"MODE": "test"}, "separate", site)["spec"]
    assert plan["app_profile_reference"]["name"] == "NCP"
    launch = plan["runtime_editables"]
    assert launch["variable_list"][0]["value"] == {"value": "test"}
    assert launch["credential_list"][0]["value"]["username"] == "nutanix"
    vm = launch["substrate_list"][0]["value"]["spec"]
    assert vm["cluster_reference"]["uuid"] == lab.aos["extId"]
    assert vm["resources"]["nic_list"]["0"]["subnet_reference"]["uuid"] == lab.network
    assert other["runtime_editables"] == runtime
    with pytest.raises(Stop):
        ncp.launch_spec([other], {}, "separate", site)


def test_profile_secret_and_credential_scope():
    r = source()["spec"]["resources"]
    r["app_profile_list"].reverse()
    profiles = [p for p in r["app_profile_list"] if p["name"] != "NCP"]
    before = deepcopy(profiles)
    ncp.launch_fields(r, {"IMAGE_REPO": "registry.invalid/game", "PC_PASSWORD": "synthetic"}, "vm-only")
    assert before == profiles
    fields = {v["name"]: v for v in ncp.profile_of(r)["variable_list"]}
    assert fields["PC_PASSWORD"]["attrs"]["is_secret_modified"]
    assert fields["PC_PASSWORD"]["value"] == "synthetic"
    guest = next(c for c in r["credential_definition_list"] if c["name"] == "NUTANIX")
    assert guest["secret"]["value"] == "vm-only"


@pytest.mark.parametrize("change", ["", "vm", "app", "project", "ip", "subnet", "off", "cluster"])
def test_upload_target_is_bound_to_prism_and_ahv(change):
    site = ncp.check_inventory(Lab(), "demo")
    vm_id = str(uuid4())
    record = {"site": site, "vm_id": vm_id}
    guest = {"instance_id": vm_id, "address": VM}
    deployment = {"type": "GREENFIELD", "substrate_configuration": {"element_list": [guest]}}
    app = {"status": {"resources": {"deployment_list": [deployment]}}}
    nic = {"subnet_reference": {"uuid": site["primary"]["uuid"]}, "ip_endpoint_list": [{"ip": VM}]}
    meta = {"uuid": vm_id, "project_reference": {"uuid": site["project"]}, "categories": {"CalmApplication": ncp.APP}}
    state = {"cluster_reference": {"uuid": site["cluster"]["uuid"]}, "name": "ntnx-infiltration-123",
             "resources": {"nic_list": [nic], "power_state": "ON"}}
    pc = SimpleNamespace(host=PC, request=lambda path: {"metadata": meta, "status": state})
    if change == "vm":
        guest["instance_id"] = str(uuid4())
    if change == "app":
        meta["categories"]["CalmApplication"] = "other"
    if change == "project":
        meta["project_reference"]["uuid"] = str(uuid4())
    if change == "subnet":
        nic["subnet_reference"]["uuid"] = str(uuid4())
    if change == "cluster":
        state["cluster_reference"]["uuid"] = str(uuid4())
    if change == "ip":
        guest["address"] = "192.0.2.99"
    if change == "off":
        state["resources"]["power_state"] = "OFF"
    if change:
        with pytest.raises(Stop):
            ncp_status.guest_vm(pc, record, app)
    else:
        assert ncp_status.guest_vm(pc, record, app) == (vm_id, VM)


@pytest.mark.parametrize("error", ["", "pack", "transport", "revision", "locale", "mode", "profile", "count"])
def test_verified_game_requires_matching_live_build(error):
    health = {"pack": "ntnx-infiltration", "status": "ok", "mode": "test", "transport": "live",
              "clusterProfile": "hpoc", "stages": 39}
    pack = {"id": health["pack"], "mode": "test", "clusterProfile": "hpoc", "supportedLocales": ["en", "fr"],
            "stages": [{}] * 39}
    record = {"revision": SHA, "mode": "test"}
    version = {"gitSha": SHA}
    if error == "pack":
        health["pack"] = "other"
    if error == "transport":
        health["transport"] = "mock"
    if error == "revision":
        version["gitSha"] = "f" * 40
    if error == "locale":
        pack["supportedLocales"] = ["en"]
    if error == "mode":
        pack["mode"] = "mock"
    if error == "profile":
        pack["clusterProfile"] = "other"
    if error == "count":
        pack["stages"].pop()
    if error:
        with pytest.raises(Stop):
            ncp_status.check_build(health, pack, version, record)
    else:
        ncp_status.check_build(health, pack, version, record)


@pytest.mark.parametrize("bad_pin", [True, False])
def test_tls_is_checked_before_auth_and_redirects_stop(monkeypatch, bad_pin):
    from hashlib import sha256
    sent = []
    channel = SimpleNamespace(sock=SimpleNamespace(getpeercert=lambda **kw: b"server"),
                              connect=lambda: None, close=lambda: None,
                              request=lambda method, path, body, headers: sent.append(method),
                              getresponse=lambda: SimpleNamespace(status=302))
    monkeypatch.setattr(ncp_prism.http.client, "HTTPSConnection", lambda *a, **kw: channel)
    pin = sha256(b"unexpected" if bad_pin else b"server").hexdigest()
    pc = ncp_prism.Prism(PC, "test", "demo", pin)
    with pytest.raises(Stop, match="certificate" if bad_pin else "HTTP 302"):
        pc.request(ncp.V3 + "projects/list", {"kind": "project"})
    assert sent == ([] if bad_pin else ["POST"])


@pytest.mark.parametrize("lost", ["runbook", "launch", None])
def test_one_shot_install_records_ids_and_no_secrets(tmp_path, lost):
    source()
    tmp_path.chmod(0o700)
    path = tmp_path / "receipt"
    site = ncp.check_inventory(Lab(), "demo")
    state = ncp.Receipt(path, {"phase": "reserved", "site": site})
    bp, rb, _ = ncp.load_plan(args())
    ids = [str(uuid4()) for i in range(4)]
    runbook, runlog, endpoint, blueprint = ids
    rb_path = ncp.V3 + "runbooks/" + runbook
    bp_path = ncp.V3 + "blueprints/" + blueprint
    project = {"project_reference": {"uuid": site["project"]}}
    sent = []
    token = "for-this-test-only"

    def send(route, data=None, method=None):
        sent.append(route)
        if route.endswith("/import_file"):
            assert "multipart/form-data" in data[1]
            assert token.encode() not in data[0]
            return {"metadata": {"uuid": runbook if "runbooks" in route else blueprint}}
        if route == rb_path:
            return rb
        if route == rb_path + "/execute":
            if lost == "runbook":
                raise Stop("lost acknowledgement")
            assert {item["name"]: item["value"] for item in data["spec"]["args"]} == ad
            return {"status": {"runlog_uuid": runlog}}
        if route == ncp.V3 + "runbooks/runlogs/" + runlog:
            return {"status": {"state": "SUCCESS"}}
        if route == bp_path and method == "PUT":
            assert "secret" in data["spec"]["resources"]["credential_definition_list"][0]
            return {"status": {"state": "ACTIVE"}}
        if route == bp_path:
            return {**deepcopy(bp), "api_version": "3.0", "metadata": project}
        if route == bp_path + "/runtime_editables":
            editables = {"substrate_list": [{"value": {"spec": {"resources": {"nic_list": {"0": {}}}}}}]}
            return {"resources": [{"app_profile_reference": {"name": "NCP"}, "runtime_editables": editables}]}
        if route == bp_path + "/simple_launch":
            if lost == "launch":
                raise Stop("lost acknowledgement")
            assert data["spec"]["app_profile_reference"]["name"] == "NCP"
            return {}
        pytest.fail("unexpected route")

    pc = SimpleNamespace(request=send, entries=lambda kind: [
        {"metadata": {**project, "uuid": endpoint}, "status": {"name": "AD"}}])
    ad = {v["name"]: token for v in rb["spec"]["resources"]["runbook"]["variable_list"]}
    if lost:
        with pytest.raises(Stop, match="lost"):
            ncp.install(pc, state, rb, bp, ad, {"PC_PASSWORD": token}, token)
    else:
        ncp.install(pc, state, rb, bp, ad, {"PC_PASSWORD": token}, token)
    assert token not in path.read_text()
    expected = {"runbook": "runbook requested", "launch": "launch requested", None: "launch accepted"}
    assert ncp.Receipt(path).values["phase"] == expected[lost]
    assert sent.count(rb_path + "/execute") == 1
    assert sent.count(bp_path + "/simple_launch") == (0 if lost == "runbook" else 1)


def test_vm_password_goes_to_file_descriptor_only(tmp_path, monkeypatch):
    archive_path = archive(tmp_path)
    image_id = ncp_image.inspect_archive(archive_path, REF, SHA)
    calls = []
    marker = "vm-example-only"
    def fake_run(command, **options):
        assert marker not in repr(command)
        assert marker not in repr(options)
        assert os.read(options["pass_fds"][0], 200) == marker.encode() + b"\n"
        assert options["stdin"].name == str(archive_path)
        assert image_id in command[-1]
        calls.append(command)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(ncp_image.shutil, "which", lambda name: name)
    monkeypatch.setattr(ncp_image.subprocess, "run", fake_run)
    ncp_image.push_archive(VM, tmp_path / "hosts", marker, archive_path, REF, image_id, SHA)
    assert len(calls) == 1


def test_upload_fails_if_record_belongs_to_another_app(monkeypatch):
    lab = Lab()
    record = {"site": ncp.check_inventory(lab, "demo"), "blueprint_id": str(uuid4()), "app_id": str(uuid4())}
    lab.names["app"].append(ncp.APP)
    lab.ids[ncp.APP] = str(uuid4())
    with pytest.raises(Stop, match="replaced"):
        ncp_status.application(lab, record)


@pytest.mark.parametrize("result", ["waiting", "success", "drift"])
def test_preload_rechecks_after_wait(tmp_path, monkeypatch, result):
    lab = Lab()
    tmp_path.chmod(0o700)
    receipt = ncp.Receipt(tmp_path / "receipt", {
        "site": ncp.check_inventory(lab, "demo"), "host": PC, "pin": None, "image_id": "id",
        "image": REF, "revision": SHA, "blueprint_id": str(uuid4()), "phase": "launch accepted"})
    inputs = SimpleNamespace(pc=PC, user="test", pin=None, command="preload", state=receipt.path,
                             wait=result != "waiting", archive="example.tar")
    app = {"metadata": {"uuid": str(uuid4())}, "status": {"state": "provisioning"}}
    states = iter([{"Install Docker": "RUNNING"}, {"Install Docker": "SUCCESS"}])
    vm_id = str(uuid4())
    vms = iter([(vm_id, VM), (str(uuid4()) if result == "drift" else vm_id, VM)])
    sent = []
    monkeypatch.setattr(ncp_status, "Prism", lambda *a: lab)
    monkeypatch.setattr(ncp_status.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(ncp_status, "application", lambda *a: app)
    monkeypatch.setattr(ncp_status, "activities", lambda *a: next(states))
    monkeypatch.setattr(ncp_status, "guest_vm", lambda *a: next(vms))
    monkeypatch.setattr(ncp_status, "push_archive", lambda *a: sent.append(a[0]))
    if result == "success":
        ncp_status.status(inputs, lambda name: "fake", receipt)
        assert sent == [VM]
        with pytest.raises(Stop, match="outstanding"):
            ncp_status.status(inputs, lambda name: "fake", receipt)
    else:
        with pytest.raises(Stop, match="Wait for" if result == "waiting" else "changed"):
            ncp_status.status(inputs, lambda name: "fake", receipt)
        assert not sent


def monitoring(tmp_path, monkeypatch, command, phase="launch accepted"):
    tmp_path.chmod(0o700)
    lab = Lab()
    receipt = ncp.Receipt(tmp_path / "state", {
        "host": PC, "pin": None, "site": ncp.check_inventory(lab, "demo"), "phase": phase,
        "blueprint_id": str(uuid4()), "image_id": "id", "image": REF, "revision": SHA})
    args = SimpleNamespace(pc=PC, user="operator", pin=None, command=command, state=receipt.path,
                           wait=True, archive="example.tar")
    monkeypatch.setattr(ncp_status, "Prism", lambda *a: lab)
    monkeypatch.setattr(ncp_status, "push_archive", lambda *a: pytest.fail("Unexpected upload"))
    monkeypatch.setattr(ncp_status.time, "sleep", lambda seconds: pytest.fail("Unexpected wait"))
    return lab, receipt, args


@pytest.mark.parametrize("phase", ["launch accepted", "launch requested"])
def test_wait_handles_delayed_registration_only(tmp_path, monkeypatch, phase):
    lab, receipt, args = monitoring(tmp_path, monkeypatch, "status", phase)
    reads = []
    waits = []
    app_id = str(uuid4())
    lookup = ncp_status.application

    def registered(pc, record):
        reads.append(record["phase"])
        if len(reads) == 1:
            return lookup(pc, record)
        return {"metadata": {"uuid": app_id}, "status": {"state": "running"}}

    monkeypatch.setattr(ncp_status, "application", registered)
    monkeypatch.setattr(ncp_status, "activities", lambda pc, uuid: {})
    monkeypatch.setattr(ncp_status, "guest_vm", lambda *a: (str(uuid4()), VM))
    monkeypatch.setattr(ncp_status.time, "sleep", waits.append)
    ncp_status.status(args, lambda name: "example", receipt)
    assert reads == [phase, phase] and len(waits) == 1


@pytest.mark.parametrize("problem", ["unknown", "two", "prior", "deadline", "unlaunched", "no-wait"])
def test_registration_wait_has_limits(tmp_path, monkeypatch, problem):
    lab, receipt, args = monitoring(tmp_path, monkeypatch, "status")
    if problem == "two":
        lab.names["app"] = [ncp.APP, ncp.APP]
    if problem == "prior":
        receipt.record(app_id=str(uuid4()))
    if problem == "unlaunched":
        receipt.record(phase="blueprint imported")
    if problem == "no-wait":
        args.wait = False
    if problem == "unknown":
        monkeypatch.setattr(lab, "entries", lambda kind: ncp.require(False, "Read failed."))
    if problem == "deadline":
        clock = iter([0, 6 * 60, 6 * 60])
        monkeypatch.setattr(ncp_status.time, "monotonic", lambda: next(clock))
    with pytest.raises(Stop):
        ncp_status.status(args, lambda name: "example", receipt)


@pytest.mark.parametrize("state,child", [
    ("failed", {}), ("running", {}), ("error", {"Install Docker": "SUCCESS"}),
    ("provisioning", {"Install Docker": "FAILED"}),
    ("provisioning", {"Install Docker": "SUCCESS", "Add AD users": "ABORTED"}),
])
def test_preload_halts_on_finished_or_failed_runs(tmp_path, monkeypatch, state, child):
    _, receipt, args = monitoring(tmp_path, monkeypatch, "preload")
    app = {"metadata": {"uuid": str(uuid4())}, "status": {"state": state}}
    monkeypatch.setattr(ncp_status, "application", lambda *a: app)
    monkeypatch.setattr(ncp_status, "activities", lambda *a: child)
    monkeypatch.setattr(ncp_status, "guest_vm", lambda *a: pytest.fail("Unexpected VM access"))
    with pytest.raises(Stop):
        ncp_status.status(args, lambda name: "example", receipt)


def test_preload_pins_app_before_first_sleep(tmp_path, monkeypatch):
    _, receipt, args = monitoring(tmp_path, monkeypatch, "preload")
    old = str(uuid4())
    ids = iter([old, str(uuid4())])
    states = iter(["RUNNING", "SUCCESS"])
    monkeypatch.setattr(ncp_status, "application", lambda *a: {
        "metadata": {"uuid": next(ids)}, "status": {"state": "provisioning"}})
    monkeypatch.setattr(ncp_status, "activities", lambda *a: {"Install Docker": next(states)})
    monkeypatch.setattr(ncp_status.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(ncp_status, "guest_vm", lambda *a: pytest.fail("Unexpected VM access"))
    with pytest.raises(Stop, match="replaced"):
        ncp_status.status(args, lambda name: "example", receipt)
    assert ncp.Receipt(receipt.path).values["app_id"] == old


@pytest.mark.parametrize("mode", ["ready", "wrong-domain", "exists", "transport", "bad-upn"])
def test_ad_check_is_read_only_and_does_not_print_credentials(monkeypatch, capsys, mode):
    calls = []
    secret = "private-test-input"
    class Session:
        def __init__(self, endpoint, **kwargs):
            assert endpoint == "http://192.0.2.11:5985/wsman"
            assert kwargs["transport"] == "ntlm" and kwargs["message_encryption"] == "always"
            assert kwargs["auth"] == ("lab\\admin", secret)

        def run_ps(self, script):
            calls.append(script)
            assert "Get-ADDomain" in script and "'lab.invalid'" in script
            assert "Get-ADUser" in script and "TheBadGuy" in script and "TheProjectManager" in script
            assert not any(op in script for op in ("New-", "Set-", "Remove-", secret))
            if mode == "transport":
                raise RuntimeError(secret)
            return SimpleNamespace(status_code={"wrong-domain": 3, "exists": 4}.get(mode, 0),
                                   std_out=b"ready\r\n", std_err=secret.encode())
    monkeypatch.setitem(sys.modules, "winrm", SimpleNamespace(Session=Session))
    upn = "admin@lab.invalid" if mode != "bad-upn" else "admin@bad'invalid"
    if mode == "ready":
        ncp.validate_ad("192.0.2.11", upn, secret)
    else:
        with pytest.raises(Stop) as exc:
            ncp.validate_ad("192.0.2.11", upn, secret)
        assert secret not in str(exc.value)
    assert len(calls) == int(mode != "bad-upn")
    assert secret not in str(capsys.readouterr())


def test_metadata_only_blueprint_is_an_existing_installation(monkeypatch):
    lab = Lab()
    entries = lab.entries
    monkeypatch.setattr(lab, "entries", lambda kind: (
        [{"metadata": {"name": "BlankVM-source"}}] if kind == "blueprint" else entries(kind)))
    with pytest.raises(Stop, match="Existing game blueprint"):
        ncp.check_inventory(lab, "demo")


@pytest.mark.parametrize("action", ["check", "launch"])
def test_invalid_directory_identity_rejected_before_contact(action, tmp_path, monkeypatch):
    monkeypatch.setattr(ncp, "Prism", lambda *a: pytest.fail("Unexpected connection"))
    values = list(OPTIONS)
    values[values.index("--ad-user") + 1] = "admin"
    if action == "launch":
        values.extend(["--confirm-hpoc", PC, "--state", str(tmp_path / "state")])
    with pytest.raises(Stop, match="UPN"):
        ncp.main([action, *values], lambda name: pytest.fail("Unexpected prompt"))
