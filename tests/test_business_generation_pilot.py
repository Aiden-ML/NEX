"""Validate the paid pilot's source prompt, numeric diagnostics and input freeze."""

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.contracts import Evidence
from agentic_rag.providers.local_research import evidence_synthesis_message

MODULE_PATH = (
    Path(__file__).resolve().parents[1] / "scripts/pilot_business_generation.py"
)
SPEC = importlib.util.spec_from_file_location("business_generation_pilot", MODULE_PATH)
PILOT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PILOT)


class BusinessGenerationPilotTests(unittest.TestCase):
    def test_production_prompt_contains_source_body_id_and_actual_bound(self):
        evidence = (Evidence("source-one", "Income", "Net income | 101,832 | 88,136"),)
        prompt = evidence_synthesis_message("What is income?", evidence)
        payload = json.loads(prompt[prompt.index('[{"') :])
        self.assertEqual("source-one", payload[0]["id"])
        self.assertEqual(evidence[0].content, payload[0]["content"])
        with self.assertRaises(CapabilityError) as raised:
            evidence_synthesis_message(
                "Income?", (Evidence("huge", "Income", "x" * 47000),)
            )
        self.assertEqual("input_limit", raised.exception.code)

    def test_numeric_diagnostic_preserves_sign_and_does_not_claim_units(self):
        self.assertTrue(PILOT.value_present("281724", "USD 281,724 million"))
        self.assertFalse(PILOT.value_present("-4901", "USD 4,901 million"))
        self.assertFalse(PILOT.value_present("4901", "USD -4,901 million"))
        self.assertTrue(PILOT.value_present("23.97", "Margin was 23.97%"))
        self.assertFalse(PILOT.value_present("281724", "2817240"))

    def test_paid_freeze_rejects_changed_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "financial.txt"
            source.write_text("original")
            receipt = root / "freeze.json"
            receipt.write_text(
                json.dumps(
                    {source.name: hashlib.sha256(source.read_bytes()).hexdigest()}
                )
            )
            self.assertTrue(PILOT.verify_freeze(root, root))
            source.write_text("changed")
            with self.assertRaisesRegex(ValueError, "Frozen pilot input changed"):
                PILOT.verify_freeze(root, root)


if __name__ == "__main__":
    unittest.main()
