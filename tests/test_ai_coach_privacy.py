"""Static guards for the AI Coach (SEC-12): consent before sending, no host or account identifiers in the brief."""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _method_body(src: str, signature: str) -> str:
    start = src.index(signature)
    brace = src.index("{", start)
    depth = 0
    for i in range(brace, len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return src[brace:i + 1]
    raise AssertionError(f"unbalanced braces after {signature!r}")


class AiCoachPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.client = (REPO / "Services" / "DaemonClient.cs").read_text(encoding="utf-8-sig")
        self.window = (REPO / "UI" / "MainWindow.xaml.cs").read_text(encoding="utf-8-sig")

    def test_brief_and_agy_prompt_carry_no_machine_or_account_identifiers(self):
        for sig in ("public static string BuildAntigravityBrief(", "public static async Task<(bool Ok, string Output)> RunAgyAnalysisAsync("):
            body = _method_body(self.client, sig)
            with self.subTest(method=sig):
                self.assertNotIn("Environment.MachineName", body)
                self.assertNotIn("Environment.UserName", body)
                self.assertNotIn("GamingModeConfig.ConfigPath", body)
        agy = _method_body(self.client, "public static async Task<(bool Ok, string Output)> RunAgyAnalysisAsync(")
        self.assertNotRegex(agy, r"Read \{briefPath\}")

    def test_sending_handlers_ask_for_consent_first(self):
        for sig in ("private void CopyBriefAndOpenAntigravity_Click(", "private async void RunAgyAnalysis_Click("):
            body = _method_body(self.window, sig)
            with self.subTest(handler=sig):
                consent = body.find("ConfirmAiCoachSend(")
                self.assertGreater(consent, 0, "handler must ask for consent")
                for action in ("BuildAntigravityBrief(", "Clipboard.SetText(", "RunAgyAnalysisAsync(", "OpenAntigravityApp("):
                    pos = body.find(action)
                    if pos >= 0:
                        self.assertLess(consent, pos, f"{action} runs before the consent prompt")

    def test_consent_defaults_to_no(self):
        body = _method_body(self.window, "private static bool ConfirmAiCoachSend(")
        self.assertRegex(body, r"MessageBoxResult\.No\)\s*==\s*MessageBoxResult\.Yes")

    def test_docs_do_not_claim_zero_cloud(self):
        for doc in ("README.md", "SECURITY.md", "mcp/README.md"):
            text = (REPO / doc).read_text(encoding="utf-8-sig")
            with self.subTest(doc=doc):
                self.assertIsNone(re.search(r"zero[\s-]?cloud", text, re.IGNORECASE))


if __name__ == "__main__":
    unittest.main()
