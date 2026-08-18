from core.base import BaseWorker
from core.schemas import ModuleManifest

from .config import DockerModuleConfig
from .docker_security import DockerSecurityWorker

MANIFEST = ModuleManifest(
    identifier="docker",
    name="Docker Security Audit",
    category="docker",
    version="0.1.0",
    api_version="1",
    description="Audits Docker daemon and container security posture.",
)

CONFIG_MODEL = DockerModuleConfig


def build_worker(config: DockerModuleConfig) -> BaseWorker:
    return DockerSecurityWorker(config)
