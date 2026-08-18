from pydantic import BaseModel, Field


class DockerModuleConfig(BaseModel):
    enabled: bool = Field(True)
    check_socket_permissions: bool = Field(True)
    check_daemon_config: bool = Field(True)
    check_running_containers: bool = Field(True)
