"""One container per run, driven with the docker CLI.

Hardening follows spec §12 as far as plain Docker allows: non-root, read-only root file
system, no capabilities, no new privileges, CPU/memory/process limits, and a network with
no route out (only the LLM gateway and the Git proxy are on it). Secrets never enter:
the container gets a per-run LLM key and a per-run Git proxy token only.
"""

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

USER = "1001:1001"  # pwuser in the Playwright image


class SandboxError(RuntimeError):
    pass


@dataclass(frozen=True)
class ExecResult:
    code: int
    out: str
    err: str


def _docker(
    *args: str, timeout: float = 120, env: dict[str, str] | None = None, check: bool = True
) -> ExecResult:
    try:
        proc = subprocess.run(  # noqa: S603  # fixed arguments, no shell
            ["docker", *args],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, **(env or {})},
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SandboxError(f"docker {args[0]} timed out after {timeout}s") from exc
    result = ExecResult(proc.returncode, proc.stdout, proc.stderr)
    if check and proc.returncode:
        raise SandboxError(f"docker {args[0]} failed: {proc.stderr.strip()[-2000:]}")
    return result


class Sandbox:
    def __init__(
        self,
        name: str,
        *,
        image: str,
        network: str,
        cpus: float,
        memory: str,
        labels: dict[str, str],
    ):
        self.name = name
        self.image = image
        self.network = network
        self.cpus = cpus
        self.memory = memory
        self.labels = labels

    def start(self, env: dict[str, str], run_dir: Path) -> None:
        # Values go through the docker CLI's environment, not its argv.
        env_flags = [flag for key in env for flag in ("-e", key)]
        label_flags = [flag for k, v in self.labels.items() for flag in ("--label", f"{k}={v}")]
        _docker(
            *("run", "-d", "--name", self.name, "--hostname", "sandbox"),
            *("--network", self.network, "--user", USER, "--read-only"),
            *("--cap-drop", "ALL", "--security-opt", "no-new-privileges"),
            *("--cpus", str(self.cpus), "--memory", self.memory, "--pids-limit", "1024"),
            *("--shm-size", "512m"),
            *("--tmpfs", "/tmp:rw,exec,size=512m"),  # noqa: S108  # the container's own /tmp
            *("--tmpfs", "/work/home:rw,size=512m,uid=1001,gid=1001"),
            *("--tmpfs", "/work/repo:rw,exec,size=1g,uid=1001,gid=1001"),
            *("-v", f"{run_dir}:/work/run:ro"),
            *env_flags,
            *label_flags,
            self.image,
            *("sleep", "infinity"),
            env=env,
        )

    def connect(self, network: str) -> None:
        """Join one more internal network, e.g. QA's sandbox to reach the preview."""
        _docker("network", "connect", network, self.name)

    def exec(
        self, script: str, *, timeout: float = 120, check: bool = True, workdir: str = "/work/repo"
    ) -> ExecResult:
        result = _docker(
            "exec", "-w", workdir, self.name, "bash", "-lc", script, timeout=timeout, check=False
        )
        if check and result.code:
            raise SandboxError(
                f"`{script[:80]}` exited {result.code}: {(result.err or result.out)[-2000:]}"
            )
        return result

    def exec_detached(self, script: str, *, workdir: str = "/work/repo") -> None:
        _docker("exec", "-d", "-w", workdir, self.name, "bash", "-lc", script)

    def ip(self) -> str:
        fmt = f'{{{{(index .NetworkSettings.Networks "{self.network}").IPAddress}}}}'
        return _docker("inspect", "-f", fmt, self.name).out.strip()

    def logs(self, path: str) -> str:
        return self.exec(f"tail -c 20000 {path} 2>/dev/null || true", check=False).out

    def remove(self) -> None:
        _docker("rm", "-f", self.name, check=False)
