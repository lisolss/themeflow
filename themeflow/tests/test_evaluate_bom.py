import json
import tempfile
import unittest
from pathlib import Path

from themeflow.cli import main


class EvaluateBomTests(unittest.TestCase):
    def test_evaluate_accepts_utf8_sig_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.json"
            out = Path(tmp) / "eval.json"
            summary.write_text(json.dumps({"themes": []}, ensure_ascii=False), encoding="utf-8-sig")
            code = main(["evaluate", "--phase", "pre_market", "--input-summary", str(summary), "--output", str(out)])
            self.assertEqual(code, 0)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "evaluated")


if __name__ == "__main__":
    unittest.main()
