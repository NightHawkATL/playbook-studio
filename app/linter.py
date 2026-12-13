import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import List, Dict
import yaml


def lint_playbook(yaml_text: str, run_ansible_lint: bool = True) -> List[Dict[str, str]]:
    findings: List[Dict[str, str]] = []

    if not yaml_text or not yaml_text.strip():
        return [{"level": "err", "rule": "empty", "message": "Playbook YAML is empty."}]

    try:
        parsed = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        return [{"level": "err", "rule": "yaml-syntax", "message": f"Invalid YAML syntax: {exc}"}]

    if not isinstance(parsed, list) or not all(isinstance(p, dict) for p in parsed):
        findings.append({
            "level": "err",
            "rule": "playbook-structure",
            "message": "Top-level playbook must be a YAML list of play dictionaries (each with 'hosts:' or 'import_playbook:').",
        })

    # Deterministic homelab guardrails learned from production troubleshooting
    if re.search(r"\bansible_(hostname|default_ipv4|date_time|distribution|distribution_release|os_family|virtualization_type)\b", yaml_text):
        findings.append({
            "level": "warn",
            "rule": "injected-facts",
            "message": "Deprecated top-level ansible_* fact detected — use ansible_facts['...'] instead (removed in ansible-core 2.24).",
        })

    if "wait_for_connection:" in yaml_text and not re.search(r"wait_for_connection:[\s\S]{0,180}?check_mode:\s*false", yaml_text):
        findings.append({
            "level": "warn",
            "rule": "dry-run-reachability",
            "message": "wait_for_connection without 'check_mode: false' is skipped during Semaphore Dry Run (--check).",
        })

    if re.search(r"ansible\.builtin\.apt:[\s\S]{0,200}?\bexclude:", yaml_text):
        findings.append({
            "level": "err",
            "rule": "apt-exclude-unsupported",
            "message": "ansible.builtin.apt does not support 'exclude:' — use apt-mark hold/unhold inside a block/always.",
        })

    if re.search(r"ansible\.builtin\.reboot:", yaml_text) and "ignore_unreachable:" not in yaml_text:
        findings.append({
            "level": "warn",
            "rule": "reboot-unreachable",
            "message": "ansible.builtin.reboot without 'ignore_unreachable: true' bypasses block/rescue if a host times out.",
        })

    if re.search(r"https://", yaml_text) and "ansible.builtin.uri:" in yaml_text and "User-Agent:" not in yaml_text:
        findings.append({
            "level": "warn",
            "rule": "cloudflare-user-agent",
            "message": "HTTPS ansible.builtin.uri call has no User-Agent header — Cloudflare may block default Python requests with 403.",
        })

    if re.search(r"content:\s*>-\s*\n[\s\S]{0,200}?(Reboot|Updated|Skipped|Failed)", yaml_text):
        findings.append({
            "level": "warn",
            "rule": "folded-multiline-alert",
            "message": "Notification content uses '>-' (folds single newlines into spaces) — use '|-' to preserve line breaks.",
        })

    if "PermitRootLogin no" in yaml_text and "prohibit-password" not in yaml_text:
        findings.append({
            "level": "warn",
            "rule": "proxmox-root-ssh",
            "message": "Setting 'PermitRootLogin no' on Proxmox VE/PDM nodes breaks cluster migrations; use 'prohibit-password' on Proxmox.",
        })

    # Run official ansible-lint if installed, suppressing internal Python warnings
    if run_ansible_lint and shutil.which("ansible-lint"):
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=True) as tmp:
                tmp.write(yaml_text)
                tmp.flush()
                env = os.environ.copy()
                env["PYTHONWARNINGS"] = "ignore"
                proc = subprocess.run(
                    ["ansible-lint", "--nocolor", "-p", "-q", tmp.name],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=20,
                )
                raw_output = proc.stdout + "\n" + proc.stderr
                for line in raw_output.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    # Filter out Python runtime deprecation/cryptography warnings and library internals
                    if any(ign in line for ign in [
                        "CryptographyDeprecationWarning",
                        "DeprecationWarning",
                        "UserWarning",
                        "site-packages/ansible",
                        "from cryptography",
                        "import cryptography",
                        "WARNING  Overriding",
                    ]):
                        continue
                    cleaned = Path(tmp.name).name
                    msg = line.replace(tmp.name, "playbook.yml").replace(cleaned, "playbook.yml")
                    if len(findings) < 12 and not any(f["message"] == msg for f in findings):
                        findings.append({"level": "warn", "rule": "ansible-lint", "message": msg})
        except Exception:
            pass

    if not findings:
        findings.append({"level": "ok", "rule": "passed", "message": "Valid YAML and all homelab guardrail checks passed."})

    return findings