# Playbook Studio Qualified Examples

A curated library of sanitized, lint-clean, production-tested Ansible playbooks designed for **Playbook Studio** and **Semaphore UI**.

Every playbook in this folder:
- Uses `ansible_facts['...']` syntax, strict lowercase booleans (`true`/`false`), named `block:` sections, and FQCN module names (`ansible.builtin.*`, `community.docker.*`, `community.general.*`, `ansible.posix.*`).
- Includes `check_mode: false` on SSH reachability probes (`wait_for_connection`) and read-only discovery tasks so Semaphore **Dry Run** works cleanly.
- Uses non-interactive APT flags (`force_apt_get: true`, `force-confdef,force-confold`, `NEEDRESTART_MODE: "a"`, `async: 900`) and safe `ignore_unreachable: true` reboot handling.
- Automatically skips **TrueNAS SCALE** appliances (`/usr/bin/midclt` / `truenas` hostname) and any hosts listed in `exclude_hosts`.
- Sends **one combined summary notification** per run from `localhost` (instead of per-host spam), skipped cleanly when notification variables are unset.
- Fits within Playbook Studio's **16 KiB** per-example size limit so any file can be imported directly or selected as an AI style reference.

---

## Global Semaphore & Notification Setup

### Recommended Semaphore Environment Variables
Add these to your Semaphore **Environment** variable group for cleaner logs and faster multi-host SSH runs:

| Variable | Recommended Value | Purpose |
| :--- | :--- | :--- |
| `ANSIBLE_REMOTE_USER` | `ansible` | Default SSH user after bootstrapping with `ansible-create.yaml` |
| `ANSIBLE_SSH_ARGS` | `-o ServerAliveInterval=30 -o ServerAliveCountMax=3` | Keeps SSH sockets alive during long `dist-upgrade` tasks |
| `ANSIBLE_FORKS` | `15` | Parallel host execution concurrency |
| `ANSIBLE_DISPLAY_SKIPPED_HOSTS` | `false` | Hides `skipping: [host]` noise across larger inventories |
| `ANSIBLE_CALLBACK_RESULT_FORMAT` | `yaml` | Readable YAML task output in Ansible 13 / `ansible-core` 2.20+ |
| `ANSIBLE_PIPELINING` | `true` | Reduces SSH round-trips per task |
| `PYTHONWARNINGS` | `ignore:DSA is deprecated:UserWarning` | Silences Python `cryptography` DSA deprecation noise |

### Optional Combined Notifications (Gotify, ntfy, Pushover, Pushbullet, Apprise)
Playbook Studio maps your configured notification provider into Semaphore Extra Variables and Secrets. Leave notification variables unset to skip notifications cleanly:

| Provider | Extra Variables | Secrets | Notes |
| :--- | :--- | :--- | :--- |
| **Gotify** | `NOTIFY_URL` | `NOTIFY_TOKEN` | Base URL (e.g. `https://gotify.example.com`) + Application Token |
| **ntfy** | `NOTIFY_URL` | `NOTIFY_TOKEN` *(optional)* | Full topic URL (e.g. `https://ntfy.sh/my-topic`) + optional Access Token |
| **Pushover** | *(none)* | `NOTIFY_TOKEN`, `NOTIFY_USER` | Application API Token + Pushover User Key |
| **Pushbullet** | *(none)* | `NOTIFY_TOKEN` | Access Token |
| **Apprise** | `NOTIFY_URL` | *(none)* | Apprise API HTTP URL (e.g. `https://apprise.example.com/notify`) or service URL (e.g. `discord://...`, requires `apprise` CLI on controller) |

*(Optional: `NOTIFY_PROVIDER` can also be set to `gotify`, `ntfy`, `pushover`, `pushbullet`, or `apprise` to force a specific backend.)*

---

## Quick-Reference Playbook & Variable Matrix

| Playbook | Category | Required Variables | Optional Variables (with Defaults) |
| :--- | :--- | :--- | :--- |
| `ansible-create.yaml` | Bootstrap | `ANSIBLE_PUB_KEY` | `ANSIBLE_USERNAME` (`ansible`), `ANSIBLE_CONTROLLER_IPS` (`""`), `target_hosts` (`all`), `exclude_hosts` (`[]`) |
| `initial-setup-LXC.yaml` | Provisioning | *(None)* | `ANSIBLE_PUB_KEY` (`""`), `ANSIBLE_USERNAME` (`ansible`), `ANSIBLE_CONTROLLER_IPS` (`""`), `target_hosts` (`all`), `exclude_hosts` (`[]`) |
| `initial-setup-VM.yaml` | Provisioning | *(None)* | `ANSIBLE_PUB_KEY` (`""`), `ANSIBLE_USERNAME` (`ansible`), `ANSIBLE_CONTROLLER_IPS` (`""`), `NTP_SERVER` (`""`), `SECONDARY_NTP_SERVER` (`""`), `exclusive_local_ntp` (`true`), `target_hosts` (`all`), `exclude_hosts` (`[]`) |
| `initial-setup-PVE.yaml` | Provisioning | *(None)* | `APT_CACHE_HOST` (`""`), `APT_CACHE_PORT` (`3142`), `TARGET_TIMEZONE` (`""`), `NTP_SERVER` (`""`), `SECONDARY_NTP_SERVER` (`""`), `exclusive_local_ntp` (`true`), `target_hosts` (`all`), `exclude_hosts` (`[]`) |
| `harden-hosts.yaml` | Security | *(None)* | `DOCKER_PROXY_ALLOWED_IP` (`""`), `dry_run` (`false`), `target_hosts` (`all`), `exclude_hosts` (`[]`) |
| `deploy-docker.yaml` | Containers | *(None)* | `DOCKER_USER` (`""`), `target_hosts` (`all`), `exclude_hosts` (`[]`) |
| `deploy-crowdsec.yaml` | Security | `CROWDSEC_BRAIN_IP` | `CROWDSEC_LAPI_URL` (`""`), `update_brain` (`true`), `update_existing` (`false`), `force_reregister` (`false`), `deploy_new_vms_lxcs` (`false`), `install_bouncer_on_lxc` (`false`), `target_hosts` (`all`), `exclude_hosts` (`[]`) |
| `deploy-wazuh-agent.yaml` | Security | `WAZUH_MANAGER_IP` | `WAZUH_REGISTRATION_PASSWORD`, `WAZUH_ENROLLMENT_TOKEN`, `WAZUH_AGENT_VERSION`, `WAZUH_MAJOR_VERSION`, `WAZUH_TOKEN_ADDRESS`, `WAZUH_SSL_VERIFICATION` (`full`), `WAZUH_EXTRA_GROUPS`, `WAZUH_DISABLE_REPO` (`true`), `force_reconcile` (`false`), `sync_exact_groups` (`true`), `target_hosts` (`all`), `exclude_hosts` (`[]`) |
| `deploy-patchmon-agent.yaml` | Patching | `PATCHMON_URL`, `PATCHMON_API_KEY`, `PATCHMON_API_SECRET` | `target_hosts` (`all`), `exclude_hosts` (`[]`) |
| `patchmon-update.yaml` | Patching | `PATCHMON_URL`, `PATCHMON_API_KEY`, `PATCHMON_API_SECRET` | `DOCKER_EXCLUDE_HOSTS` (`""`), `include_phased_updates` (`true`), `reboot_pve` (`false`), `notify_when_up_to_date` (`true`), `exclude_hosts` (`[]`) |
| `update-apt-packages.yaml` | Patching | *(None)* | `auto_reboot` (`true`), `target_hosts` (`all`), `exclude_hosts` (`[]`) |
| `dockhand-update.yaml` | Containers | `DOCKHAND_URL`, `DOCKHAND_TOKEN` | `PLEX_URL`, `PLEX_TOKEN`, `target_envs` (`all`), `dry_run` (`false`), `allow_multi_batch_fallback` (`false`), `no_batch_fallback_stacks` (`[]`), `excluded_prefixes`, `target_hosts` (`all`) |
| `update-dockhand.yaml` | Containers | *(None)* | `docker_wait_timeout` (`120`), `target_hosts` (`all`), `exclude_hosts` (`[]`) |

*(All 13 playbooks also accept optional notification variables: `NOTIFY_URL`, `NOTIFY_TOKEN`, `NOTIFY_USER`, and `NOTIFY_PROVIDER`.)*

---

## Detailed Playbook Guide

### 1. Provisioning & Bootstrapping

#### `ansible-create.yaml`
Creates an automation user with passwordless `sudo` (`/etc/sudoers.d/<user>`, validated with `visudo -cf`) and installs an authorized SSH public key.
- **Required:**
  - `ANSIBLE_PUB_KEY` *(Secret/Extra Var)* — SSH public key to authorize.
- **Optional:**
  - `ANSIBLE_USERNAME` *(default: `ansible`)* — Target username.
  - `ANSIBLE_CONTROLLER_IPS` *(default: `""`)* — Optional IP/CIDR list for SSH `from="..."` key restriction (unrestricted if empty).
  - `target_hosts` *(default: `all`)*, `exclude_hosts` *(default: `[]`)*.

#### `initial-setup-LXC.yaml`
Standalone onboarding playbook for Debian/Ubuntu LXC containers. Installs baseline utilities (`curl`, `sudo`, `htop`, `btop`, `git`, `apt-transport-https`, `ca-certificates`, `gnupg`, `ufw`), optionally creates the automation user when `ANSIBLE_PUB_KEY` is provided, runs a full `dist-upgrade` + `autoremove`, and safely reboots if `/var/run/reboot-required` is set.
- **Required:** None.
- **Optional:**
  - `ANSIBLE_PUB_KEY` *(default: `""`)* — Skips user setup if unset.
  - `ANSIBLE_USERNAME` *(default: `ansible`)*, `ANSIBLE_CONTROLLER_IPS` *(default: `""`)*.
  - `target_hosts` *(default: `all`)*, `exclude_hosts` *(default: `[]`)*.

#### `initial-setup-VM.yaml`
Standalone onboarding playbook for Debian/Ubuntu VMs. Installs baseline utilities + `qemu-guest-agent` (on `kvm`/`qemu`), optionally creates the automation user (`ANSIBLE_PUB_KEY`), optionally configures Chrony NTP drop-in sources (`NTP_SERVER`), runs `dist-upgrade` + `autoremove`, and safely reboots on kernel/firmware updates.
- **Required:** None.
- **Optional:**
  - `ANSIBLE_PUB_KEY` *(default: `""`)*, `ANSIBLE_USERNAME` *(default: `ansible`)*, `ANSIBLE_CONTROLLER_IPS` *(default: `""`)*.
  - `NTP_SERVER` *(default: `""`)* — Primary NTP server IP/FQDN; skips Chrony configuration if unset.
  - `SECONDARY_NTP_SERVER` *(default: `""`)* — Optional fallback NTP server.
  - `exclusive_local_ntp` *(default: `true`)* — Comments out distro default `pool`/`server` lines in `/etc/chrony/chrony.conf` when `NTP_SERVER` is set.
  - `target_hosts` *(default: `all`)*, `exclude_hosts` *(default: `[]`)*.

#### `initial-setup-PVE.yaml`
Configures fresh Proxmox VE 8 (`bookworm`) and PVE 9 (`trixie`) nodes: disables enterprise Proxmox/Ceph repos, enables `pve-no-subscription` and Ceph `no-subscription` + `non-free-firmware`, installs baseline packages (`sudo`, `curl`, `htop`, `btop`, `git`, `chrony`, `tzdata`), optionally configures `apt-cacher-ng` (`99aptproxy` with `DIRECT` fallback), timezone, and Chrony NTP, and runs `dist-upgrade` **without auto-rebooting**.
- **Required:** None.
- **Optional:**
  - `APT_CACHE_HOST` *(default: `""`)*, `APT_CACHE_PORT` *(default: `3142`)* — Configures `/etc/apt/apt.conf.d/99aptproxy` only if `APT_CACHE_HOST` is set.
  - `TARGET_TIMEZONE` *(default: `""`)* — e.g. `America/New_York`; skipped if unset.
  - `NTP_SERVER` *(default: `""`)*, `SECONDARY_NTP_SERVER` *(default: `""`)*, `exclusive_local_ntp` *(default: `true`)* — Skipped if `NTP_SERVER` is unset.
  - `target_hosts` *(default: `all`)*, `exclude_hosts` *(default: `[]`)*.

---

### 2. Security & Agents

#### `harden-hosts.yaml`
Applies safe baseline hardening across Debian/Ubuntu hosts:
1. Enforces `PermitRootLogin prohibit-password` on Proxmox VE/PDM nodes (preserving cluster/migration safety) and `PermitRootLogin no` on other hosts via `/etc/ssh/sshd_config.d/00-ansible-hardening.conf` (validated with `sshd -t`).
2. On non-Proxmox hosts where UFW is currently `inactive`, scans active listening TCP/UDP ports (`ss`) + SSH ports (`sshd -T`), allows them, and enables UFW with incoming `deny`.
3. If Docker Socket Proxy (`:2375`) is listening and `DOCKER_PROXY_ALLOWED_IP` is set, installs a persistent `DOCKER-USER` `iptables` + `conntrack` systemd service (`docker-socket-firewall.service`) blocking external access to `:2375`.
- **Required:** None.
- **Optional:**
  - `DOCKER_PROXY_ALLOWED_IP` *(default: `""`)* — IP allowed to reach `:2375` (skips `:2375` lockdown if empty).
  - `dry_run` *(default: `false`)* — Runs discovery and logs proposed changes without modifying files or firewall rules.
  - `target_hosts` *(default: `all`)*, `exclude_hosts` *(default: `[]`)*.

#### `deploy-crowdsec.yaml`
Manages a distributed CrowdSec fleet centered on a **LAPI Brain** host:
- Automatically includes `CROWDSEC_BRAIN_IP` even when run against a subset inventory (via `add_host`).
- Updates the Brain via `https://install.crowdsec.net` (Debian 13 safe) and `cscli hub upgrade`, detects its `listen_uri`, cross-checks `cscli machines` & `cscli bouncers`, and auto-provisions missing machine passwords and `crowdsec-firewall-bouncer-iptables` API keys over SSH.
- Targets Proxmox VE nodes (`fulljackz/proxmox` + `journalctl` acquisition), Docker hosts, and any VMs/LXCs that already have CrowdSec installed; skips already-healthy hosts (`already_attached`) unless `update_existing: true`.
- **Required:**
  - `CROWDSEC_BRAIN_IP` *(Extra Var)* — IP of your central CrowdSec LAPI Brain VM/host.
- **Optional:**
  - `CROWDSEC_LAPI_URL` *(or `LAPI_URL`, default: auto-detected from Brain `listen_uri`)* — Override LAPI URL.
  - `update_brain` *(default: `true`)* — Upgrade CrowdSec Engine and hub on the Brain.
  - `update_existing` *(default: `false`)* — When `true`, also upgrades packages and hub collections on already-attached agents.
  - `force_reregister` *(default: `false`)* — Re-mints machine and bouncer credentials.
  - `deploy_new_vms_lxcs` *(default: `false`)* — Set `true` to also deploy onto non-PVE, non-Docker VMs/LXCs.
  - `install_bouncer_on_lxc` *(default: `false`)* — LXCs receive the log agent only by default.
  - `target_hosts` *(default: `all`)*, `exclude_hosts` *(default: `[]`)*.

#### `deploy-wazuh-agent.yaml`
Installs and enrolls `wazuh-agent` on **newly added / unenrolled hosts** (skipping hosts that already have `wazuh-agentd` and a non-empty `client.keys`, unless `force_reconcile: true`).
- Auto-detects whether the Wazuh Manager is **4.x** or **5.x** (using `production/5.x` repos and auto-minting a 2-hour `WAZUH_ENROLLMENT_TOKEN` on 5.x).
- Automatically computes Wazuh agent groups from architecture, OS, virtualization type, and role (`amd64`, `arm64`, `ubuntu`, `proxmox`, `ct`, `vm`, `host`, `docker`, `default`), pre-creates missing groups on the Manager, and syncs group membership via `agent_groups`.
- Disables the Wazuh APT/YUM repo afterward (`WAZUH_DISABLE_REPO: true`) so routine OS patching never upgrades agents ahead of the Manager.
- **Required:**
  - `WAZUH_MANAGER_IP` *(Extra Var)* — IP of your Wazuh Manager server.
- **Optional:**
  - `WAZUH_REGISTRATION_PASSWORD` *(Secret)* — 4.x `authd.pass` enrollment password, if enabled.
  - `WAZUH_ENROLLMENT_TOKEN` *(Secret)* — 5.x enrollment token override (auto-minted on the Manager if omitted).
  - `WAZUH_AGENT_VERSION`, `WAZUH_MAJOR_VERSION`, `WAZUH_TOKEN_ADDRESS`, `WAZUH_SSL_VERIFICATION` (`full`), `WAZUH_EXTRA_GROUPS`.
  - `WAZUH_DISABLE_REPO` *(default: `true`)*, `force_reconcile` *(default: `false`)*, `sync_exact_groups` *(default: `true`)*.
  - `target_hosts` *(default: `all`)*, `exclude_hosts` *(default: `[]`)*.

---

### 3. Patching & Container Updates

#### `deploy-patchmon-agent.yaml`
Installs and enrolls the PatchMon reporting agent across Linux hosts.
- **Required:**
  - `PATCHMON_URL` *(Extra Var)* — Base URL of your PatchMon instance (e.g. `https://patchmon.example.com`).
  - `PATCHMON_API_KEY`, `PATCHMON_API_SECRET` *(Secrets)* — PatchMon API credentials.
- **Optional:**
  - `target_hosts` *(default: `all`)*, `exclude_hosts` *(default: `[]`)*.

#### `patchmon-update.yaml`
Queries the PatchMon API (`/api/v1/api/hosts?include=stats`), filters out `stale` hosts, runs non-interactive `dist-upgrade` (with optional Ubuntu phased updates and temporary `apt-mark hold`/`unhold` for Docker packages on `DOCKER_EXCLUDE_HOSTS`), auto-reboots non-PVE hosts, triggers `patchmon-agent report`, and keeps Proxmox VE reboots manual by default (`reboot_pve: false`).
- **Required:**
  - `PATCHMON_URL` *(Extra Var)*, `PATCHMON_API_KEY` *(Secret)*, `PATCHMON_API_SECRET` *(Secret)*.
- **Optional:**
  - `DOCKER_EXCLUDE_HOSTS` *(default: `""`)* — Comma-separated hostnames (or list) where Docker Engine packages should be held during upgrades.
  - `include_phased_updates` *(default: `true`)* — Temporarily enables Ubuntu phased updates during `dist-upgrade`.
  - `reboot_pve` *(default: `false`)* — Enable via a Semaphore Survey variable or Task Override to run `serial: 1` rolling PVE reboots with graceful `qm`/`pct` guest shutdown.
  - `notify_when_up_to_date` *(default: `true`)*, `exclude_hosts` *(default: `[]`)*.

#### `update-apt-packages.yaml`
Standalone APT updater for environments without PatchMon. Runs `dist-upgrade` + `autoremove`, detects kernel/firmware/microcode/`rpi-eeprom` changes, and reboots safely when needed.
- **Required:** None.
- **Optional:**
  - `auto_reboot` *(default: `true`)* — Set `false` to patch without rebooting.
  - `target_hosts` *(default: `all`)*, `exclude_hosts` *(default: `[]`)*.

#### `deploy-docker.yaml`
Installs Docker CE (`docker-ce`, `docker-ce-cli`, `containerd.io`, `docker-buildx-plugin`) using an `/etc/apt/keyrings/docker.asc` `signed-by` repository and downloads the latest Docker Compose v2 binary directly from GitHub Releases.
- **Required:** None.
- **Optional:**
  - `DOCKER_USER` *(default: `""`)* — Non-root username to add to the `docker` group (only applied if set and the user exists on the host).
  - `target_hosts` *(default: `all`)*, `exclude_hosts` *(default: `[]`)*.

#### `dockhand-update.yaml`
Probes Docker hosts over SSH to skip powered-off environments, optionally checks Plex `/status/sessions` before touching Plex containers, and updates `:latest`/`-latest`/`:main` stacks and containers across all Dockhand environments:
- Deploys Git-backed stacks with `repullImages: true` via `POST /api/git/stacks/{id}/deploy-stream`.
- Deploys managed Compose stacks via `POST /api/stacks/{name}/deploy?env={eid}` (`respectPullPolicy: false`).
- Safely falls back to `batch-update` for single-container or untracked (`composePath: null`) stacks while protecting multi-container `depends_on` stacks.
- Verifies post-update container health (up to 120s for slow healthchecks) and lists pinned image updates separately.
- **Required:**
  - `DOCKHAND_URL` *(Extra Var)* — e.g. `http://192.168.1.20:3030`.
  - `DOCKHAND_TOKEN` *(Secret)* — Dockhand API bearer token.
- **Optional:**
  - `PLEX_URL` *(Extra Var)*, `PLEX_TOKEN` *(Secret)* — Skips Plex updates if active streams > 0.
  - `target_envs` *(default: `all`)*, `dry_run` *(default: `false`)*, `allow_multi_batch_fallback` *(default: `false`)*, `no_batch_fallback_stacks` *(default: `[]`)*, `excluded_prefixes` *(default: `['ix-', 'dockhand', 'docker-socket', 'dockerproxy', 'socket-proxy', 'hawser']`)*, `target_hosts` *(default: `all`)*.

#### `update-dockhand.yaml`
Updates `:latest` `dockhand` and `docker-socket-proxy` / `dockerproxy` containers over SSH using `community.docker.docker_compose_v2` (scoped to `services:`), avoiding dropping `:2375` mid-API-call.
- **Required:** None.
- **Optional:**
  - `docker_wait_timeout` *(default: `120`)* — Seconds to wait for updated containers to report healthy.
  - `target_hosts` *(default: `all`)*, `exclude_hosts` *(default: `[]`)*.

---

## Usage in Semaphore UI (Templates, Variable Groups & Surveys)

All playbooks are designed to be configured and run directly from **Semaphore UI** (or pushed automatically via Playbook Studio's **Configure in Semaphore** handoff):

1. **Dry Run Before Applying Changes:**
   When launching any template from Semaphore's **Run** dialog, toggle **Dry Run** on to execute reachability probes, package/update discovery, CrowdSec Engine cross-checks, and UFW port scans without modifying hosts. *(For `harden-hosts.yaml` and `dockhand-update.yaml`, you can also set `dry_run: true` in Extra Variables.)*

2. **Variable Group Layout (Extra Variables vs. Secrets):**
   Attach one shared **Variable Group** per project/environment (or let Playbook Studio create/update it):
   - **Extra Variables** (non-sensitive endpoints & settings):
     - `NOTIFY_URL` (e.g., `https://gotify.example.com` or `https://ntfy.sh/my-topic`)
     - `CROWDSEC_BRAIN_IP` (e.g., `192.168.1.10`)
     - `WAZUH_MANAGER_IP` (e.g., `192.168.1.30`)
     - `PATCHMON_URL`, `DOCKHAND_URL`, `PLEX_URL`, `APT_CACHE_HOST`, `NTP_SERVER`, `DOCKER_PROXY_ALLOWED_IP`
   - **Secrets** (encrypted in Semaphore):
     - `NOTIFY_TOKEN` *(and `NOTIFY_USER` for Pushover)*
     - `ANSIBLE_PUB_KEY`
     - `PATCHMON_API_KEY`, `PATCHMON_API_SECRET`
     - `DOCKHAND_TOKEN`, `PLEX_TOKEN`
     - `WAZUH_REGISTRATION_PASSWORD` / `WAZUH_ENROLLMENT_TOKEN`

3. **Scoping Targets Without Editing YAML:**
   - Use Semaphore's **Limit** field in the **Run** dialog to target a single host or group (e.g., `pve1` or `docker_hosts`), **or** set `target_hosts` in a template's Extra Variables / Survey.
   - Use `exclude_hosts` in Extra Variables (e.g., `exclude_hosts: ["appliance-1"]`) to skip specific hosts globally.

4. **Helpful Semaphore Survey Toggles (per Template):**
   - **`patchmon-update.yaml`**: Add a Survey variable `reboot_pve` (`false` / `true`) so scheduled runs stay manual-reboot for Proxmox while manual runs can trigger rolling `serial: 1` PVE reboots from the UI.
   - **`update-apt-packages.yaml`**: Add a Survey variable `auto_reboot` (`true` / `false`) to patch without rebooting during daytime windows.
   - **`deploy-crowdsec.yaml`**: Add a Survey variable `update_existing` (`false` / `true`) to choose between adding/repairing missing hosts vs. upgrading packages and hub collections across attached agents.
   - **`deploy-wazuh-agent.yaml`**: Add a Survey variable `force_reconcile` (`false` / `true`) when you want to re-sync groups on already-enrolled agents.