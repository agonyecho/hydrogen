from pydantic import BaseModel, Field


class SSHModuleConfig(BaseModel):
    enabled: bool = Field(True)
    test_failure: bool = Field(False, alias="test-failure")
