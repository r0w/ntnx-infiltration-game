# Deploy the NCP Infiltration Game

Use this launcher on a **fresh, dedicated, four-node HPoC**. It selects the
`NCP` profile of the full Self-Service blueprint. Both `test` and `live`
operate on the real cluster. Test mode also exposes player auto-play.

For a shared cluster, an existing instance, a single-node lab or a different
game, start with the [operator guide](../../docs/OPERATOR.md). This launcher
has no replace, cleanup, node recovery or upgrade command.

## What changes

The prerequisites runbook creates a project-scoped AD endpoint. The full
installer provisions an Ubuntu VM, creates the two directory users and local
accounts, changes storage and networking, removes the fourth host, sets up
policies and the production project, and creates exercise VMs and blueprints.
Review the [cluster changes](../../docs/BLUEPRINT_CLUSTER_CHANGES.md) with the owner.
A player simulates expansion and reports a discoverable serial. **Leave the
fourth node discoverable for the exercise.** Reintegration is a separate
operator decision.

Use a restricted training network. The original blueprint includes lab-only
credentials and uses WinRM on port 5985. The preflight uses NTLM with message
encryption. Verify the endpoint policy separately. Restrict guest access to
the intended audience and keep the admin credential private. The launcher
clears Central reporting and directs exercise reports to the reserved
`example.test` domain. The report schema accepts the short `.test` suffix.

## Prepare a clean checkout

Use a trusted checkout matching the chosen game image. The examples use Bash
on a Unix workstation with Python 3.9, matching the blueprint build. Work
from the game repository root. Keep the private run directory outside Git.

```bash
umask 077
RUN="$(mktemp -d "$HOME/ncp-game.XXXXXXXX")"
python3.9 -m venv "$RUN/venv"
PY="$RUN/venv/bin/python"
"$PY" -m pip install -r tooling/deploy/requirements.txt
"$PY" tooling/deploy/build.py
"$PY" tooling/deploy/ncp.py --help
```

The build seeds an isolated Calm cache with dummy inputs and writes
`tooling/blueprint/blueprint.patched.json`. It requires no Prism login.
Retain the source commit and the printed SHA-256. Use the prerequisites
runbook from the same checkout.

## Check the site

Confirm the [supported versions](../../docs/OPERATOR.md#before-you-start) with the operator.
Check Self-Service, Flow Network Security, an operational Flow controller,
Leap, AD connectivity and sufficient capacity. In Prism Settings, check
**Intelligent Operations**. If it is disabled, review the licence and the
resources Prism requests with the lab owner. Wait for the product to be
enabled and the underlying tasks to succeed. The CLI only reads this status.
Confirm the project allows the primary network. The blueprint will migrate
the secondary network if necessary.

Set these Bash variables to values verified for the current booking. Do not
reuse an earlier lab's addresses.

| Variable | Value |
| --- | --- |
| `PC`, `PC_USER` | Prism Central IPv4 address and local administrator name |
| `PROJECT` | Existing Self-Service project name |
| `AD_IP`, `AD_UPN` | Directory IPv4 and administrator UPN. The domain's first label must match its NetBIOS name |
| `IMAGE` | Fully qualified image repository and a specific version tag |
| `REVISION` | Full 40-character source commit embedded in the image |
| `MODE` | `test` for an operator rehearsal or `live` for a participant event |

Use a trusted TLS chain or get an independently verified lowercase SHA-256
fingerprint of Prism's leaf certificate. For example, a lab owner with the
exported certificate can run
`openssl x509 -in prism.pem -outform DER | openssl dgst -sha256`.
Do not trust an unexplained certificate change.

```bash
CLI=("$PY" tooling/deploy/ncp.py)
TARGET=(--pc "$PC" --user "$PC_USER")
# For a privately signed Prism only, define PC_PIN and include the next line.
if [[ -n "${PC_PIN:-}" ]]; then TARGET+=(--pin "$PC_PIN"); fi
PLAN=(--project "$PROJECT" --ad "$AD_IP" --ad-user "$AD_UPN"
      --image "$IMAGE" --revision "$REVISION" --mode "$MODE")
STATE=(--state "$RUN/install.json")
```

Two optional choices belong in `PLAN` **before** running the check.

* For the two additional capacity lessons, add
  `PLAN+=(--planner "$PLANNER_IP" --planner-user "$PLANNER_USER")`.
  Use a dedicated read-only teaching account. Its credentials are displayed
  to players. Verify the actual AIOps link from the player's network. The
  Planner IP controls availability but does not rewrite that link. Auto-play
  uses an example value for runway. Inspect the actual dashboard separately.
* For an image unavailable to the guest registry client, install OpenSSH and
  `sshpass` locally. Authenticate to the registry on the workstation only.
  Save one trusted Linux AMD64 image with its exact tag and revision label.
  The launcher checks these fields and the guest image ID. These checks do
  not attest to provenance. Verify the registry digest with the publisher.

```bash
# Optional local archive path
docker pull --platform linux/amd64 "$IMAGE"
docker save -o "$RUN/game.tar" "$IMAGE"
PLAN+=(--archive "$RUN/game.tar")
```

```bash
"${CLI[@]}" check "${TARGET[@]}" "${PLAN[@]}"
```

This command reads the inventory and checks the domain and both exercise
account names. It rejects incomplete or ambiguous results, used game names,
a network mismatch and unhealthy hosts. It cannot determine whether the lab
is dedicated or whether you have approval to prepare it. Use private lab
addresses and the full blueprint. Check the image and review the printed
target before continuing.

## Launch once

The installer requests credentials through the terminal. Keep the separate
VM password in your password manager. Use 20–80 letters, digits, underscores
or hyphens starting with a letter. Avoid quotes, backslashes, dollar signs
and whitespace in values substituted into Calm scripts. The CLI checks the
supported characters before submitting the runbook.

```bash
"${CLI[@]}" launch "${TARGET[@]}" "${STATE[@]}" "${PLAN[@]}" --confirm-hpoc "$PC"
```

The state file is created before the first write. It holds identifiers,
status and build metadata. Keep it private. A successful launch response
means Self-Service accepted the job. If the response is lost, inspect
`status` and Prism instead of submitting another launch.

**For a local archive**, start the following foreground command as soon as
the launch is accepted. Enter the same dedicated guest password. The script
waits for **Install Docker**, compares the app, VM ID, network and IP with
Prism and streams the archive over SSH. The first SSH connection uses trust
on first use with a dedicated host-key file. Restrict this path to the
trusted lab network. The guest still needs network access for Ubuntu, Docker,
Caddy and the other prerequisites.

```bash
"${CLI[@]}" preload "${TARGET[@]}" "${STATE[@]}" --archive "$RUN/game.tar" --wait
```

Archive mode adjusts the in-memory NCP install and update tasks. The game
starts only with the verified image configuration. The check supports both
classic and containerd image stores. When Docker exposes a manifest ID it
streams a local export to check the exact configuration and tag. No Docker
daemon change or registry token on the guest is needed. The install task waits up to
ten minutes for the archive. **Update Game** reuses that pinned build.
Use the normal registry path for routine image upgrades.

## Follow and verify

```bash
"${CLI[@]}" status "${TARGET[@]}" "${STATE[@]}" --wait
```

Omit `--wait` for a single read. After a launch, the waiter allows up to
five minutes for initial registration and up to 90 minutes overall. It stops
on a failed task, ambiguous ownership or a changed application ID. Stopping
the terminal does not cancel a Prism task. Use the original receipt to resume
monitoring. Check the current action and its failing child in Self-Service
before considering a retry. Never rerun a node removal on a timeout.

Confirm the game hostname resolves to the new VM. For the default local
certificate, inspect it from a trusted console on the guest. Set `GAME_HOST`
to the DNS name shown in the application.

```bash
openssl s_client -connect 127.0.0.1:443 -servername "$GAME_HOST" </dev/null 2>/dev/null |
  openssl x509 -outform DER | openssl dgst -sha256
```

On the operator workstation, set `GAME_PIN` to the verified digest. Omit
`--game-pin` only for a certificate trusted by the workstation.

```bash
"${CLI[@]}" verify "${TARGET[@]}" "${STATE[@]}" --game-pin "$GAME_PIN"
```

Verification checks Self-Service ownership, guest address, DNS, TLS, the
served revision, NCP pack, real transport, mode, 39-stage catalog and both
languages. Then check **Admin → Cluster** and the stages offered to a new
player. A catalog count alone does not confirm playable stages. Verify
Policy Engine, the spare host, LCM data and Planner separately.

For a rehearsal, register a disposable player and use the test panel's
**auto-play**. Confirm the score, disabled stages, cluster resources and
recovery exercise. Remove only owned rehearsal resources, verify their
absence and then delete the test session. Check the final mode before
inviting players. Do not share the receipt, local archive, login details,
VM credentials or administrative output with participants.
