"""Load KEY=VALUE lines from a .env file in the working directory into os.environ.

Tiny on purpose (no extra dependency). Variables already set in the shell win, so
`set PP_LLM_PROVIDER=offline` (Windows) or `PP_LLM_PROVIDER=offline python ...` still
overrides the file. Set DOTENV_DISABLE=1 to skip it (the tests do).
"""

import os
from pathlib import Path


def load_dotenv(path: str | os.PathLike = ".env") -> int:
    if os.getenv("DOTENV_DISABLE") == "1":
        return 0
    p = Path(path)
    if not p.is_file():
        return 0
    n = 0
    for raw in p.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key and value and key not in os.environ:  # empty values in .env.example mean "not set"
            os.environ[key] = value
            n += 1
    return n
