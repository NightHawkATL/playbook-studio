import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import List, Dict, Tuple
import yaml


def lint_playbook(yaml_text: str, run_ansible_lint: bool = True) -> List[Dict[str, str]]:
    return lint_playbook_with_status(yaml_text, run_ansible_lint)[0]


def lint_playbook_with_status(yaml_text: str, run_ansible_lint: bool = True) -> Tuple[List[Dict[str, str]], bool]:
    findings: List[Dict[str, str]] = []

    if not yaml_text or not yaml_text.strip():
        return [{"level": "err", "rule": "empty", "message": "Playbook YAML is empty."}], False

    try:
        parsed = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        return [{"level": "err", "rule": "yaml-syntax", "message": f"Invalid YAML syntax: {exc}"}], False

    if not isinstance(parsed, list) or not all(isinstance(p, dict) for p in parsed):
        findings.append({
            "level": "err",
            "rule": "playbook-structure",
            "message": "Top-level playbook must be a list of play dictionaries.",
        })

    # Homelab guardrails
    if re.search(r"\bansible_(hostname|default_ipv4|date_time|distribution|os_family|virtualization_type)\b", yaml_text):
        findings.append({
            "level": "warn",
            "rule": "injected-facts",
            "message": "Deprecated top-level ansible_* fact detected — use ansible_facts['...'].",
        })

    if "wait_for_connection:" in yaml_text and not re.search(r"wait_for_connection:[\s\S]{0,180}?check_mode:\s*false", yaml_text):
        findings.append({
            "level": "warn",
            "rule": "dry-run-reachability",
            "message": "wait_for_connection missing 'check_mode: false' — will skip during Semaphore Dry Run.",
        })

    if re.search(r"ansible\.builtin\.apt:[\s\S]{0,200}?\bexclude:", yaml_text):
        findings.append({
            "level": "err",
            "rule": "apt-exclude-unsupported",
            "message": "apt module does not support 'exclude:' — use apt-mark hold/unhold in block/always.",
        })

    if re.search(r"ansible\.builtin\.reboot:", yaml_text) and "ignore_unreachable:" not in yaml_text:
        findings.append({
            "level": "warn",
            "rule": "reboot-unreachable",
            "message": "reboot task missing 'ignore_unreachable: true' — bypasses rescue on connection timeout.",
        })

    if re.search(r"https://", yaml_text) and "ansible.builtin.uri:" in yaml_text and "User-Agent:" not in yaml_text:
        findings.append({
            "level": "warn",
            "rule": "cloudflare-user-agent",
            "message": "HTTPS uri call missing User-Agent header — Cloudflare WAF may block with HTTP 403.",
        })

    if re.search(r"content:\s*>-\s*\n[\s\S]{0,200}?(Reboot|Updated|Skipped|Failed)", yaml_text):
        findings.append({
            "level": "warn",
            "rule": "folded-multiline-alert",
            "message": "Notification content uses '>-' (turns newlines into spaces) — use '|-' instead.",
        })

    if "PermitRootLogin no" in yaml_text and "prohibit-password" not in yaml_text:
        findings.append({
            "level": "warn",
            "rule": "proxmox-root-ssh",
            "message": "'PermitRootLogin no' breaks Proxmox cluster migrations; use 'prohibit-password'.",
        })

    # Run ansible-lint with clean PEP8 format and filter out Python/CLI deprecation notices
    complete = False
    if run_ansible_lint and shutil.which("ansible-lint"):
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=True) as tmp:
                tmp.write(yaml_text)
                tmp.flush()
                env = os.environ.copy()
                env["PYTHONWARNINGS"] = "ignore"
                proc = subprocess.run(
                    ["ansible-lint", "--nocolor", "--format=pep8", "-q", tmp.name],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=20,
                )
                parsed_findings = 0
                unparsed_output = False
                raw_output = proc.stdout
                for line in raw_output.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    if any(ign in line for ign in [
                        "CryptographyDeprecationWarning",
                        "DeprecationWarning",
                        "UserWarning",
                        "site-packages",
                        "from cryptography",
                        "import cryptography",
                        "WARNING  Overriding",
                        "Deprecated `",
                        "Deprecated '",
                        "cli option replaced with",
                    ]):
                        continue

                    m = re.match(r"^(?:.*?[/\\:])?([^/\\]+\.ya?ml):(\d+):(?:\d+:)?\s*(.*)$", line)
                    if m:
                        _, line_no, rest = m.groups()
                        msg = f"Line {line_no}: {rest}"
                        parsed_findings += 1
                    else:
                        unparsed_output = True
                        cleaned = Path(tmp.name).name
                        msg = line.replace(tmp.name, "playbook.yml").replace(cleaned, "playbook.yml")

                    if len(findings) < 12 and not any(f["message"] == msg for f in findings):
                        findings.append({"level": "warn", "rule": "ansible-lint", "message": msg})
                complete = proc.returncode == 0 or (proc.returncode == 2 and parsed_findings > 0)
                complete = complete and not unparsed_output and len(findings) < 12 and not any(f["level"] == "err" for f in findings)
        except (OSError, subprocess.SubprocessError) as exc:
            findings.append({"level": "warn", "rule": "linter-unavailable", "message": f"ansible-lint could not complete: {exc}"})
    elif run_ansible_lint:
        findings.append({"level": "warn", "rule": "linter-unavailable", "message": "ansible-lint is not available; its checks were not run."})

    if run_ansible_lint and not complete and not any(f["rule"] == "linter-unavailable" for f in findings):
        findings.append({"level": "warn", "rule": "linter-incomplete", "message": "Lint results cannot be fully verified; resolved rules cannot be remembered."})

    if not findings:
        findings.append({"level": "ok", "rule": "passed", "message": "Valid YAML and all homelab guardrail checks passed."})

    return findings, complete