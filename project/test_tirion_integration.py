
import os
from pathlib import Path

import pytest

from src.integrations.tirion import TirionRunner


WORKSPACE = Path(__file__).resolve().parents[1]


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("RUN_TIRION_LIVE_TEST") != "1",
    reason="Set RUN_TIRION_LIVE_TEST=1 to run the live Tirion test.",
)
def test_tirion_read_only_readme():
    """Verify Tirion can inspect README without modifying files."""

    runner = TirionRunner(
        workspace=WORKSPACE,
        timeout=180,
    )

    result = runner.run(
        "Do not modify, create, or delete any files. "
        "Read the actual README.md file and report its project name "
        "and purpose in one sentence. Do not guess."
    )

    assert result.success, (
        f"Tirion execution failed: {result.error}\n"
        f"Standard error: {result.stderr}"
    )

    assert result.final_text.strip(), (
        "Tirion returned an empty final response."
    )

    print("Provider:", result.provider)
    print("Model:", result.model)
    print("Session ID:", result.session_id)
    print("Final response:", result.final_text)
