import os
import unittest
from unittest.mock import patch

from src.utils.redaction import env_secret_values, redact_secrets


class TestRedaction(unittest.TestCase):

    def test_redacts_known_secret_values(self):
        text = "request failed with token abc123secret"

        redacted = redact_secrets(text, ["abc123secret"])

        self.assertNotIn("abc123secret", redacted)
        self.assertIn("REDACTED", redacted)

    def test_redacts_bearer_header(self):
        redacted = redact_secrets(
            "Authorization: Bearer very-secret-token"
        )

        self.assertNotIn("very-secret-token", redacted)
        self.assertIn("REDACTED", redacted)

    def test_redacts_key_value_patterns(self):
        redacted = redact_secrets("api_key=super-secret")

        self.assertNotIn("super-secret", redacted)
        self.assertIn("REDACTED", redacted)

    def test_empty_text_is_unchanged(self):
        self.assertEqual(redact_secrets(""), "")

    @patch.dict(
        os.environ,
        {
            "FIREWORKS_API_KEY": "fireworks-secret",
            "SONAR_TOKEN": "sonar-secret",
            "NORMAL_SETTING": "visible",
        },
        clear=True,
    )
    def test_collects_only_secret_environment_values(self):
        values = env_secret_values()

        self.assertIn("fireworks-secret", values)
        self.assertIn("sonar-secret", values)
        self.assertNotIn("visible", values)


if __name__ == "__main__":
    unittest.main()
