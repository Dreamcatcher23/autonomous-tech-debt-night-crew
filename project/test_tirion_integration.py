from pathlib import Path
import sys

WORKSPACE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKSPACE))

from project.src.integrations.tirion import TirionRunner


runner = TirionRunner(
    workspace=WORKSPACE,
    timeout=180,
)

result = runner.run(
    "Do not modify, create, or delete any files. "
    "Read the actual README.md file and report its project name "
    "and purpose in one sentence. Do not guess."
)

print("Success:", result.success)
print("Exit code:", result.exit_code)
print("Provider:", result.provider)
print("Model:", result.model)
print("Session ID:", result.session_id)
print("Final response:", result.final_text)
print("Error:", result.error)

if not result.success:
    print("Standard error:", result.stderr)
    raise SystemExit(1)
