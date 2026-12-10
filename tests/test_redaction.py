import unittest
from unittest import mock

from reforge import redaction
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
        self.assertEqual(out, 'API_KEY="[REDACTED]"')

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


class GapsFromAuditTest(unittest.TestCase):
    """One test per probe in the December 2026 audit (F-R1 .. F-R6)."""

    def test_openai_project_and_service_keys(self):  # F-R1
        for key in (
            "sk-proj-abcdEFGH1234567890XYZklmno_-x",
            "sk-svcacct-AbC123dEf456GhI789jKl012",
            "sk-admin-Zz9_Yy8-Xx7Ww6Vv5Uu4Tt3",
            "sk-abcdEFGH1234567890XYZklmno",
        ):
            out = redact(f"key {key} end", usernames=[])
            self.assertEqual(out, f"key {REDACTED} end", key)

    def test_sk_words_without_digits_untouched(self):
        text = "use the sk-learn-compatible-estimator-interface here"
        self.assertEqual(redact(text, usernames=[]), text)

    def test_claude_project_slug_path_hides_username(self):  # F-R2
        out = redact("~/.claude/projects/-Users-alex-Code-Repos-todo/x.jsonl", usernames=[])
        self.assertNotIn("alex", out)
        self.assertEqual(out, "~/.claude/projects/-Users-<user>-Code-Repos-todo/x.jsonl")
        self.assertEqual(redact("/data/-home-alex-proj", usernames=[]), "/data/-home-<user>-proj")

    def test_slug_rule_leaves_cli_flags_alone(self):
        self.assertEqual(redact("pass --home-dir /tmp", usernames=[]), "pass --home-dir /tmp")

    def test_os_username_masked_anywhere(self):  # F-R3
        out = redact("Project: alexsmith, see github.com/alexsmith/x", usernames=["alexsmith"])
        self.assertNotIn("alexsmith", out)
        self.assertIn("<user>", out)

    def test_short_usernames_are_not_masked(self):
        self.assertEqual(redact("a dev box", usernames=["dev"]), "a dev box")

    def test_default_username_comes_from_the_os(self):
        with mock.patch.object(redaction, "_DEFAULT_USERNAMES", ["zed_tester"]):
            self.assertEqual(redact("hi zed_tester"), "hi <user>")

    def test_extra_terms(self):
        self.assertEqual(
            redact("ask Jane Doe at Acme", usernames=[], extra_terms=["Jane Doe", "acme"]),
            f"ask {REDACTED} at {REDACTED}",
        )

    def test_pem_private_key_block(self):  # F-R4
        pem = ("-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEAxyz\nabc123==\n"
               "-----END RSA PRIVATE KEY-----\nafter")
        out = redact(pem, usernames=[])
        self.assertNotIn("MIIE", out)
        self.assertTrue(out.endswith("\nafter"))
        # Unterminated block: masked to the end of the text.
        self.assertNotIn("MIIE", redact("-----BEGIN PRIVATE KEY-----\nMIIEvQIBADAN", usernames=[]))

    def test_url_userinfo(self):  # F-R4
        out = redact("postgres://admin:hunter2@db.internal:5432/app", usernames=[])
        self.assertEqual(out, "postgres://[REDACTED]@db.internal:5432/app")

    def test_slack_webhook(self):  # F-R4
        out = redact("POST https://hooks.slack.com/services/T000/B000/XXXXXXXXXXXX now", usernames=[])
        self.assertEqual(out, f"POST https://hooks.slack.com/{REDACTED} now")

    def test_windows_home(self):  # F-R4
        self.assertEqual(redact(r"C:\Users\alex\proj\a.py", usernames=[]), r"~\proj\a.py")
        self.assertEqual(redact("C:/Users/alex/proj", usernames=[]), "~/proj")

    def test_quoted_value_with_spaces_fully_masked(self):  # F-R5
        out = redact('AWS_SECRET_ACCESS_KEY="abc def" next', usernames=[])
        self.assertEqual(out, 'AWS_SECRET_ACCESS_KEY="[REDACTED]" next')

    def test_json_style_key(self):
        out = redact('{"api_key": "abc123secret", "name": "x"}', usernames=[])
        self.assertEqual(out, '{"api_key": "[REDACTED]", "name": "x"}')

    def test_basic_auth_header(self):
        out = redact("Authorization: Basic dXNlcjpwYXNzd29yZA==", usernames=[])
        self.assertNotIn("dXNlcjpw", out)

    def test_over_redaction_cases_fixed(self):  # F-R6
        for text in (
            "author: Jane",
            "authors: Jane, Bo",
            "max_tokens=16000",
            "tokens: 512",
            "TOKEN_LIMIT=5",
            "git clone git@github.com:alex/repo.git",
            "keyboard: qwerty",
        ):
            self.assertEqual(redact(text, usernames=[]), text, text)

    def test_sensitive_keys_still_masked(self):
        for text in ("GITHUB_TOKEN=abc123xyz", "client_secret: s3cr3tvalue", "apiKey=abc123xyz",
                     "AUTH=abc123xyz", "x-api-key: abc123xyz", "dbpassword=hunter22",
                     "?access_token=abc123xyz&x=1"):
            self.assertIn(REDACTED, redact(text, usernames=[]), text)

    def test_long_unbroken_input_is_fast(self):
        import time

        t = time.time()
        redact("a" * 50000 + " http://" * 5000 + "token" * 5000, usernames=[])
        self.assertLess(time.time() - t, 2.0)


if __name__ == "__main__":
    unittest.main()
