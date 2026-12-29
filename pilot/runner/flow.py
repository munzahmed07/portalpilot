"""The recorded 'new order' flow, as data.

Recording the flow as data (not code) means the runner can replay it
deterministically, log each step, and repair a single step without the LLM
ever seeing or changing the rest of the flow.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class LocatorSpec(BaseModel):
    css: str | None = None
    role: Literal["button", "textbox", "link"] | None = None
    name: str | None = None

    def describe(self) -> str:
        return self.css or f"role={self.role} name={self.name!r}"


class Step(BaseModel):
    name: str
    action: Literal["fill", "click"]
    locator: LocatorSpec
    field: str | None = None  # which EntryRequest field to type, for fills
    intent: str  # plain-language purpose, used only if the step needs repair
    expected_role: Literal["button", "textbox", "link"]


NEW_ORDER_PATH = "/orders/new"

NEW_ORDER_FLOW: list[Step] = [
    Step(name="fill_ref", action="fill", locator=LocatorSpec(css="#client_ref"), field="client_ref",
         intent="the 'Your reference' text box", expected_role="textbox"),
    Step(name="fill_sku", action="fill", locator=LocatorSpec(css="#sku"), field="sku",
         intent="the SKU text box", expected_role="textbox"),
    Step(name="fill_qty", action="fill", locator=LocatorSpec(css="#qty"), field="qty",
         intent="the quantity text box", expected_role="textbox"),
    Step(name="fill_date", action="fill", locator=LocatorSpec(css="#delivery_date"), field="delivery_date",
         intent="the delivery date text box", expected_role="textbox"),
    Step(name="fill_remarks", action="fill", locator=LocatorSpec(css="#remarks"), field="remarks",
         intent="the remarks text box", expected_role="textbox"),
    Step(name="submit", action="click", locator=LocatorSpec(role="button", name="Submit order"),
         intent="the button that submits the new order form", expected_role="button"),
]
