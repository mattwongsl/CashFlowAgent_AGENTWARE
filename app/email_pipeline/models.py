"""Provider-independent, strictly validated proposed email observations."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class Signal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["promise", "delay", "dispute", "remittance", "extension"]
    invoice_number: str | None
    promised_date: str | None = Field(description="ISO date only if explicitly stated; otherwise null")
    date_expression: str | None = Field(default=None, description="Exact date phrase from evidence, or null")
    amount: str | None = Field(description="Amount as decimal string only if explicitly stated")
    currency: str | None
    evidence: str = Field(description="Exact verbatim excerpt supporting the observation")
    confidence: float = Field(ge=0, le=1)


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    classification: Literal["payment_promise", "payment_delay", "invoice_dispute", "payment_confirmation", "extension_request", "other_financial", "irrelevant", "needs_review"]
    signals: list[Signal]
