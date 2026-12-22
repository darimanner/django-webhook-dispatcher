import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src"


@pytest.mark.parametrize("name", ["ALLOWED_HOSTS", "WEBHOOKS_TRUSTED_HOSTS"])
def test_host_lists_ignore_spaces_around_commas(name: str) -> None:
    # A new process, because the settings are read once, at import.
    code = f"from config import settings; print(settings.{name})"
    env = os.environ | {name: " web , internal ,"}

    result = subprocess.run(
        [sys.executable, "-c", code], cwd=SRC, env=env, capture_output=True, text=True, check=True
    )

    assert result.stdout.strip() == "['web', 'internal']"
