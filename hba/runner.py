"""Run one task inside a hardened container.

The container is the trust boundary: read-only root, no capabilities, a pid and
memory ceiling, and only the environment variables explicitly passed through.
Network egress control lives outside the process (an egress proxy or a docker
network with a firewall), so this module sets the allow-list the agent enforces
and documents the two supported ways to enforce it at the network layer.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_IMAGE = "hba-agent:latest"
PASSTHROUGH_ENV = ("OPENAI_API_KEY", "OPENAI_API_BASE", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID", "MODEL")


@dataclass
class SandboxSpec:
    goal: str
    start_url: str | None = None
    image: str = DEFAULT_IMAGE
    memory: str = "2g"
    cpus: str = "2"
    pids: int = 256
    timeout_s: int = 1800
    network: str = "bridge"  # use "none" for offline tasks, or an egress-proxy network
    allow_domains: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    run_dir: Path | None = None


def build_command(spec: SandboxSpec) -> list[str]:
    command = [
        "docker", "run", "--rm",
        "--read-only",
        "--tmpfs", "/tmp:rw,size=256m",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--memory", spec.memory,
        "--memory-swap", spec.memory,
        "--cpus", spec.cpus,
        "--pids-limit", str(spec.pids),
        "--network", spec.network,
    ]
    if spec.run_dir is not None:
        spec.run_dir.mkdir(parents=True, exist_ok=True)
        command += ["-v", f"{spec.run_dir.resolve()}:/out:rw"]
    passthrough = {name: os.environ[name] for name in PASSTHROUGH_ENV if name in os.environ}
    passthrough.update(spec.env)
    for name, value in passthrough.items():
        command += ["-e", f"{name}={value}"]
    if spec.allow_domains:
        command += ["-e", "ALLOWED_DOMAINS=" + ",".join(spec.allow_domains)]
    command += [spec.image, "hba", "run", spec.goal]
    if spec.start_url:
        command += ["--start-url", spec.start_url]
    if spec.run_dir is not None:
        command += ["--runs-dir", "/out"]
    return command


def run_sandboxed(spec: SandboxSpec, dry_run: bool = False) -> subprocess.CompletedProcess | list[str]:
    command = build_command(spec)
    if dry_run:
        return command
    return subprocess.run(command, capture_output=True, text=True, timeout=spec.timeout_s, check=False)


def describe_isolation() -> str:
    return shlex.join([
        "read-only rootfs", "cap-drop ALL", "no-new-privileges", "memory/cpu/pid limits",
        "egress: --network none | egress proxy | docker network + iptables allow-list",
    ])
