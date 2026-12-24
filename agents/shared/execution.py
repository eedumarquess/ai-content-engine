"""Resultado de um passo, devolvido pelos handlers ao pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from shared.contracts import ApiErrorResponse
from shared.schemas import (
    StepRpcFailureReply,
    StepRpcRequest,
    StepRpcSuccessReply,
    WorkerReplyMetadata,
)


class StepHandler(Protocol):
    agent_name: str

    async def handle(self, request: StepRpcRequest) -> "WorkerExecutionResult": ...


@dataclass(slots=True)
class WorkerExecutionResult:
    output_json: dict[str, Any] | None
    reply_metadata: WorkerReplyMetadata
    error_json: ApiErrorResponse | None = None

    @classmethod
    def success(
        cls,
        *,
        output_json: dict[str, Any],
        reply_metadata: WorkerReplyMetadata | None = None,
    ) -> "WorkerExecutionResult":
        return cls(
            output_json=output_json,
            reply_metadata=reply_metadata or WorkerReplyMetadata(),
        )

    @classmethod
    def failure(
        cls,
        *,
        error_json: ApiErrorResponse,
        output_json: dict[str, Any] | None = None,
        reply_metadata: WorkerReplyMetadata | None = None,
    ) -> "WorkerExecutionResult":
        return cls(
            output_json=output_json,
            reply_metadata=reply_metadata or WorkerReplyMetadata(),
            error_json=error_json,
        )

    def to_wire_payload(self) -> dict[str, Any]:
        if self.error_json is None:
            return StepRpcSuccessReply(
                output_json=self.output_json or {},
                reply_metadata=self.reply_metadata,
            ).model_dump(mode="json")

        return StepRpcFailureReply(
            error_json=self.error_json,
            output_json=self.output_json,
            reply_metadata=self.reply_metadata,
        ).model_dump(mode="json")
