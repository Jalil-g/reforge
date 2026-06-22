import unittest

from reforge.redaction import REDACTED, redact


class TokenRedactionTest(unittest.TestCase):
    def test_openai_key(self):
        out = redact("use sk-abcdEFGH1234567890XYZklmno as the key")
        self.assertNotIn("sk-abcdEFGH", out)
        self.assertIn(REDACTED, out)

    def test_anthropic_key(self):
        out = redact("ANTHROPIC: sk-ant-api03-abcDEF1234567890ghijKLMNop done")
        self.assertNotIn("sk-ant-api03-abcDEF", out)

    def test_github_token(self):
        self.assertNotIn("ghp_", redact("token ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"))

    def test_aws_key(self):
        self.assertNotIn("AKIA", redact("aws AKIAIOSFODNN7EXAMPLE here"))


class KeyValueRedactionTest(unittest.TestCase):
    def test_env_token_value_masked_key_kept(self):
        out = redact("APIFY_API_TOKEN=apify_api_9f8e7d6c5b4a3 rest")
        self.assertEqual(out, "APIFY_API_TOKEN=[REDACTED] rest")

    def test_quoted_value(self):
        out = redact('API_KEY="supersecretvalue123"')
        self.assertNotIn("supersecretvalue", out)
        self.assertIn("API_KEY=", out)

    def test_password_colon_form(self):
        self.assertNotIn("hunter2pass", redact("PASSWORD: hunter2pass"))

    def test_bare_key_name_without_value_is_untouched(self):
        # The real-world case: an error mentioning a missing token, no value present.
        text = "Scraping error: APIFY_API_TOKEN not set"
        self.assertEqual(redact(text), text)


class MiscRedactionTest(unittest.TestCase):
    def test_bearer(self):
        self.assertNotIn("abcdef123456", redact("Authorization: Bearer abcdef123456ghateu"))

    def test_email(self):
        self.assertEqual(redact("ping me at jalil@example.com ok"), "ping me at <email> ok")

    def test_home_path_becomes_tilde(self):
        self.assertEqual(
            redact("/Users/alex/Code_Repos/todo/app.py"),
            "~/Code_Repos/todo/app.py",
        )

    def test_linux_home_path(self):
        self.assertEqual(redact("/home/dev/project"), "~/project")


class NoFalsePositiveTest(unittest.TestCase):
    def test_plain_prose_untouched(self):
        for text in [
            "Build a CLI todo app in Python with a clean UI",
            "The request timeout is 30 seconds and retries 3 times",
            "Add due dates to tasks and sort by priority",
        ]:
            self.assertEqual(redact(text), text)

    def test_idempotent(self):
        text = "key sk-abcdEFGH1234567890XYZklmno and /Users/me/x and a@b.com"
        once = redact(text)
        self.assertEqual(redact(once), once)

    def test_none_and_empty(self):
        self.assertEqual(redact(None), "")
        self.assertEqual(redact(""), "")


if __name__ == "__main__":
    unittest.main()
