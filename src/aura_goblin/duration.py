"""ForeverAuras Modern aura matching by Total Duration, without spell identity."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .serialization import Table
from .validation import DesignError

WARNING = "Approximate match. Other auras with a matching duration can also appear."


class TotalDuration(BaseModel):
    """Full duration in seconds. Combine with aura_filters. No spell identity.
    Propose directly when requested. Get agreement before substituting for a specific spell.
    """

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    operator: Literal["=", "<=", ">="]
    seconds: float = Field(
        gt=0, allow_inf_nan=False, description="Total duration, independent of remaining time"
    )

    def label(self) -> str:
        return f"total duration {self.operator} {str(self.seconds).removesuffix('.0')}s"

    def fields(self) -> Table:
        # SecretAuraSingle.TotalFilter reads a Lua number or decimal text.
        # BlizzardAuraDisplay.RawCandidateFilters still includes IDs if left enabled.
        return {
            "secretUseSpellIDs": False,
            # FA Migrate sets this unconditionally. UsesSpellIDs reads the switch above.
            "useExactSpellId": True,
            "auraspellids": {},
            "secretUseTotal": True,
            "secretTotalOperator": self.operator,
            "secretTotal": str(self.seconds).removesuffix(".0"),
        }


def read(trigger: Table) -> TotalDuration | None:
    if trigger.get("secretUseTotal") is not True:
        return None
    value = trigger.get("secretTotal")
    try:
        if isinstance(value, str):
            if not value.isascii() or "_" in value:
                raise ValueError
            value = float(value)
        return TotalDuration.model_validate(
            {"operator": trigger.get("secretTotalOperator", "="), "seconds": value}
        )
    except ValueError as exc:
        raise DesignError("Choose a positive total duration and a supported comparison.") from exc
