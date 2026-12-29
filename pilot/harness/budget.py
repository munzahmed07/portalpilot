"""Hard runtime limits, enforced in code rather than by asking the model nicely."""

from __future__ import annotations

from dataclasses import dataclass


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Budget:
    max_steps: int
    max_llm_calls: int
    steps: int = 0
    llm_calls: int = 0
    cost_usd: float = 0.0

    def charge_step(self, what: str) -> None:
        self.steps += 1
        if self.steps > self.max_steps:
            raise BudgetExceeded(f"step budget {self.max_steps} exceeded at '{what}'")

    def charge_llm(self, cost_usd: float = 0.0) -> None:
        if self.llm_calls + 1 > self.max_llm_calls:
            raise BudgetExceeded(f"LLM call budget {self.max_llm_calls} exceeded")
        self.llm_calls += 1
        self.cost_usd += cost_usd
