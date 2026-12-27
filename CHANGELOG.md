# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

How to maintain it: add your change under `[Unreleased]` in the matching
`Added` / `Changed` / `Fixed` section as part of the same PR. When cutting a
release, rename `[Unreleased]` to the new version with the date, then start a
fresh empty `[Unreleased]` on top. The release workflow lifts the version's
section verbatim into the GitHub Release notes, which the admin footer shows.

## [Unreleased]

### Added

- Deploy NCP on a dedicated four-node HPoC with an optional command-line launcher. Check readiness, follow the Self-Service job and verify the game over HTTPS. Private images can be transferred from the operator workstation.

- Run IPv6, DNS, traceroute and HTTP header probes in the SSH console, with server-side cancellation through Stop or Ctrl+C.

- Resume NCP and NKP sessions with a narrated access briefing, available again through Call Tank or Call the instructor.

- Include Prism Central and AOS versions in Central deployment telemetry when available.

- Right-click outside the input in the game terminal to paste into the current prompt without submitting it.

- Open fresh deployments over HTTPS with an automatic sslip.io address and a local certificate accepted through the browser warning.

### Changed

- Show time on the current stage and highlight repeated check failures in the admin Users table.

- Make the browser-tab icon easier to recognize with a high-contrast terminal prompt.

### Fixed

- Complete the VM recovery point before validating VM creation, with safe retries after snapshot failures.

- Prevent stage jumps from bypassing a required backup or interrupting its validation.

- Read Intelligent Operations status from its dedicated Prism endpoint to avoid false disabled warnings.

- Save email variables, including the survey URL, with the template without sending an email.

- Handle simultaneous agent-code registrations safely while preserving existing games and reliable resume.
- Keep unconfirmed players out of the scoreboard and notify Central when a session is deleted.

- Rank tied players by time to their latest validated stage, excluding organizer waits and including help penalties, consistently across local and combined scoreboards.

## [1.2.3] - 2026-12-03

### Fixed

- Show all categories, including Environment, in CloneProd launch dropdowns.

Existing CloneProd blueprints need a separate update; Update Game does not apply this fix to them.

## [1.2.2] - 2026-11-24

### Fixed

- Accept any valid Runway day count in every mode without querying the legacy Planner cluster, including during auto-fill.

## [1.2.1] - 2026-11-24

### Added

- Introduce Nutanix Enterprise AI and Agent Gateway in the English, French and German summary emails.

### Changed

- Open Planner directly in Nutanix Central AIOps from the capacity runway instructions.

## [1.2.0] - 2026-11-22

**Reverted the NCP game to PC/AOS 7.5. Version 7.6 will not be supported.**

### Added

- NKP Fundamentals bootcamp: experimental, work in progress.
- Illustrated step-by-step help with configurable time penalties and per-player controls.
- Copyable instruction values and zoomable screenshots.
- Scoreboard projection controls, scrolling and previews for large events.
- Deployment-only blueprint for installing either game on shared clusters.

### Changed

- Rankings use playing time plus help penalties, excluding operator holds and lunch breaks.
- Help opens in a modal reader; mock mode enables it by default.
- Clearer NCP 7.5 instructions and updated operator guides.
- NIG Central statistics include the game, playing time and help usage.

### Fixed

- Restore terminal focus after copying and clarify VM startup instructions.
- Report policy task failures accurately during auto-play.
- Improve deployment compatibility, day-2 actions and kubeconfig refresh while preserving sessions.
- Keep the game available if telemetry initialization fails.

## [1.1.0] - 2026-09-13

### Added

- See required stages in the Pack table and click to jump to them.
- Choose the game network and game VM SSH user at deployment.
- Export, import and reset stage configurations from the Pack tab.

### Changed

- Updated deployment and auto-play for Prism Central 7.6 and Self-Service 4.4.0.
- Search and filter stages in the Pack tab.
- Clearer instructions for project identity sources and category ownership.
- Deployment guide explains how to create a project if none exists.
- Choose the target project when launching the prerequisites runbook.

### Fixed

- Auto-play retrieves the LCM update count if it was unavailable at startup.
- Storage policy updates preserve existing performance settings.
- Pack dialogs clear messages from previous operations.

- Auto-play matches the instructions for VM recovery, policies, network ranges, disk size and schedules, including existing reports.
- Disabling a stage can also disable all dependent stages; imported configurations report broken dependencies.

- CloneProd shares the required network with the source VM's project and reports clone failures.
- Project setup reports incomplete membership; auto-play fixes VM ownership and category assignment.
- Installation waits for Policy Engine and reports missing status or failed downloads.
- Installation retries temporary VM creation failures and correctly recognizes existing VMs on resume.
- Fixed installation failures with older cluster APIs and erasure coding settings.

## [1.0.4] - 2026-09-11

### Fixed

- Improve prerequisite blueprint compatibility with NCM Self-Service 4.4.

## [1.0.3] - 2026-09-07

### Fixed

- Restore CloneProd cloning on PC 7.5 with compatible Python SDK versions.
- Auto-play and the CloneProd check now wait for successful application provisioning.

## [1.0.2] - 2026-09-06

### Fixed

- Installation now stops with the Nutanix error when network or VM creation fails.

## [1.0.1] - 2026-09-06

### Fixed

- Pin Calm DSL to 4.3.1 so prerequisite blueprints deploy reliably.

## [1.0.0] - 2026-07-28

### Fixed

- The email roster now flags malformed addresses instantly and ignores
  duplicates in a single paste, instead of counting them as skips.

## [0.5.0] - 2026-07-27

### Added

- Spanish (`es`) and Italian (`it`) locale resources, flagged as
  work-in-progress in `pack.json`. WIP locales are always visible in `mock` /
  `test` for translators + QA; in `live` they are hidden from the player
  language selector unless the operator explicitly enables them from the new
  Languages panel in `/admin` (persisted in `cluster_config`).
- Full Spanish and Italian translations of the game (all 238 lines).

### Changed

- The language picker now marks work-in-progress languages with a "(WIP)"
  suffix so players know they are not fully translated yet.

## [0.4.3] - 2026-07-12

### Changed

- Stage 29 validates against the cached update count that /admin shows, which an
  operator can refresh or correct, instead of querying LCM on every attempt.
- Stage 29 tells players to read the LCM list without running an inventory, and
  a check it cannot judge (an inventory is rebuilding that list) now says so and
  asks for the number again, instead of counting as a failure.

## [0.4.2] - 2026-07-11

### Fixed

- Stage 29 no longer rejects a correct update count while an LCM inventory is
  running: the count is left unverified for those few minutes instead of
  compared against a list LCM is still rebuilding.

## [0.4.1] - 2026-07-11

### Changed

- Wiring the Mailtrap sender takes a single save, and a stored token can no
  longer be revealed from the page.

## [0.4.0] - 2026-07-11

### Added

- Optional anonymous usage stats: set `NIG_CENTRAL_URL` to send session and
  stage-timing events to a NIG Central instance; unset means nothing is ever
  sent, and an unreachable Central never affects the game.
- Blueprint deployments report those usage stats to the team's NIG Central
  by default (endpoint baked into the blueprint, not an operator field).
- Per-stage wall-clock timing (time the player actually spent on each stage).

### Changed

- Stages now carry a durable `id` (`eg-NNN`, from the original escape-game
  lineage) that survives renames and pack restructuring.

### Fixed

- An agent code that has already completed the game can no longer be reused by
  another player; retyping it with the right PIN reopens the finished session.
- The invitation email's password field now defaults to the Prism Central admin
  password instead of the cluster name.

## [0.3.1] - 2026-07-05

### Added

- `/admin` shows a red banner on every tab while Intelligent Operations is
  disabled on the cluster (it blocks the create-report stage), with a Prism
  deep-link and a re-check button.

### Fixed

- The changelog dialog no longer breaks long release-note bullets into stray
  paragraphs.
- The session API returns the player's actual trigram (or none before login)
  instead of an internal placeholder id.

## [0.3.0] - 2026-07-04

### Added

- Participant emails are back: invite and thank your agents from the new `/admin` Emails tab.
- The `/admin` Cluster tab shows the software versions the cluster actually runs (PC, AOS, Files, …).
- Operator QoL: `/admin` shows each player's last failed check, plus a Logs tab of all attempts.
- Admin footer showing the running version, branch, and commit, with a changelog
  modal listing the latest GitHub Releases.
- `GET /api/version` endpoint exposing the build-stamped version, git sha, branch,
  and build time.
- `CHANGELOG.md`, a branching workflow (`docs/BRANCHING.md`), a contributor guide
  (`CONTRIBUTING.md`), and a PR template requiring a changelog entry.

### Changed

- Every `/admin` tab now uses the same card layout with clearer section headers.
- Install runbook sets the `CloneProd` `pcUser` credential at deploy time, so
  stage 35 no longer asks the player to enter it (and can't lock the admin
  account on a typo).
- Install runbook disables erasure coding (hpoc-only) before removing the 4th
  node, supporting the pre-canned 4-node Files + EC-X HPoC layout.
- Install runbook runs `Add AD users` as a fail-fast gate before the destructive
  node shrink, so a bad AD credential can't leave the cluster half-shrunk.
- Release workflow uses the matching `CHANGELOG.md` section as the GitHub Release
  notes, and stamps the Docker image with version metadata.
- Moved the headless launcher into the maintainer's private deploy kit; external
  operators use the Prism UI flow in `OPERATOR.md`.

### Fixed

- Checks no longer false-fail after a player re-creates a resource (image,
  subnet, project, category, user, policies, app): entities are re-resolved
  by name at check time instead of trusting a UUID remembered earlier.
- The install's node-shrink step only runs on a 4+ node cluster, so a smaller
  cluster no longer fails the deploy on a doomed node removal.
- Deployment is resilient to transient Prism API blips: a single hiccup during
  install no longer fails the whole deploy.
- Stage 12 (`create-vm`) auto-play now builds the 2-NIC VM on HPoCs whose
  routable subnet is named `secondary-<cluster>` (e.g. `secondary-DM3-POC013`)
  rather than bare `secondary`. The act matched the name strictly, so it found
  no secondary subnet and created a 1-NIC VM that failed CheckVM; a tolerant
  `isSecondarySubnet` matcher (same as the blueprint's) fixes it.
- Stage 8 (`create-project`) auto-play now actually adds `theprojectmanager` as
  Project Admin, so stage 12's Manage Ownership can set the VM owner. The act
  put the user straight into the plain `/projects` POST, which PC rejects with
  "Users/User groups not found" (the project lands in ERROR and the member is
  never added) — leaving stage 12 unpassable on a real cluster. It now registers
  the member via `/projects_internal` + a Project Admin ACP (the same recipe the
  blueprint uses for `thebadguy`), and the VM-owner PUT retries on the transient
  409 edit-conflict that follows the membership change.
- `Remove 4th host on HPoC` no longer stalls on a Files + EC-X cluster: it retries
  the remove-node precheck until Curator finishes un-coding the strips, instead of
  giving up on the first failure.
- AD endpoint username defaults to UPN (`administrator@ntnxlab.local`); WinRM Basic
  auth rejects the `DOMAIN\user` form, which made `Add AD users` fail with a
  misleading authentication error.

## [0.2.0]

Baseline release. See the git history for changes up to this point.

[Unreleased]: https://github.com/r0w/ntnx-infiltration-game/compare/v1.2.3...HEAD
[1.2.3]: https://github.com/r0w/ntnx-infiltration-game/compare/v1.2.2...v1.2.3
[1.2.2]: https://github.com/r0w/ntnx-infiltration-game/compare/v1.2.1...v1.2.2
[1.2.1]: https://github.com/r0w/ntnx-infiltration-game/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/r0w/ntnx-infiltration-game/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/r0w/ntnx-infiltration-game/compare/v1.0.4...v1.1.0
[1.0.4]: https://github.com/r0w/ntnx-infiltration-game/compare/v1.0.3...v1.0.4
[1.0.3]: https://github.com/r0w/ntnx-infiltration-game/compare/v1.0.2...v1.0.3
[1.0.2]: https://github.com/r0w/ntnx-infiltration-game/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/r0w/ntnx-infiltration-game/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/r0w/ntnx-infiltration-game/compare/v0.5.0...v1.0.0
[0.5.0]: https://github.com/r0w/ntnx-infiltration-game/compare/v0.4.3...v0.5.0
[0.4.3]: https://github.com/r0w/ntnx-infiltration-game/compare/v0.4.2...v0.4.3
[0.4.2]: https://github.com/r0w/ntnx-infiltration-game/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/r0w/ntnx-infiltration-game/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/r0w/ntnx-infiltration-game/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/r0w/ntnx-infiltration-game/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/r0w/ntnx-infiltration-game/compare/v0.2.1...v0.3.0
[0.2.0]: https://github.com/r0w/ntnx-infiltration-game/releases/tag/v0.2.0
