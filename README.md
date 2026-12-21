# Playbook Studio

<p align="center">
  <strong>A self-hosted visual workbench &amp; AI-assisted studio for crafting production-ready Ansible playbooks and deploying Semaphore UI &amp; Gitea stacks.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Status-Beta-E09132?style=flat-square" alt="Status: Beta">
  <img src="https://img.shields.io/badge/Ansible_Core-2.16+-EE0000?style=flat-square&logo=ansible&logoColor=white" alt="Ansible Core 2.16+">
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/FastAPI-Backend-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/BYO--AI-Ollama_|_LiteLLM_|_Open_WebUI_|_Claude_|_Gemini-E09132?style=flat-square" alt="BYO-AI">
  <img src="https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square" alt="License: MIT">
</p>

> [!WARNING]
> **Beta Notice:** Playbook Studio is in **beta**. Features, UI workflows, configuration schemas, and API endpoints are still evolving; expect rough edges and possible breaking changes. Test generated playbooks and stack deployments in a non-production environment first.

The tracked `.env` supplies a timezone for `dep-compose.yaml`; keep it limited to non-sensitive test configuration because changes to tracked files are not ignored. Other local `.env.*` files (except `.env.example`), application data, databases, private keys, and Python caches are ignored by Git. Environment files and those generated or sensitive files are excluded from Docker build contexts. Never put secrets in the tracked `.env` or `.env.example`.

Ignore rules do not remove previously tracked files from Git history or make tracked files private. Anyone who can clone a repository or its mirror can access its tracked history; use private repositories for private content. If credentials were ever committed, revoke or rotate them and separately address the affected history and mirrors.

<p align="center">
  <img src="images/main.png" alt="Playbook Studio Main Workbench" width="100%">
</p>

---

## Overview

**Playbook Studio** is a self-hosted automation workbench that streamlines authoring, linting, testing, and maintaining Ansible playbooks. Built from real-world homelab and production deployments, it eliminates common automation failure modes—such as interactive APT prompts, dropped WAN sockets, broken reboot rescue logic, and Cloudflare WAF blocks—before playbooks ever hit your servers.

Beyond playbook authoring, Playbook Studio includes a built-in **stack deployment engine** that can probe target machines over SSH, provide console bootstrap commands when OpenSSH is missing on fresh VMs/LXCs, deploy **Semaphore UI** and **Gitea** stacks directly to remote Docker hosts, and scan multi-VLAN networks for local AI servers and hypervisors.

---

## Visual Workflow & Interface Tour

### 1. Main Workbench
The interface features an industrial 3-zone layout: an Apprise-style session manager on the left with safe Git deletion, a guided step builder and continuous refinement chat in the center, and a live YAML editor with a real-time linter on the right.

<p align="center">
  <img src="images/main.png" alt="Playbook Studio Workbench" width="95%">
</p>

---

### 2. Guided 4-Step Playbook Builder

```text
[1. Idea & Targets] ──▶ [2. Specific Requirements] ──▶ [3. Ansible / Semaphore Setup] ──▶ [4. Review, Lint & Push]
```

- **Step 1 (Idea & Targets)**: Describe your playbook goal in plain English. The studio parses mentioned hostnames, suggests inventory groups, and auto-generates a clean filename.
- Editing the filename updates the filename in the repository path; editing the path updates the filename field.
- Choose an inventory group or add one, and expand the host list to add, edit, or remove hosts. Starter ideas are available when the description is empty.
- **Step 2 (Specific Requirements)**: AI-driven toggles let you configure reachability probes, non-interactive APT parameters, firmware/kernel detection, and Cloudflare-safe headers without writing manual boilerplate.

<p align="center">
  <img src="images/specifics.png" alt="Step 2 - Specific Requirements" width="85%">
</p>

- **Step 3 (Ansible / Semaphore Prerequisites)**: Review the AI-generated prerequisites, variables, and inventory before running. The generated checklist may be incomplete; verify it against the playbook. Guided mode includes a connection test.

<p align="center">
  <img src="images/ansible.png" alt="Step 3 - Ansible / Semaphore Setup" width="85%">
</p>

- **Step 4 (Review, Lint & Push)**: Inspect the generated playbook, verify compliance against production guardrails, and commit directly to your Git repository or download the `.yml` file.
- Stop a pending AI generation from the builder or header. Studio cancels its request, although the AI provider may continue processing it. Additional next-step guidance can be disabled for the two guided/manual modes in Settings.

In **Do it all for me** or **Hold my hands**, push the current YAML to Git and select **Configure in Semaphore**. Studio verifies the branch contents, suggests the default project when it can identify one, and lets you select an existing inventory or create one from Step 1 hosts. Review the extra/environment variables and optionally select saved notification secrets; their values are not displayed. The suggested variable names are not guaranteed to match the playbook. Add other secrets in Semaphore.

Review and approve the proposed repository, inventory, variable-group and task-template changes before applying them. Existing resources are reused where possible; changes require approval. Studio preserves other variables and template variable groups, but cannot compare existing secret values. If an operation fails, some changes may already have succeeded; review again before retrying. Studio does not start a task or add schedules, and existing Semaphore schedules and integrations remain active. Review the resulting template and any triggers before running. **Tell me what to do** provides manual Semaphore steps; selecting Semaphore's **Skip — I only use Ansible CLI** skips the integrated handoff. Git setup is independent, so CLI users can still push playbooks to Git.

In Settings, **Network Host Discovery** scans subnets after Getting Started and shows the saved host count. **View / Edit Hosts** displays discovered ports and roles and lets you edit names and notes or remove entries. Rescans merge discoveries with saved hosts, retain names and notes, and keep hosts not found in the latest scan; removed hosts can reappear when discovered again. The last scanned CIDRs and saved hosts remain local until **Restart Setup**. Port-based service names are possibilities, not verified identities; custom ports and firewalled services may be missed.

In Step 1, **Show scanned SSH hosts** loads saved SSH suggestions and also lets you scan subnets. Selecting a host adds it only to the current playbook; an open SSH port does not verify access or suitability.

<p align="center">
  <img src="images/review.png" alt="Step 4 - Review and Export" width="85%">
</p>

---

### 3. Real-Time Editor & Guardrail Linter
The right-hand pane provides tabbed access to the playbook YAML and generated inventory definitions. A live background linter checks for syntax errors, deprecations, and custom production guardrails as you type. Select a finding with a line number to open and highlight that line in the playbook; findings without a reliable playbook location are not clickable.

Playbook and chat changes save automatically to Studio's local session storage; **Save Session** above the editor saves immediately. The status shows pending saves or errors. Avoid editing the same playbook in multiple tabs or devices at once: later saves can overwrite earlier changes. Saving a session does not push it to Git or train an AI model.

Generate, chat refinement, and **Refine Lint Findings** send the current playbook to the configured AI provider; check it for sensitive information first. Before replacing YAML, Studio shows the AI's explanation and lets you inspect the proposed playbook. The explanation is not independently verified and may omit changes; review the YAML, variables, and behavior before approving or pushing to Git. The AI is asked to preserve existing behavior and variables, but this is not guaranteed. You can resize the chat area and proposed-YAML view, and adjust app-wide font size in Settings.

When other imported playbooks are available, each generation or refinement request offers an optional style-example selection. Nothing is selected automatically; preview the full YAML and check for secrets before sending. Select at most three examples, up to 16 KiB each and 32 KiB combined. They are sent to the configured AI provider for that request only, not used to train the model. Studio asks the AI to treat examples as untrusted style references, but cannot guarantee compliance.

Refinement shows an indeterminate indicator and live status when the provider exposes it, including thinking or receiving output; no percentage is estimated. Studio does not display provider-marked reasoning, though model output may still include it. Models and providers vary in what they report, so the status may remain at waiting; Studio does not enable thinking or change model settings. If a provider explicitly reports streaming is unsupported, Studio reports that it is using a standard response instead. Review remaining lint findings after refinement; an AI fix is not guaranteed. When complete lint checks show that identifiable rules were cleared, you can approve remembering their identifiers for future AI prompts. This does not retrain the model or guarantee compliance. No playbook text is saved as a lesson. Use **Remembered lint rules** to view or clear them; restarting setup clears them too.

<p align="center">
  <img src="images/playbook-yaml.png" alt="Playbook YAML Editor" width="75%">
</p>

---

### 4. Getting Started Wizard, Guided Tour & Host/AI Discovery
Fresh installs open automatically to the 6-section Getting Started Wizard (`1. Automation Mode & Initial Admin Credentials` → `2. Semaphore UI` → `3. Gitea/GitHub` → `4. Playbook Storage & CLI Inventory` → `5. Multi-VLAN Scanner` → `6. Deploy & Provisioning Window`), accompanied by a non-blocking step-by-step guided tour. Its shared network scanner probes common ports for SSH, Proxmox, Docker, Portainer, Dockge, Dockhand, Semaphore, Gitea, web services, and local AI servers, with HTTP fingerprints where available. SSH indicates only a potential Ansible target; it does not establish that Ansible is installed.

**Start Over** is available during and after Getting Started. It clears local setup settings, stored secrets, discovered hosts, remembered lint rules and the managed SSH key, but preserves saved playbooks. Recover the managed key first if existing hosts still need it. You can optionally select verified failed Docker, Proxmox LXC or TrueNAS deployments for cleanup; successful and unselected deployments are not removed. Deleting verified deployment-managed data requires a separate confirmation; removing an LXC always deletes its root disk. Repositories and installed authorized keys are not deleted.

Start Over is intended for retrying failed installations. When Studio has recorded a successful deployment, it advises against resetting a working service and reminds you that removing its service and folders is a separate manual operation. A recorded result is not a current health check and does not guarantee completion of manual setup. Older deployment details without a recorded outcome are shown as unverified, not assumed successful.

Review the listed resources and back up data before confirming. In **Do It All For Me** mode, approving data deletion also permits removal of verified Docker deployment folders created by Studio, including their contents. Ownership is recorded only for newly created folders; older, pre-existing, reused, unverified and TrueNAS host folders are preserved. In **Hold My Hands** and **Tell Me What To Do**, host folders are always preserved; inspect and remove unwanted folders manually. Automatic folder cleanup requires target-host `realpath`, `stat`, `find`, util-linux `mountpoint`, and GNU `rm`, and refuses folders used by other containers or containing mount points. Docker and Proxmox cleanup may require SSH credentials; TrueNAS cleanup uses its saved API credentials. If verification or cleanup fails, settings are preserved, although earlier selected resources may already have been removed. Interrupted operations require manual inspection of the target and any ongoing remote jobs; they cannot be automatically cleaned up. A successful reset discards all cleanup records, including unselected and interrupted ones. Settings changes can be saved or cancelled; navigating away with unsaved changes prompts for confirmation.

<p align="center">
  <img src="images/getting-started.png" alt="Getting Started Wizard" width="90%">
</p>

---

### 5. BYO-AI Settings, Token/Key Recovery & Service Health
Connect your own AI backend (Open WebUI, Ollama, LiteLLM, Google Gemini, or Anthropic Claude) with encrypted local secret storage and an inline **Open WebUI Key Steps** guide. Manage your app-encrypted **Default Ansible SSH Key** (`Generate / Verify`, `Copy Public Key`, `Recover Private Key`), recover stored Git/Semaphore tokens, run **Auto-Configure** or **Setup / Verify Repo**, and monitor live **Semaphore** & **Gitea** health pills from the topbar with one-click recovery diagnostics.

Save the selected AI provider, endpoint and key, then use **Load Models** to choose an available model or enter its ID manually. Gemini and Anthropic have separate encrypted keys; OpenAI-compatible keys are stored separately per API base URL. Switching services restores its saved key after saving settings. An existing single AI key is assigned to the service selected when the upgraded app first loads it; verify that selection before upgrading. Restarting setup removes all saved AI keys. Gemini model discovery filters for `generateContent` support; providers may still list models unsuitable for text playbooks, and some OpenAI-compatible servers may not support model listing.

The recovery API exposes stored tokens and managed keys to the signed-in administrator; restrict access to the application and its data. In Settings, **Import from Gitea** lets you select YAML playbooks from the configured repository and branch without modifying remote files or overwriting local paths. Use **Tags** beside a saved playbook, or **Review Playbooks & Tags** in Settings, to add or edit local-only tags; filter them using the sidebar. Tags do not change Git tags or Gitea metadata. **Edit** opens a playbook's YAML editor; save the session locally and use **Push to Git** separately to update the repository.

Deleting a playbook offers local-only deletion or, for a playbook marked as pushed, deletion from the configured Git repository and branch. Git deletion requires a second confirmation showing the target and creates a commit; if Git deletion cannot be confirmed, Studio keeps the local playbook. Git history is not erased.

Notification settings include Gotify, ntfy, Apprise, Pushbullet, and Pushover. URLs and credentials are encrypted at rest; changing provider clears the previous provider's saved notification configuration. Saved URLs are visible in Settings and returned by the settings API. Some URLs contain webhook credentials, so restrict access to the application. These choices provide context for AI-generated playbooks, not a built-in notification sender: inspect generated code and configure the required variables and secrets before use. Pushbullet and Pushover delivery has not been verified end to end.

For existing Semaphore and Gitea services, Getting Started provides token fields, creation guidance, and connection-test buttons beside each existing-service choice. Save the wizard configuration before testing connections; the tests remain available in Settings for other deployments. The Semaphore health indicator checks its ping response, not installation or authentication; use Test Semaphore to check the API token. Tokens are encrypted in Settings, not stored in the wizard state; deployment passwords are not saved. Wizard edits survive changes to its deployment choices while the page remains open, but are not persisted until saved. Test Git checks Gitea authentication or reachability; for GitHub it checks token authentication when provided and read access to any configured repository. It does not verify GitHub write permissions. Setup / Verify Repo creates repositories on Gitea; create GitHub repositories on GitHub.

The playbook builder shows a reminder when the selected notification provider lacks required saved settings. The reminder does not test delivery. Notification Settings links to each provider's setup documentation, including self-hosted options.

<p align="center">
  <img src="images/settings.png" alt="Settings Page" width="90%">
</p>

---

## Core Capabilities

- **Proxmox LXC Provisioning & Automated Stack Deployment Engine**:
  - **Proxmox VE LXC Provisioning**: Connects to your Proxmox VE host over SSH (`pct create`, `pveam`, `pvesh`, `pvesm`), provisions Debian 12 LXCs with optional VLAN tags (`tag=<vlan>`), DHCP or static IP/gateway, and installs **Semaphore UI** (SQLite + `systemd`) or **Gitea** (SQLite + `systemd`) natively.
  - **Pre-configured `ansible` Automation User**: Automatically installs `openssh-server` and `sudo` in newly provisioned LXCs, creates the `ansible` user with passwordless `sudo`, and installs Playbook Studio's managed Ed25519 public key.
  - **Proxmox Notes & Live Streaming Console**: Streams real-time `[CHECK]` and `[STEP]` progress (`POST /api/stack/deploy/stream`), supports sequential **Deploy Both (Semaphore + Gitea)** without CTID/template collisions, and populates Proxmox LXC **Notes** with app logos, new-tab Web UI links, and service commands.
  - **Docker Support**: Deploys Semaphore and Gitea over SSH to Docker hosts with HTTP health polling. TrueNAS Apps deployment is coming soon.
- **Full `Do it all for me` Auto-Configuration**:
  - Uses your unified initial app admin credentials to initialize Semaphore and Gitea, generates & Fernet-encrypts a default Ed25519 SSH keypair, mints Semaphore API & Gitea PAT tokens, creates your private Gitea repository (customizable name, default `ansible-playbooks`), and automatically registers both the SSH key and Gitea repository inside Semaphore's project.
  - Includes **Auto-Configure** (with double confirmation before rotating existing keys/tokens), **Setup / Verify Repo** (with existence check), **Recover Tokens**, and **Recover Private Key** modals in Settings.
- **Dashboard Service Health & Recovery**:
  - Live **Sem** and **Gitea** status pills in the topbar (`OK` / `Down` / `Not set`) with a clickable recovery modal showing error details and copyable `pct` / `docker compose` commands.
- **SSH Prober & Console Recovery Guide**:
  - Probes port 22 and SSH authentication; if closed, displays exact console commands for Proxmox LXC (`pct enter`) and Debian/Ubuntu VMs.
- **Multi-VLAN Host & Verified Local AI Discovery**:
  - Probes TCP subnets and performs HTTP fingerprinting to distinguish **Proxmox VE (`8006`)**, **TrueNAS SCALE (`80`/`443`)**, **Docker (`2375`/`2376`)**, **Ollama (`11434`)**, **Open WebUI (`3000`)**, **LiteLLM (`4000`)**, and **LocalAI/vLLM (`8000`)**—preventing non-AI services on `:3000`/`:4000`/`:8000` from being misidentified as AI backends.
  - Includes 1-click **Use as AI** (auto-filling `'ollama'` for Ollama vs. prompting for `sk-...` for Open WebUI) and **Sem / Gitea Host Picker** buttons.
- **No AI Lock-In (BYO-AI)**:
  - **OpenAI-Compatible**: Seamlessly connects to local **Open WebUI**, **Ollama**, **LiteLLM**, **LocalAI**, or commercial APIs like **OpenAI** and **OpenRouter**. Automatically normalizes URLs (e.g., auto-appending `/api` for Open WebUI or `/v1` for Ollama).
  - **Google Gemini**: Direct integration with `gemini-2.5-pro` and `gemini-2.5-flash`.
  - **Anthropic Claude**: Direct integration with `claude-sonnet-4-5` and `claude-opus-4-5`.
- **3-Tier Automation Modes**:
  - `Do it all for me`: Assists with stack and repository setup and prepares Semaphore changes for approval after a Git push.
  - `Hold my hands`: Guides the same playbook handoff step by step, with connection tests and review.
  - `Tell me what to do`: Provides YAML and manual Semaphore setup instructions.
- **Deterministic Homelab Guardrails**: Built-in linter enforcing hard-learned reliability patterns (strict booleans, named blocks, fact deprecation protection, and Cloudflare WAF headers).

---

## Fresh Host Bootstrap / SSH Recovery

If the wizard detects that port 22 is closed on a target machine, run the appropriate command on the server console:

### Proxmox LXC Container (from Proxmox Host Shell)
```bash
pct enter <CONTAINER_ID>
apt update && apt install -y openssh-server sudo curl && systemctl enable --now ssh
```

### Debian / Ubuntu VM or Bare Metal (from Server Console)
```bash
sudo apt update && sudo apt install -y openssh-server curl && sudo systemctl enable --now ssh
```

Once running, click **Probe SSH on Host** in the wizard to verify connectivity and proceed with automated deployment.

---

## Production Guardrails

The internal linter runs automatically on keystroke and before Git operations:

| Rule Code | Severity | Description |
| :--- | :--- | :--- |
| `injected-facts` | **Warning** | Flags top-level `ansible_*` variables and enforces `ansible_facts['...']` syntax for Ansible 2.24+ compatibility. |
| `dry-run-reachability` | **Warning** | Flags `wait_for_connection` tasks missing `check_mode: false` (which causes Semaphore `--check` Dry Runs to skip reachability). |
| `apt-exclude-unsupported` | **Error** | Flags unsupported `exclude:` options on `ansible.builtin.apt` and guides you to use `apt-mark hold/unhold` inside a `block`/`always`. |
| `reboot-unreachable` | **Warning** | Ensures `ansible.builtin.reboot` has `ignore_unreachable: true` so failed reboots don't bypass error handlers. |
| `cloudflare-user-agent` | **Warning** | Enforces custom `User-Agent` headers on HTTPS `uri` tasks to prevent Cloudflare WAF Error 1010 blocks. |
| `folded-multiline-alert` | **Warning** | Flags `>-` scalar folded block formatting in notifications, enforcing `\|-` so alert line breaks are preserved. |
| `proxmox-root-ssh` | **Warning** | Prevents applying `PermitRootLogin no` to Proxmox VE hosts (which breaks cluster corosync & PDM migrations; enforces `prohibit-password`). |

---

## Deployment Options

### Option 1: Docker Compose (Recommended)

The app runs as UID/GID `10001`, with a read-only container filesystem, a writable `/data` mount and temporary `/tmp`. It requires an initial local administrator password. Authentication does **not** encrypt traffic: use HTTPS through a trusted reverse proxy, set `PS_SECURE_COOKIES=true`, and restrict network access. Do not expose the HTTP port directly to untrusted networks.

1. Create a new, empty directory for the Compose file and its private bind-mount directory:
   ```bash
   mkdir playbook-studio
   cd playbook-studio
   mkdir -m 700 data
   ```

2. Save this as `compose.yaml` in that directory:

   ```yaml
   services:
     playbook-studio:
       image: nighthawkatl/playbook-studio:v0.1.0
       container_name: playbook-studio
       restart: unless-stopped
       read_only: true
       cap_drop:
         - ALL
       security_opt:
         - no-new-privileges:true
       tmpfs:
         - /tmp
       ports:
         - "8420:8420"
       environment:
         PS_DATA_DIR: /data
         PS_ADMIN_USERNAME: ${PS_ADMIN_USERNAME:-admin}
         PS_ADMIN_PASSWORD: ${PS_ADMIN_PASSWORD:-}
         PS_ADMIN_PASSWORD_FILE: ${PS_ADMIN_PASSWORD_FILE:-}
         PS_SECURE_COOKIES: ${PS_SECURE_COOKIES:-false}
       volumes:
         - ./data:/data
   ```

   `./data` is a host bind mount relative to the Compose file. The container's `/data` holds the database, encryption key, and other persistent application data. The container process must be able to read and write it as UID/GID `10001`; creating the host directory before starting avoids Docker creating it with incompatible ownership.

3. Choose **one** bootstrap method for the local administrator. The password must be at least 12 characters. `PS_ADMIN_USERNAME` defaults to `admin`; set it before the first start to choose a different username. Do not set both password sources.

   **Option A — password file (recommended):** Create the file inside the empty data directory; never commit it.
   ```bash
   umask 077
   read -r -s -p "Initial administrator password: " password; echo
   printf '%s\n' "$password" > data/.bootstrap-password
   unset password
   sudo chown 10001:10001 data data/.bootstrap-password
   PS_ADMIN_USERNAME=admin PS_ADMIN_PASSWORD= PS_ADMIN_PASSWORD_FILE=/data/.bootstrap-password PS_SECURE_COOKIES=true docker compose up -d
   ```
   Change `admin` in the command if you want another initial username. The file path is **inside the container**; the file itself is `./data/.bootstrap-password` on the host. After confirming sign-in works, remove the host file (for example, `sudo rm data/.bootstrap-password`).

   **Option B — username and password environment variables:** This avoids a password file, but the password may be visible through container inspection and inherited by the Compose process. Use a protected file when possible.
   ```bash
   sudo chown 10001:10001 data
   read -r -p "Initial administrator username [admin]: " username
   read -r -s -p "Initial administrator password: " password; echo
   PS_ADMIN_USERNAME="${username:-admin}" PS_ADMIN_PASSWORD="$password" PS_ADMIN_PASSWORD_FILE= PS_SECURE_COOKIES=true docker compose up -d
   unset username password
   ```
   After confirming sign-in works, recreate the container without the bootstrap password in its environment:
   ```bash
   PS_ADMIN_PASSWORD= PS_ADMIN_PASSWORD_FILE= PS_SECURE_COOKIES=true docker compose up -d --force-recreate
   ```

   These settings initialize the account only once. The stored password hash is retained in `studio.db`; changing the environment variables or password file later does not change the account.

   **Upgrading:** Do not create a replacement directory over existing data. Back up the entire existing data directory, including `.secret.key`, first. Existing root-owned data must be manually migrated to UID/GID `10001`, including the database and key. For example, after checking that `data` is the correct directory, an administrator can run `sudo chown -R 10001:10001 data`. This changes ownership of everything under that path; review it before running the command. The application never automatically changes ownership of existing data. The bootstrap password initializes the new account without deleting existing playbooks or settings.

4. Open the HTTPS address of your reverse proxy and sign in. The public `/api/health` endpoint is available without a session. Sessions expire after 12 hours. Failed logins are limited per client address; a reverse proxy may cause clients to share a limit.

For a later release, change the image tag, run `docker compose pull` and `docker compose up -d` on the host. Back up data before upgrades; Studio does not update its own container. To build from source instead, clone the repository and use its `compose.yaml` with `docker compose up -d --build`.

To reset the password, run `docker compose exec -it playbook-studio python -m app.auth reset`. This prompts locally and revokes existing sessions without deleting application data.

#### Deploying Semaphore or Gitea to a Docker host

The Getting Started Docker deployment action connects to the target over SSH. These target-host folders are separate from Playbook Studio's own `/data` bind mount:

| Service | Default directory on the target host | Files and data |
| :--- | :--- | :--- |
| Semaphore | `/opt/semaphore` | `compose.yaml` and the `data` bind-mount directory |
| Gitea | `/opt/gitea` | `compose.yaml` and the `data` bind-mount directory |

For each service, enter an absolute deployment folder path on its Docker host. The SSH user must be able to create and write that folder and run Docker and Compose **without an interactive sudo prompt**. Studio creates `compose.yaml` and the `data` bind-mount directory there; it does not need the folder mounted into the Studio container. It never overwrites an existing Compose file. A new bind-mount deployment requires an empty data directory. The Semaphore Compose file contains administrator credentials and is created with restricted permissions.

**Probe SSH on Host** also tests whether the SSH user can create and write temporary files and directories in the Docker deployment folder. It removes the temporary items afterward. If the folder does not exist, the probe tests its nearest existing parent and reports that the folder still needs to be created; it does not guarantee deployment will succeed. This does not test Docker access or the service container's permissions on its data directory.

During Docker deployment, Studio creates missing folders if the SSH user is permitted to do so. It runs a temporary container from the service image to check data storage access. The check may pull the image and requires Docker and Compose; it fails with guidance rather than changing host-folder ownership or ACLs. Studio starts new deployments from an in-memory Compose configuration and writes `compose.yaml` only after the container starts, so a failed start does not leave a file blocking retry. On failure, Studio stops and attempts to remove only containers verified as belonging to that failed attempt. If a probe container cannot be removed but is verified stopped, retry can continue; if it cannot be verified stopped, Studio blocks the retry. Data and volumes are preserved.

If the bind-mount check or startup fails with a permission error, you can explicitly retry using a new Docker-managed volume instead once cleanup is verified. Its data is stored in Docker's volume location, not the selected host folder; the new volume starts empty, and existing host data is not copied or changed. A stopped service container that cannot be removed can still reserve its name and block retry; inspect it before proceeding. The Gitea volume check uses its startup user; Gitea prepares its own directories on startup.

The default web ports are **10000** for Semaphore and **10001** for Gitea; they remain editable and may already be in use. Studio does not stop unrelated containers to free ports. In **Do it all for me** mode, Docker deployment attempts to initialize the services and reports failure if automatic setup cannot be verified. In **Hold my hands** mode, finish setup and token creation in the service UI.

If a supported Studio Compose file already exists, you can review its path, port and storage type and explicitly retry it unchanged by selecting its existing port. The review expires after ten minutes and is invalidated if the file, target or requested port changes. Only a stopped container matching that deployment can be restarted; active or unrelated containers are left alone. If you request a different port or the existing bind mount fails its storage check, Studio can offer a separately confirmed replacement in `compose.playbook-studio.yaml`. The original file and data remain untouched; only verified matching stopped containers are removed. A new Docker-managed volume starts empty without copying the old bind-mounted data; an existing Studio-managed volume is reused. Studio uses the replacement for subsequent updates and reviews it first on retry. If removal or replacement fails, inspect the reported files and containers before retrying. Studio refuses unrecognized or conflicting Compose files.

On the target host, check the selected user's effective access with:

```bash
id
docker info >/dev/null
docker compose version
```

The user must also be able to connect over SSH, and `curl` and `base64` must be available on the target. An administrator can prepare the chosen directory with ownership and permissions for the SSH user. Inspect and back up any existing directory before changing ownership. Ensure each service's data directory is writable by its container user; the generated Gitea Compose configuration uses UID/GID `1000`. Studio does not automatically change ownership.

Access to the Docker daemon is highly privileged and commonly equivalent to root access. Grant it only to trusted users. The deployer runs Docker commands as the SSH user and does not automatically elevate them with sudo.

#### Deploying to TrueNAS Apps

TrueNAS Apps deployment is temporarily unavailable in Getting Started while it is being tested. Existing services can still be connected, and previously recorded failed deployments can still be reviewed for cleanup.

When enabled, the TrueNAS deployment option uses its HTTPS WebSocket API rather than SSH. It creates Gitea from the community catalog and Semaphore as a custom app, using unique `playbook-studio-...` app names to identify deployments. TrueNAS 25.10 and 27 use the WebSocket API; this integration still requires testing on actual installations of both versions.

Use an HTTPS URL with a certificate trusted inside the Studio container and a user-linked TrueNAS API key. Grant the account the necessary Apps and catalog permissions, plus read access to pools, disks, datasets and filesystem paths. Creating Gitea directories in Do It All For Me also requires filesystem write access. API keys are encrypted in Studio and associated with the chosen TrueNAS URL and user. They provide privileged access and bypass the account's two-factor authentication; do not send them over HTTP.

Storage discovery is read-only and suggests datasets based on identifiable data disks. Mixed or unidentified media are labelled accordingly; detection is not guaranteed. Select an existing empty host directory under `/mnt` for Semaphore. For Gitea, select an existing parent directory: in Do It All For Me, Studio creates missing `config`, `data` and `postgres` subdirectories; in guided modes, create them first. Existing subdirectories must be empty. New directories use TrueNAS's default creation permissions and may need permission changes for the container users. Studio does not change existing ownership or ACLs. Back up existing data and do not select directories containing data to retain.

After deployment, finish Gitea administrator setup and create its personal access token. Studio attempts Semaphore setup in Do It All mode; verify its token and project or create a token manually. Enter any missing tokens in Studio. Manage app updates and recovery in TrueNAS Apps; Studio's automatic updates are disabled for these deployments. If a deployment fails after the app is created, inspect TrueNAS Apps before retrying.

---

### Option 2: Proxmox LXC / Native Linux

Run on any clean Debian 12/13 or Ubuntu 22.04/24.04 instance:

```bash
git clone https://gitea.dom-pr.com/NightHawk-ATL/playbook-studio.git /opt/playbook-studio
cd /opt/playbook-studio
sudo bash install-lxc.sh
```

This sets up a dedicated system user, creates an isolated Python virtual environment, installs system dependencies (`git`, `curl`, `sshpass`, `ansible-lint`), and registers a persistent `systemd` service (`playbook-studio.service`).
The installer prompts for an initial administrator password and stores its bootstrap file with restricted permissions, or accepts an existing readable absolute path via `PS_ADMIN_PASSWORD_FILE`. Remove the bootstrap file after a successful sign-in. Existing data must already be writable by the `playbookstudio` user; migrate ownership manually if necessary. Configure HTTPS and `PS_SECURE_COOKIES=true` in a systemd service override for production.

Reset the password from `/opt/playbook-studio` using `sudo -u playbookstudio env PS_DATA_DIR=/var/lib/playbook-studio /opt/playbook-studio/venv/bin/python -m app.auth reset`.

---

### Option 3: TrueNAS SCALE Custom App

1. In TrueNAS SCALE, navigate to **Apps** &rarr; **Discover Apps** &rarr; **Custom App**.
2. Select `nighthawkatl/playbook-studio:v0.1.0` (or build the repository yourself).
3. Configure **Web Port**: `8420`.
4. Add **Storage Volume**:
   - Host Path: `/mnt/tank/apps/playbook-studio` &rarr; Container Path: `/data`.
5. Ensure the host directory and password file are readable and writable as UID/GID `10001`; configure `PS_ADMIN_PASSWORD_FILE` and HTTPS as described above. Deploy and access through your HTTPS reverse proxy.

---

## Configuration Reference

### Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `PORT` | `8420` | Web server listening port |
| `PS_DATA_DIR` | `/data` | Directory where SQLite database and encryption keys are stored |
| `PS_SECRET_KEY` | *(Auto-generated)* | 32-byte base64-encoded Fernet key used to encrypt API tokens at rest |
| `PS_ADMIN_USERNAME` | `admin` | Initial administrator name, used only when creating the account |
| `PS_ADMIN_PASSWORD_FILE` | *(none)* | Path to the initial password file, readable by the service user |
| `PS_ADMIN_PASSWORD` | *(none)* | Alternative initial password; do not set alongside the password file |
| `PS_SECURE_COOKIES` | `false` | Set to `true` when accessed through HTTPS |
| `PS_VERSION` | `development` | Build version, supplied automatically by the release image build |
| `TZ` | `America/New_York` | Container system timezone |

### Secret Storage Architecture

Playbook Studio encrypts all external API tokens (AI keys, Git personal access tokens, Semaphore bearer tokens, and notification webhooks) in a local SQLite database (`studio.db`) using **AES-128-CBC with HMAC authentication (Fernet)**.

- **Automatic Key Generation**: If `PS_SECRET_KEY` is not explicitly set, a cryptographically secure key is generated upon first boot and stored in `/data/.secret.key` with restricted `0600` permissions.
- **Administrator Authentication**: A salted scrypt password hash and hashed session tokens are stored in the database. Back up the database and key together, protect access to backups, and keep the host and administrator account secure.
- **Manual Key Specification**: To manage your key externally via a password manager:
  ```bash
  python3 -c 'import secrets, base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())'
  ```

---

## Connecting Your AI Backend

Navigate to **Settings** &rarr; **BYO-AI Provider**:

### Open WebUI (Local Models)
- **AI Flavor**: `OpenAI-Compatible`
- **API Base URL**: `http://<OPEN-WEBUI-IP>:3000/api`
- **Model Name**: Exact model tag loaded in your instance (e.g., `qwen2.5-coder:7b`, `codestral:latest`)
- **API Key**: An administrator must enable **API Keys** under admin **Settings** &rarr; **Authentication** and save. Non-admin users also need the **API Keys** feature permission for their group under **Settings** &rarr; **Groups**. Open your profile icon &rarr; **Settings** &rarr; **Profile**, click **Show** beside **Secrets**, and use your saved key or create and copy a new `sk-...` secret key. Creating a new key replaces the account's existing key and may break other integrations. See the [Open WebUI API key documentation](https://docs.openwebui.com/features/authentication-access/api-keys/).
- Playbook Studio requests text completions without supplying tools. Open WebUI's own model settings may still affect its behavior. Generation requests JSON containing playbook YAML and accepts literal newlines in JSON strings; errors remain visible while the builder step is open. The AI response inactivity timeout defaults to 120 seconds and can be increased in Settings for slower models. For Gemini, this setting also applies to connection and other HTTP phases; for other providers they remain 120 seconds. Provider or proxy limits may be shorter. Models that do not follow the requested format may need different settings or a different model.
- A Gemini HTTP 503 indicates temporary unavailability. Try again later or select a different model; a successful connection test does not guarantee a later generation request will succeed.
- The builder can also recover a narrow malformed response pattern where a model returns multiline YAML with unescaped quotes; the YAML itself is not corrected. Always review and lint generated playbooks before use.
- For JSON parsing errors, the builder shows the error and its position and offers a collapsed **Show AI response** control. The failed response is sent to the browser but is not saved or logged by the app; it may contain sensitive details, so redact it before sharing.

### Direct Ollama
- **AI Flavor**: `OpenAI-Compatible`
- **API Base URL**: `http://<OLLAMA-IP>:11434/v1`
- **API Key**: Enter any string (e.g., `ollama`)
- *Note*: Ensure Ollama is configured to listen across networks (`OLLAMA_HOST=0.0.0.0:11434`).

### LiteLLM Proxy
- **AI Flavor**: `OpenAI-Compatible`
- **API Base URL**: `http://<LITELLM-IP>:4000/v1`
- **API Key**: Your configured `sk-...` proxy token

### Commercial APIs (Claude / Gemini / OpenAI)
- Select the provider from the dropdown, supply your standard API key, and choose your preferred model name.

---

## Contributing & Development

Contributions, bug reports, and rule suggestions are welcome!

```bash
# Clone and enter directory
git clone https://gitea.dom-pr.com/NightHawk-ATL/playbook-studio.git
cd playbook-studio

# Create and populate Python virtual environment
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Run development server with live reload
export PS_DATA_DIR="./data"
export PS_ADMIN_PASSWORD_FILE="$PWD/data/.bootstrap-password"
# Create the password file securely first; remove it after the first successful login.
uvicorn app.main:app --host 127.0.0.1 --port 8420 --reload
```

---

## License

This project is licensed under the [MIT License](LICENSE).