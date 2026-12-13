# Playbook Studio

<p align="center">
  <strong>A self-hosted visual workbench &amp; AI-assisted studio for crafting production-ready Ansible playbooks and Semaphore UI workflows.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Ansible_Core-2.16+-EE0000?style=flat-square&logo=ansible&logoColor=white" alt="Ansible Core 2.16+">
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/FastAPI-Backend-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/BYO--AI-Ollama_|_LiteLLM_|_Open_WebUI_|_Claude_|_Gemini-E09132?style=flat-square" alt="BYO-AI">
  <img src="https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square" alt="License: MIT">
</p>

<p align="center">
  <img src="images/main.png" alt="Playbook Studio Main Workbench" width="100%">
</p>

---

## Overview

**Playbook Studio** is a self-hosted automation studio that streamlines authoring, linting, testing, and maintaining Ansible playbooks. Built from real-world homelab and production deployments, it eliminates common automation failure modes—such as interactive APT prompts, dropped WAN sockets, broken reboot rescue logic, and Cloudflare WAF blocks—before playbooks ever hit your servers.

Whether you run plain `ansible-playbook` on the CLI or orchestrate hundreds of tasks through **Semaphore UI**, Playbook Studio provides an intuitive 4-step workflow backed by external AI and real-time deterministic guardrails.

---

## Visual Tour

### 1. Main Workbench
The interface features an industrial 3-zone layout: an Apprise-style session manager on the left, a guided step builder and continuous refinement chat in the center, and a live YAML editor with a real-time linter on the right.

<p align="center">
  <img src="images/main.png" alt="Playbook Studio Workbench" width="95%">
</p>

---

### 2. Guided 4-Step Playbook Builder

```text
[1. Idea & Targets] ──▶ [2. Specific Requirements] ──▶ [3. Ansible / Semaphore Setup] ──▶ [4. Review, Lint & Push]
```

- **Step 1 (Idea & Targets)**: Describe your playbook goal in plain English. The studio parses mentioned hostnames, suggests inventory groups, and auto-generates a clean filename.
- **Step 2 (Specific Requirements)**: AI-driven toggles let you configure reachability probes, non-interactive APT parameters, firmware/kernel detection, and Cloudflare-safe headers without writing manual boilerplate.

<p align="center">
  <img src="images/specifics.png" alt="Step 2 - Specific Requirements" width="85%">
</p>

- **Step 3 (Ansible / Semaphore Prerequisites)**: Generates the exact checklist needed before running the playbook—including Variable Groups (Extra vs. Secrets vs. Environment), Key Store configurations, and inventory settings. Includes an inline **Test Connection** button for connected instances.

<p align="center">
  <img src="images/ansible.png" alt="Step 3 - Ansible / Semaphore Setup" width="85%">
</p>

- **Step 4 (Review, Lint & Push)**: Inspect the generated playbook, verify compliance against production guardrails, and commit directly to your Git repository or download the `.yml` file.

<p align="center">
  <img src="images/review.png" alt="Step 4 - Review and Export" width="85%">
</p>

---

### 3. Real-Time Editor & Guardrail Linter
The right-hand pane provides tabbed access to the playbook YAML and generated inventory definitions. A live background linter checks for syntax errors, deprecations, and custom production guardrails as you type.

<p align="center">
  <img src="images/playbook-yaml.png" alt="Playbook YAML Editor" width="75%">
</p>

---

### 4. Getting Started Wizard & Multi-VLAN Scanner
Configure your environment with choice-driven setup paths for Semaphore UI, Gitea/GitHub repositories, and existing playbooks. Includes a concurrent TCP network scanner that probes subnets for hypervisors (Proxmox VE/PBS), Docker engines, and local AI servers (Ollama, LiteLLM, Open WebUI).

<p align="center">
  <img src="images/getting-started.png" alt="Getting Started Wizard" width="90%">
</p>

---

### 5. BYO-AI Settings & Appearance
Connect your own AI backend (Open WebUI, Ollama, LiteLLM, Google Gemini, or Anthropic Claude) with encrypted local secret storage. Customize the UI theme, density, accent color, and default SSH parameters.

<p align="center">
  <img src="images/settings.png" alt="Settings Page" width="90%">
</p>

---

## Production Guardrails

Playbook Studio automatically checks and enforces battle-tested reliability patterns:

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
         # PS_SECRET_KEY: "" # Optional: set custom 44-character Fernet key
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

This sets up a dedicated system user, creates an isolated Python virtual environment, installs system dependencies (`git`, `curl`, `ansible-lint`), and registers a persistent `systemd` service (`playbook-studio.service`).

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
| `PS_DATA_DIR` | `/data` | Directory where SQLite database and encryption keys are stored |
| `PS_SECRET_KEY` | *(Auto-generated)* | 32-byte base64-encoded Fernet key used to encrypt API tokens at rest |
| `TZ` | `America/New_York` | Container system timezone |

### Secret Storage Architecture

Playbook Studio encrypts all external API tokens (AI keys, Git personal access tokens, Semaphore bearer tokens, and notification webhooks) in a local SQLite database (`studio.db`) using **AES-128-CBC with HMAC authentication (Fernet)**.

- **Automatic Key Generation**: If `PS_SECRET_KEY` is not explicitly set, a cryptographically secure key is generated upon first boot and stored in `/data/.secret.key` with restricted `0600` permissions.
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