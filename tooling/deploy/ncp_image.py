"""Pin a local Docker archive to the NCP guest without sending registry credentials."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tarfile

from ncp_prism import Stop, address, exactly, require


def image_ref(reference):
    repo, sep, tag = reference.rpartition(":")
    require(sep and re.fullmatch(r"[a-z0-9][a-z0-9.-]*/[a-z0-9._-]+(?:/[a-z0-9._-]+)*", repo)
            and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}", tag)
            and tag not in {"latest", "develop", "main"},
            "Use an explicit registry/repository:version tag.")
    return repo, tag


def inspect_archive(path, image, revision):
    """Accept one Linux/amd64 Docker save archive from an operator-trusted build."""
    require(re.fullmatch("[0-9a-f]{40}", revision), "Use the complete 40-character Git revision.")
    image_ref(image)
    with tarfile.open(path, "r:") as archive:
        def read(name):
            member = archive.getmember(name)
            require(member.isfile() and member.size < (4 << 20), "Invalid Docker manifest or config.")
            return archive.extractfile(member).read()
        entry = exactly(json.loads(read("manifest.json")), "image in Docker archive")
        require(entry.get("RepoTags") == [image] and entry.get("Layers"), "Archive does not match the tag.")
        raw = read(entry["Config"])
        config = json.loads(raw)
        require(config["architecture"] == "amd64" and config["os"] == "linux", "Expected linux/amd64.")
        require(config["config"]["Labels"].get("org.opencontainers.image.revision") == revision,
                "Image revision label does not match the requested build.")
        return "sha256:" + hashlib.sha256(raw).hexdigest()


# Docker's classic store reports a configuration digest as .Id. The containerd
# store may report the manifest digest instead. Re-export just the requested
# tag through a pipe and hash the configuration selected by its manifest.
# No layer is extracted and the guest does not need another copy on disk.
_EXPORTED_CONFIG = """
import hashlib, json, sys, tarfile
tag, expected = sys.argv[1:]
manifest = None
matches = []
with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
    for item in archive:
        if not item.isfile() or item.size >= (4 << 20):
            continue
        data = archive.extractfile(item).read()
        if item.name == "manifest.json":
            if manifest is not None:
                sys.exit(1)
            manifest = json.loads(data)
        elif "sha256:" + hashlib.sha256(data).hexdigest() == expected:
            matches.append(item.name)
    # Drain any trailing tar blocks before the pipe closes.
    while sys.stdin.buffer.read(65536):
        pass
if not isinstance(manifest, list) or len(manifest) != 1:
    sys.exit(1)
entry = manifest[0]
if entry.get("RepoTags") != [tag] or matches != [entry.get("Config")] or not entry.get("Layers"):
    sys.exit(1)
"""


def guest_image_check(image, image_id):
    """Return the same Bash guard for the upload, install and update tasks."""
    image_ref(image)
    require(re.fullmatch("sha256:[a-f0-9]{64}", image_id), "Invalid image ID.")
    inspect = f"sudo -n docker image inspect --format '{{{{.Id}}}}' '{image}'"
    return f"""check_game_image() {{
    local before
    before="$({inspect} 2>/dev/null)" || return 1
    if [[ "$before" != '{image_id}' ]]; then
        sudo -n docker image save '{image}' | python3 -c {shlex.quote(_EXPORTED_CONFIG)} '{image}' '{image_id}' || return 1
    fi
    [[ -n "$before" && "$before" = "$({inspect})" ]]
}}"""


def use_local_image(resources, profile, image, image_id):
    """Transform the in-memory NCP import only. Refuse unexpected task shapes."""
    check = guest_image_check(image, image_id)
    repo, tag = image_ref(image)
    package = exactly((p for p in resources["package_definition_list"] if p["name"] == "Game Content"),
                      "NCP content package")
    action = exactly((a for a in profile["action_list"] if a["name"] == "Update Game"), "NCP update action")
    for runbook, name in ((package["options"]["install_runbook"], "Run game container"),
                          (action["runbook"], "docker pull and replace container")):
        task = exactly((t for t in runbook["task_definition_list"] if t["name"] == name), name)
        source = task["attrs"]["script"]
        old = "\nsudo docker compose pull\nsudo docker compose up -d --remove-orphans"
        require(source.count(old) == 1, f"Review the changed {name} Compose task before using local images.")
        # Pin the Compose source as well as the guard, including on day-two updates.
        for macro, value in (("@@{IMAGE_REPO}@@", repo), ("@@{IMAGE_TAG}@@", tag)):
            require(source.count(macro) == 1, f"Review image settings in {name}.")
            source = source.replace(macro, value)
        # The guest may be ready for Calm before the workstation finishes streaming the archive.
        new = f"""
{check}
sudo docker compose pull https
sudo docker compose config --images | grep -Fx '{image}' >/dev/null
for i in {{1..120}}; do
    if sudo -n docker image inspect '{image}' >/dev/null 2>&1; then
        check_game_image || {{ echo 'Installed game image does not match the approved archive.' >&2; exit 1; }}
        break
    fi
    if [[ "$i" = 120 ]]; then
        echo 'Expected training image missing. Check the operator upload before retrying this task.'
        exit 1
    fi
    sleep 5
done
sudo docker compose up -d --pull never --no-build --remove-orphans"""
        task["attrs"]["script"] = source.replace(old, new)


def push_archive(ip, known_hosts, password, archive, image, image_id, revision):
    """Use an isolated host-key file and an anonymous descriptor for the VM password."""
    require(inspect_archive(archive, image, revision) == image_id, "Archive identity changed.")
    require(shutil.which("sshpass") and shutil.which("ssh"), "Install sshpass and OpenSSH on the operator host.")
    require(not known_hosts.is_symlink(), "Invalid SSH host-key file.")
    target = "nutanix@" + address(ip)
    command = ("set -euo pipefail\nsudo -n docker load --quiet >/dev/null\n"
               + guest_image_check(image, image_id) + "\ncheck_game_image")
    read_fd, write_fd = os.pipe()
    try:
        with os.fdopen(write_fd, "wb") as pipe:
            pipe.write(password.encode() + b"\n")
        with archive.open("rb") as stream:
            completed = subprocess.run(
                ["sshpass", "-d", str(read_fd), "ssh", "-F", "/dev/null", "-T",
                 "-o", "ForwardAgent=no", "-o", "IdentitiesOnly=yes", "-o", "PubkeyAuthentication=no",
                 "-o", "PreferredAuthentications=password", "-o", "NumberOfPasswordPrompts=1",
                 "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={known_hosts}",
                 "-o", "ConnectTimeout=12", target, command],
                pass_fds=(read_fd,), stdin=stream, timeout=480,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if completed.returncode:
            raise Stop("Image upload or ID check failed. Verify the guest, Docker and the saved host key.")
    finally:
        os.close(read_fd)
