// Reviewed LLM-derived statements remain distinct from authoritative graph entities.
MATCH (report:DisasterReport)-[:HAS_REPORTED_FACT]->(fact:ReportedFact)
RETURN report.report_key AS report,
       report.source_url AS source_url,
       report.source_origin AS source_origin,
       report.source_text_sha256 AS source_text_sha256,
       fact.field AS field,
       fact.value AS reported_value,
       fact.evidence AS supporting_source_text,
       fact.model AS extraction_model,
       fact.review_status AS review_status
ORDER BY report, field, reported_value;
