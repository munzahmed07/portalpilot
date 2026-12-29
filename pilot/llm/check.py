"""One tiny Gemini call to check the key, the model id and the network. Costs a fraction of a paisa.

    python -m pilot.llm.check
"""

import os
import sys

from pydantic import BaseModel

from pilot.llm.client import LLMClient, LLMError


class Echo(BaseModel):
    ok: bool
    word: str


def main() -> int:
    model = os.getenv("PP_LLM_MODEL", "gemini-3.5-flash-lite")
    try:
        r = LLMClient("gemini", model).structured(
            "check", "Reply with JSON only.", 'Return {"ok": true, "word": "namaste"}.', Echo, hints={})
    except LLMError as exc:
        print(f"FAILED with model {model}: {exc}")
        return 1
    print(f"OK: model {model} answered {r.value.model_dump()}; {r.input_tokens} in / {r.output_tokens} out tokens, "
          f"${r.cost_usd:.6f} at paid rates")
    return 0


if __name__ == "__main__":
    sys.exit(main())
