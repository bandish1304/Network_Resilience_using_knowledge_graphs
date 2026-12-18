import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from report_extraction import (
    ExtractedFacts,
    ReportFact,
    _import_transaction,
    create_extraction,
    extract_with_gemini,
    read_validated_extraction,
    validate_facts,
)


class ReportExtractionTests(unittest.TestCase):
    def setUp(self):
        self.html = (
            b"<html><body><main><h1>Example Fire</h1>"
            b"<p>Cause: Lightning</p><p>County: Ventura</p></main></body></html>"
        )
        self.facts = ExtractedFacts(
            facts=[
                ReportFact(field="cause", value="Lightning", evidence="Cause: Lightning"),
                ReportFact(field="county", value="Ventura", evidence="County: Ventura"),
            ]
        )

    def test_rejects_unquoted_evidence_and_unrecognized_fields(self):
        with self.assertRaisesRegex(ValueError, "exact source substring"):
            validate_facts(
                [ReportFact(field="cause", value="Lightning", evidence="Cause: Lightning")],
                "Cause: Unknown",
            )
        with self.assertRaises(ValidationError):
            ReportFact(field="outage", value="yes", evidence="outage yes")
        with self.assertRaises(ValidationError):
            ReportFact(
                field="cause", value="Lightning", evidence="Cause: Lightning", extra="unsafe"
            )

    def test_gemini_uses_schema_and_rejects_unsupported_response(self):
        response = Mock()
        response.text = self.facts.model_dump_json()
        client = Mock()
        client.models.generate_content.return_value = response
        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}):
            with patch("google.genai.Client", return_value=client):
                result = extract_with_gemini("Cause: Lightning\nCounty: Ventura", "test-model")
                self.assertEqual(result, self.facts)
                config = client.models.generate_content.call_args.kwargs["config"]
                self.assertEqual(config["response_mime_type"], "application/json")
                self.assertIn("response_json_schema", config)
                response.text = json.dumps(
                    {"facts": [{"field": "cause", "value": "Arson", "evidence": "Cause: Arson"}]}
                )
                with self.assertRaisesRegex(ValueError, "exact source substring"):
                    extract_with_gemini("Cause: Lightning", "test-model")
        self.assertEqual(client.close.call_count, 2)

    def test_local_source_is_staged_and_revalidated_before_import(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "report.html"
            destination = root / "output"
            source.write_bytes(self.html)
            with patch("report_extraction.extract_with_gemini", return_value=self.facts):
                create_extraction("thomas", destination, "test-model", source)
            document = read_validated_extraction(destination)
            self.assertEqual(document.source_origin, "user_supplied_html")
            self.assertEqual([fact.value for fact in document.facts], ["Lightning", "Ventura"])
            with patch("report_extraction.extract_with_gemini") as extract:
                with self.assertRaises(FileExistsError):
                    create_extraction("thomas", destination, "test-model", source)
                extract.assert_not_called()
            (destination / "source.txt").write_text("modified", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "checksum"):
                read_validated_extraction(destination)

    def test_rejects_edited_extraction_that_is_not_supported_by_snapshot(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "report.html"
            source.write_bytes(self.html)
            destination = root / "output"
            with patch("report_extraction.extract_with_gemini", return_value=self.facts):
                create_extraction("thomas", destination, "test-model", source)
            path = destination / "extraction.json"
            document = json.loads(path.read_text(encoding="utf-8"))
            document["facts"][0]["value"] = "Arson"
            path.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "exact source substring"):
                read_validated_extraction(destination)

    def test_import_only_creates_separate_report_nodes_and_uses_stable_keys(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "report.html"
            source.write_bytes(self.html)
            destination = root / "output"
            with patch("report_extraction.extract_with_gemini", return_value=self.facts):
                create_extraction("thomas", destination, "test-model", source)
            document = read_validated_extraction(destination)
            transaction = Mock()
            transaction.run.return_value.single.return_value = {"count": 2}
            self.assertEqual(_import_transaction(transaction, document), 2)
            first = transaction.run.call_args.kwargs
            query = transaction.run.call_args.args[0]
            self.assertIn("MERGE (report:DisasterReport", query)
            self.assertIn("MERGE (fact:ReportedFact", query)
            self.assertNotIn(":FirePerimeter", query)
            self.assertNotIn(":Tower", query)
            self.assertEqual(_import_transaction(transaction, document), 2)
            self.assertEqual(first["report_id"], transaction.run.call_args.kwargs["report_id"])
            self.assertEqual(first["rows"], transaction.run.call_args.kwargs["rows"])
            transaction.run.return_value.single.return_value = {"count": 1}
            with self.assertRaisesRegex(RuntimeError, "Could not import every"):
                _import_transaction(transaction, document)


if __name__ == "__main__":
    unittest.main()
