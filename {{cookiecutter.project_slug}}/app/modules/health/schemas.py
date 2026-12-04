from pydantic import BaseModel, ConfigDict


class HealthcheckRead(BaseModel):
    model_config = ConfigDict(json_schema_extra={'example': {'status': 'healthy', 'service': '{{ cookiecutter.project_slug }}'}})

    status: str
    service: str


class ReadinessRead(BaseModel):
    model_config = ConfigDict(json_schema_extra={'example': {'status': 'ready', 'service': '{{ cookiecutter.project_slug }}'}})

    status: str
    service: str
