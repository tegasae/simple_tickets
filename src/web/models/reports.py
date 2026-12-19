from pydantic import Field

from src.web.models.base_response import BaseResponse


class ExecutorWorkDurationResponse(BaseResponse):
    executor_id: int
    duration: int = Field(description="Total working time in seconds")
