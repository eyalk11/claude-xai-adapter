import unittest

from xai_claude_adapter import (
    MAX_UPSTREAM_ATTEMPTS,
    RETRYABLE_STATUS_CODES,
    normalize_request,
)


class NormalizeRequestTests(unittest.TestCase):
    def test_retry_policy_is_bounded_and_transient_only(self):
        self.assertEqual(MAX_UPSTREAM_ATTEMPTS, 4)
        self.assertIn(503, RETRYABLE_STATUS_CODES)
        self.assertNotIn(400, RETRYABLE_STATUS_CODES)

    def test_removes_stop_sequences_unsupported_by_grok(self):
        body = {
            "model": "grok-4.5",
            "stop_sequences": ["</safe_to_use>"],
            "messages": [],
        }

        normalize_request(body)

        self.assertNotIn("stop_sequences", body)

    def test_repairs_nested_required_fields(self):
        body = {
            "tools": [
                {
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "options": {
                                "type": "object",
                                "required": None,
                                "properties": {},
                            }
                        },
                    }
                }
            ]
        }

        normalize_request(body)

        schema = body["tools"][0]["input_schema"]
        self.assertEqual(schema["required"], [])
        self.assertEqual(schema["properties"]["options"]["required"], [])

    def test_extracts_system_messages_and_coalesces_roles(self):
        body = {
            "system": "original",
            "messages": [
                {"role": "user", "content": "one"},
                {"role": "system", "content": "inline"},
                {"role": "user", "content": "two"},
            ],
        }

        normalize_request(body)

        self.assertEqual([block["text"] for block in body["system"]], ["original", "inline"])
        self.assertEqual(len(body["messages"]), 1)
        self.assertEqual(
            [block["text"] for block in body["messages"][0]["content"]],
            ["one", "two"],
        )


if __name__ == "__main__":
    unittest.main()
