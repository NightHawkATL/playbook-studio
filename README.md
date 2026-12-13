# Playbook Studio

<p align="center">
  <strong>A self-hosted visual workbench &amp; AI-assisted studio for crafting production-ready Ansible playbooks and Semaphore UI workflows.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Ansible_Core-2.16+-EE0000?style=flat-square&logo=ansible&logoColor=white" alt="Ansible Core 2.16+">
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/FastAPI-Modern_Backend-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/BYO--AI-Ollama_|_LiteLLM_|_Claude_|_Gemini-E09132?style=flat-square" alt="BYO-AI">
  <img src="https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square" alt="License: MIT">
</p>

---

## Overview

**Playbook Studio** bridges the gap between raw text editors and complex automation stacks. It was created out of real-world trials across production fleets and complex homelabs—built specifically to eliminate common failure modes (such as interactive APT prompts, dropped WAN sockets, broken reboot rescue logic, and Cloudflare WAF blocks).

Instead of relying on fragile shell snippets or single-line commands, Playbook Studio combines an **Industrial 3-Pane Workbench**, a **Deterministic Best-Practice Linter**, and a **Bring-Your-Own-AI Assistant** that can turn simple descriptions into robust, non-interactive playbooks that work seamlessly on CLI or inside Semaphore UI.

---

## Visual Interface Simulation

### 1. The 3-Zone Studio Workbench
```text
┌────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ [PS] Playbook Studio                     Mode: [Hold my hands]   AI: [OpenAI-Compatible]                       │
├───────────────────────┬─────────────────────────────────────────────────┬──────────────────────────────────────┤
│ [+ New Playbook]      │ [1. Idea]  [2. Specifics]  [3. Setup]  [4. Export]      │ [Playbook YAML] [Inventory / Vars]   │
│ [Filter playbooks...] ├─────────────────────────────────────────────────┼──────────────────────────────────────┤
│                       │ STEP 1 — DESCRIBE GOAL & TARGETS                │ ---                                  │
│ SAVED SESSIONS        │ Description:                                    │ - name: Check host reachability      │
│ ▸ update-pve-nucs.yml │ [Update Debian/Ubuntu hosts non-interactively, ]│   hosts: all                         │
│   Updates · PVE       │ [skip offline nodes, and send Gotify summary... ]│   gather_facts: false                │
│ ▸ dockhand-sync.yaml  │                                                 │   tasks:                             │
│   Docker · Compose    │ Filename: [update-debian-ubuntu-hosts.yml     ] │     - block:                         │
│ ▸ harden-ssh-ufw.yml  │ Repo Path: [playbooks/personal/update-hosts.yml] │         - name: Wait for connection  │
│   Security · UFW      │ Target Group: [linux_hosts                    ] │           ansible.builtin.wait_...   │
│ ▸ init-pve-node.yml   │                                                 │             timeout: 10              │
│   Bootstrap · PVE     │ Mentioned Hosts Detected:                       │             check_mode: false        │
│                       │   web-01  -> [10.0.1.20                       ] │                                      │
│                       │   db-01   -> [10.0.1.21                       ] │ ------------------------------------ │
│                       │                                  [Save & Next →]│ LINT & HOMELAB GUARDRAILS            │
│                       ├─────────────────────────────────────────────────┤ [OK]  Deterministic rules passed     │
│                       │ CONTINUOUS REFINEMENT CHAT                      │ [OK]  ansible_facts['...'] FQCN      │
│                       │ User: Skip offline servers cleanly.             │ [OK]  check_mode: false on probe     │
│ ───────────────────── │ AI: Added 10s wait_for_connection + group_by.   │ [OK]  Cloudflare User-Agent set      │
│ Mode: [Hold my hands] │                                                 ├──────────────────────────────────────┤
│ [Getting Started]     │ [Paste Semaphore error log or prompt...] [Send] │ [Copy] [Download .yml] [Push to Git] │
│ [Settings]            │                                                 │                                      │
└───────────────────────┴─────────────────────────────────────────────────┴──────────────────────────────────────┘
```

### 2. Multi-VLAN Host & Local AI Scanner
```text
┌────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ Multi-VLAN Host & AI Discovery Scanner                                                   [Scan Networks]       │
├────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Probing TCP 22 (SSH), 2375/2376 (Docker), 8006 (PVE), 8007 (PBS), and Local AI (11434, 4000, 3000, 8000)...   │
│ Target Subnets: [10.0.1.0/24, 10.0.2.0/24                                                                    ] │
├─────────────────┬───────────────────────────┬───────────────────────────────────────┬──────────────────────────┤
│ IP ADDRESS      │ OPEN PORTS                │ DETECTED ROLE                         │ ACTION                   │
├─────────────────┼───────────────────────────┼───────────────────────────────────────┼──────────────────────────┤
│ 10.0.1.7        │ 22, 8006                  │ Proxmox VE                            │                          │
│ 10.0.1.10       │ 22, 8007                  │ Proxmox Backup Server                 │                          │
│ 10.0.2.17       │ 22, 2375, 3000            │ Docker Host · Open WebUI (:3000)      │ [Use as AI Endpoint]     │
│ 10.0.2.19       │ 22, 2375, 11434           │ Docker Host · Ollama (:11434)         │ [Use as AI Endpoint]     │
│ 10.0.2.33       │ 22, 2375, 4000            │ Docker Host · LiteLLM (:4000)         │ [Use as AI Endpoint]     │
└─────────────────┴───────────────────────────┴───────────────────────────────────────┴──────────────────────────┘
```

---

## Core Features

- **No AI Lock-In (BYO-AI)**: Connect your favorite model endpoint:
  - **OpenAI-Compatible**: Works with local **Ollama**, **LiteLLM**, **Open WebUI**, **LocalAI**, or commercial APIs like **OpenAI** and **OpenRouter**. Includes automatic URL normalization (e.g., auto-resolving `:3000/api` for Open WebUI).
  - **Google Gemini**: Direct API integration (`gemini-2.5-pro`, `gemini-2.5-flash`).
  - **Anthropic Claude**: Direct API integration (`claude-sonnet-4-5`, `claude-opus-4-5`).
- **Deterministic Homelab Guardrails**: Built-in linter enforcing hard-learned reliability patterns:
  - Enforces `ansible_facts['...']` (blocks deprecated `ansible_*` variables before Ansible 2.24 removal).
  - Enforces `check_mode: false` on reachability checks to ensure Semaphore **Dry Run (`--check`)** functions properly.
  - Injects `ignore_unreachable: true` on reboot tasks to prevent connection drops from bypassing `rescue` blocks.
  - Enforces non-interactive APT flags (`UCF_FORCE_CONFFOLD=1`, `NEEDRESTART_MODE=a`) and prevents unsupported `exclude:` options on APT modules.
  - Automatically adds custom `User-Agent` headers to notifications behind Cloudflare Tunnels (preventing HTTP 403 blocks).
  - Protects Proxmox VE/PDM nodes by enforcing `prohibit-password` rather than breaking cluster migrations with `PermitRootLogin no`.
- **4-Step Progressive Disclosure Stepper**:
  - **Step 1 (Idea & Targets)**: Describe your playbook in natural language. Automatically extracts mentioned hostnames, generates clean filenames, and builds inventory templates.
  - **Step 2 (Specifics Form)**: AI-generated interactive switches (e.g., reachability checks, dry-run safety, reboot handling).
  - **Step 3 (Prerequisites Checklist)**: Tells you exactly what to configure in Semaphore Variable Groups (Extra vs. Secrets vs. Environment), Key Store, and Inventory.
  - **Step 4 (Review & Export)**: Syntax validation, real-time diffing, one-click Git commits, and Semaphore sync.
- **3-Tier Automation Modes**:
  - `Do it all for me`: Fully automates repository initialization, commits, and Semaphore configuration via API.
  - `Hold my hands`: Interactive step-by-step guidance with live connectivity testing before execution.
  - `Tell me what to do`: Generates pure YAML and actionable manual setup instructions.
- **Apprise-Style Session Management**: Each playbook maintains its own independent history, inventory context, specific switches, and refinement chat log. Temporary drafts never clutter your saved list.
- **Multi-VLAN Network Scanner**: Concurrent async TCP prober capable of mapping hypervisors, containers, and local AI servers across routed subnets.

---

## Deployment Options

### Option 1: Docker Compose (Recommended)

1. Clone this repository:
   ```bash
   git clone https://gitea.example.com/user/playbook-studio.git
   cd playbook-studio
   ```

2. Inspect or customize `compose.yaml`:
   ```yaml
   services:
     playbook-studio:
       build: .
       container_name: playbook-studio
       restart: unless-stopped
       ports:
         - "8420:8420"
       environment:
         TZ: America/New_York
         PORT: "8420"
         PS_DATA_DIR: /data
         # PS_SECRET_KEY: "" # Optional: specify a custom 44-character Fernet key
       volumes:
         - ./data:/data
   ```

3. Launch the container:
   ```bash
   docker compose up -d --build
   ```

4. Open your browser to `http://<HOST-IP>:8420`.

---

### Option 2: Proxmox LXC / Native Linux

Run on any clean Debian 12/13 or Ubuntu 22.04/24.04 instance:

```bash
git clone https://gitea.example.com/user/playbook-studio.git /opt/playbook-studio
cd /opt/playbook-studio
sudo bash install-lxc.sh
```

The script sets up a dedicated system user, creates an isolated Python virtual environment, installs system dependencies (`git`, `curl`, `ansible-lint`), and registers a persistent `systemd` service (`playbook-studio.service`).

---

### Option 3: TrueNAS SCALE Custom App

1. In TrueNAS SCALE, navigate to **Apps** &rarr; **Discover Apps** &rarr; **Custom App**.
2. Configure container image build context or point to your repository.
3. Configure **Web Port**: `8420`.
4. Add **Storage Volume**:
   - Host Path: `/mnt/tank/apps/playbook-studio` &rarr; Container Path: `/data`.
5. Deploy and access at `http://<TRUENAS-IP>:8420`.

---

## Configuration Reference

### Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `PORT` | `8420` | Web server listening port |
| `PS_DATA_DIR` | `/data` | Directory where SQLite database and keys are stored |
| `PS_SECRET_KEY` | *(Auto-generated)* | 32-byte base64-encoded Fernet key used to encrypt API tokens at rest |
| `TZ` | `America/New_York` | Container system timezone |

### Secret Storage Architecture

Playbook Studio encrypts all external API tokens (AI keys, Git personal access tokens, Semaphore bearer tokens, and notification webhooks) in a local SQLite database (`studio.db`) using **AES-128-CBC with HMAC authentication (Fernet)**.

- **Automatic Key Generation**: If `PS_SECRET_KEY` is not explicitly set, a cryptographically secure key is generated upon first boot and stored in `/data/.secret.key` with restricted `0600` permissions.
- **Manual Key Specification**: To manage your key externally via password manager:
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
- **API Key**: In Open WebUI, navigate to **Settings** &rarr; **Account** &rarr; **API Keys** &rarr; **Create new secret key** (`sk-...`). Ensure *Enable API Key* is activated in Admin Settings.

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

## Production Guardrail Rules Reference

The internal linter runs automatically on keystroke and before Git operations:

| Rule Code | Severity | Description |
| :--- | :--- | :--- |
| `injected-facts` | **Warning** | Flags top-level `ansible_*` variables and enforces `ansible_facts['...']` syntax for Ansible 2.24 compatibility. |
| `dry-run-reachability` | **Warning** | Flags `wait_for_connection` tasks missing `check_mode: false` (which causes Dry Run `--check` to skip reachability). |
| `apt-exclude-unsupported` | **Error** | Flags unsupported `exclude:` options on `ansible.builtin.apt` and guides user to `apt-mark hold/unhold`. |
| `reboot-unreachable` | **Warning** | Ensures `ansible.builtin.reboot` has `ignore_unreachable: true` so failed reboots don't bypass error handlers. |
| `cloudflare-user-agent` | **Warning** | Enforces custom `User-Agent` headers on HTTPS `uri` tasks to prevent Cloudflare WAF Error 1010 blocks. |
| `folded-multiline-alert` | **Warning** | Flags `>-` scalar folded block formatting in notifications, enforcing `\|-` so alert line breaks are preserved. |
| `proxmox-root-ssh` | **Warning** | Prevents applying `PermitRootLogin no` to Proxmox VE hosts (which breaks cluster corosync & PDM migrations). |

---

## Contributing & Development

Contributions, bug reports, and rule suggestions are welcome!

```bash
# Clone and enter directory
git clone https://gitea.example.com/user/playbook-studio.git
cd playbook-studio

# Create and populate Python virtual environment
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Run development server with live reload
export PS_DATA_DIR="./data"
uvicorn app.main:app --host 127.0.0.1 --port 8420 --reload
```

---

## License

This project is licensed under the [MIT License](LICENSE).