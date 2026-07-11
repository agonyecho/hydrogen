from pydantic import BaseModel, Field


class SystemdModuleConfig(BaseModel):
    enabled: bool = Field(True)
    check_masked_services: bool = Field(True)
    check_failed_services: bool = Field(True)
    check_timers: bool = Field(True)
