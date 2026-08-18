import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

from core.base import BaseWorker
from core.schemas.results import AuditFindings, AuditResults
from core.schemas.status import AuditSeverity, AuditStatus

from .config import DockerModuleConfig

DOCKER_SOCKET = Path("/var/run/docker.sock")
DOCKER_DAEMON_CONFIG = Path("/etc/docker/daemon.json")


class DockerSecurityWorker(BaseWorker):
    config_model = DockerModuleConfig

    def __init__(self, config: DockerModuleConfig | None = None) -> None:
        super().__init__(config)
        self.module_config = config or DockerModuleConfig()

    def run(self) -> AuditResults:
        if not self.module_config.enabled:
            return AuditResults(
                status=AuditStatus.SKIPPED,
                findings=[],
                risk_level=0.0,
            )

        if os.name != "posix":
            return AuditResults(
                status=AuditStatus.SKIPPED,
                findings=[],
                risk_level=0.0,
            )

        findings: list[AuditFindings] = []

        if self.module_config.check_socket_permissions:
            findings.extend(self._check_socket_permissions())

        if self.module_config.check_daemon_config:
            findings.extend(self._check_daemon_config())

        if self.module_config.check_running_containers:
            findings.extend(self._check_running_containers())

        return AuditResults(
            status=AuditStatus.PASS if not findings else AuditStatus.FAIL,
            findings=findings,
            risk_level=self._calculate_risk(findings),
        )

    def _check_socket_permissions(self) -> list[AuditFindings]:
        if not DOCKER_SOCKET.exists():
            return [
                AuditFindings(
                    name="docker_socket_not_found",
                    description="Docker socket /var/run/docker.sock was not found; Docker may be unavailable on this host.",
                    severity=AuditSeverity.LOW,
                )
            ]

        findings: list[AuditFindings] = []
        socket_stat = DOCKER_SOCKET.stat()
        mode = stat.S_IMODE(socket_stat.st_mode)

        if socket_stat.st_uid != 0:
            findings.append(
                AuditFindings(
                    name="docker_socket_not_owned_by_root",
                    description="Docker socket should be owned by root.",
                    severity=AuditSeverity.HIGH,
                )
            )

        if mode & stat.S_IWOTH:
            findings.append(
                AuditFindings(
                    name="docker_socket_world_writable",
                    description="Docker socket must not be writable by everyone.",
                    severity=AuditSeverity.CRITICAL,
                )
            )

        if mode & stat.S_IROTH:
            findings.append(
                AuditFindings(
                    name="docker_socket_world_readable",
                    description="Docker socket should not be readable by everyone because it exposes daemon control.",
                    severity=AuditSeverity.HIGH,
                )
            )

        return findings

    def _check_daemon_config(self) -> list[AuditFindings]:
        if not DOCKER_DAEMON_CONFIG.exists():
            return [
                AuditFindings(
                    name="docker_daemon_config_missing",
                    description="Docker daemon config /etc/docker/daemon.json was not found.",
                    severity=AuditSeverity.MEDIUM,
                )
            ]

        findings: list[AuditFindings] = []

        try:
            daemon_config = json.loads(DOCKER_DAEMON_CONFIG.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return [
                AuditFindings(
                    name="docker_daemon_config_invalid",
                    description="Docker daemon config exists but could not be parsed as valid JSON.",
                    severity=AuditSeverity.HIGH,
                )
            ]

        if not isinstance(daemon_config, dict):
            return [
                AuditFindings(
                    name="docker_daemon_config_unexpected_type",
                    description="Docker daemon config must be a JSON object with daemon settings.",
                    severity=AuditSeverity.HIGH,
                )
            ]

        if daemon_config.get("icc", True):
            findings.append(
                AuditFindings(
                    name="docker_inter_container_communication_enabled",
                    description="Docker daemon should set 'icc' to false to limit unrestricted inter-container communication.",
                    severity=AuditSeverity.MEDIUM,
                )
            )

        if not daemon_config.get("live-restore", False):
            findings.append(
                AuditFindings(
                    name="docker_live_restore_disabled",
                    description="Docker daemon should enable 'live-restore' to reduce disruption during daemon restarts.",
                    severity=AuditSeverity.LOW,
                )
            )

        if not daemon_config.get("userns-remap"):
            findings.append(
                AuditFindings(
                    name="docker_userns_remap_disabled",
                    description="Docker daemon should configure 'userns-remap' to reduce host impact from container breakout.",
                    severity=AuditSeverity.HIGH,
                )
            )

        if daemon_config.get("iptables", True) is False:
            findings.append(
                AuditFindings(
                    name="docker_iptables_management_disabled",
                    description="Docker daemon has 'iptables' disabled; ensure equivalent network filtering is enforced externally.",
                    severity=AuditSeverity.MEDIUM,
                )
            )

        if not daemon_config.get("log-driver"):
            findings.append(
                AuditFindings(
                    name="docker_log_driver_not_set",
                    description="Docker daemon should explicitly configure a log driver for predictable logging and retention behavior.",
                    severity=AuditSeverity.LOW,
                )
            )

        return findings

    def _check_running_containers(self) -> list[AuditFindings]:
        docker_bin = shutil.which("docker")
        if docker_bin is None:
            return [
                AuditFindings(
                    name="docker_cli_not_found",
                    description="Docker CLI was not found in PATH, so running containers could not be inspected.",
                    severity=AuditSeverity.LOW,
                )
            ]

        container_ids = self._run_command(docker_bin, "ps", "-q")
        if container_ids is None:
            return [
                AuditFindings(
                    name="docker_ps_failed",
                    description="Failed to enumerate running Docker containers.",
                    severity=AuditSeverity.MEDIUM,
                )
            ]

        findings: list[AuditFindings] = []
        for container_id in container_ids.splitlines():
            container_id = container_id.strip()
            if not container_id:
                continue

            inspect_output = self._run_command(
                docker_bin,
                "inspect",
                container_id,
                "--format",
                "{{json .}}",
            )
            if inspect_output is None:
                findings.append(
                    AuditFindings(
                        name=f"container_inspect_failed_{container_id[:12]}",
                        description=f"Failed to inspect running container {container_id[:12]}.",
                        severity=AuditSeverity.MEDIUM,
                    )
                )
                continue

            try:
                container = json.loads(inspect_output)
            except json.JSONDecodeError:
                findings.append(
                    AuditFindings(
                        name=f"container_inspect_invalid_{container_id[:12]}",
                        description=f"Inspection output for container {container_id[:12]} is not valid JSON.",
                        severity=AuditSeverity.MEDIUM,
                    )
                )
                continue

            findings.extend(self._check_container_settings(container))

        return findings

    def _check_container_settings(self, container: dict[str, object]) -> list[AuditFindings]:
        findings: list[AuditFindings] = []
        container_name = str(container.get("Name", "unknown")).lstrip("/") or "unknown"
        host_config = container.get("HostConfig")
        config = container.get("Config")

        if not isinstance(host_config, dict) or not isinstance(config, dict):
            return [
                AuditFindings(
                    name=f"container_config_missing_{container_name}",
                    description=f"Container {container_name} returned incomplete configuration data.",
                    severity=AuditSeverity.MEDIUM,
                )
            ]

        if bool(host_config.get("Privileged", False)):
            findings.append(
                AuditFindings(
                    name=f"container_privileged_{container_name}",
                    description=f"Container {container_name} is running in privileged mode.",
                    severity=AuditSeverity.CRITICAL,
                )
            )

        if host_config.get("NetworkMode") == "host":
            findings.append(
                AuditFindings(
                    name=f"container_host_network_{container_name}",
                    description=f"Container {container_name} uses host networking.",
                    severity=AuditSeverity.HIGH,
                )
            )

        if host_config.get("PidMode") == "host":
            findings.append(
                AuditFindings(
                    name=f"container_host_pid_{container_name}",
                    description=f"Container {container_name} shares the host PID namespace.",
                    severity=AuditSeverity.HIGH,
                )
            )

        if host_config.get("IpcMode") == "host":
            findings.append(
                AuditFindings(
                    name=f"container_host_ipc_{container_name}",
                    description=f"Container {container_name} shares the host IPC namespace.",
                    severity=AuditSeverity.HIGH,
                )
            )

        if bool(host_config.get("ReadonlyRootfs", False)) is False:
            findings.append(
                AuditFindings(
                    name=f"container_rootfs_writable_{container_name}",
                    description=f"Container {container_name} does not use a read-only root filesystem.",
                    severity=AuditSeverity.MEDIUM,
                )
            )

        if config.get("User") in {None, "", "0", "root"}:
            findings.append(
                AuditFindings(
                    name=f"container_runs_as_root_{container_name}",
                    description=f"Container {container_name} runs as root by default.",
                    severity=AuditSeverity.HIGH,
                )
            )

        binds = host_config.get("Binds")
        if isinstance(binds, list):
            for bind in binds:
                if not isinstance(bind, str):
                    continue

                parts = bind.split(":")
                if len(parts) < 2:  # noqa: PLR2004
                    continue

                source = parts[0]
                options = parts[2:]
                if source == "/var/run/docker.sock":
                    findings.append(
                        AuditFindings(
                            name=f"container_mounts_docker_socket_{container_name}",
                            description=f"Container {container_name} mounts the Docker socket and can potentially control the host daemon.",
                            severity=AuditSeverity.CRITICAL,
                        )
                    )

                if source == "/" or source.startswith("/etc"):
                    findings.append(
                        AuditFindings(
                            name=f"container_sensitive_bind_mount_{container_name}",
                            description=f"Container {container_name} bind-mounts sensitive host path {source}.",
                            severity=AuditSeverity.HIGH,
                        )
                    )

                if "ro" not in options:
                    findings.append(
                        AuditFindings(
                            name=f"container_writable_bind_mount_{container_name}",
                            description=f"Container {container_name} has writable bind mount {source}.",
                            severity=AuditSeverity.MEDIUM,
                        )
                    )

        return findings

    def _run_command(self, *args: str) -> str | None:
        try:
            result = subprocess.run(
                list(args),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, PermissionError):
            return None

        if result.returncode != 0:
            return None

        return result.stdout

    def _calculate_risk(self, findings: list[AuditFindings]) -> float:
        if not findings:
            return 0.0

        severity_scores = {
            AuditSeverity.CRITICAL: 0.45,
            AuditSeverity.HIGH: 0.3,
            AuditSeverity.MEDIUM: 0.2,
            AuditSeverity.LOW: 0.1,
        }
        risk = sum(severity_scores[finding.severity] for finding in findings)
        return min(1.0, risk)
