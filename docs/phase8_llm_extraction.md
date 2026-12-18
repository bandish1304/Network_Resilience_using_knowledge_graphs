# Phase 8: Optional Gemini Report Extraction

This optional workflow proposes structured facts from three publicly available CAL FIRE incident summaries: [Thomas Fire](https://www.fire.ca.gov/incidents/2017/12/4/thomas-fire), [Camp Fire](https://www.fire.ca.gov/incidents/2018/11/8/camp-fire), and [Woolsey Fire](https://www.fire.ca.gov/incidents/2018/11/8/woolsey-fire). They are incident summary pages, not necessarily complete incident reports. The project keeps the existing non-LLM graph queries, dashboard, and geospatial calculations unchanged.

## What the workflow does

1. `extract` reads one approved incident summary and sends its text to the Gemini API only when you explicitly run the command. No graph records, project code, or Neo4j credentials are sent to Gemini. Check Google's data-use terms and possible charges before running it.
2. Gemini is asked for schema-constrained JSON containing source-exact incident names, dates, counties, causes, or acreages, each with a short supporting excerpt. The script rejects malformed fields, duplicates, and excerpts that do not exactly occur in the saved source text or contain the proposed value. It saves the source HTML, parsed text, checksums, URL, capture time, model, and proposed facts in a **new** output directory. For a manually saved page, the capture time is when the script reads the local file, not its original download time.
3. You review every fact, including whether the excerpt actually supports its field and whether the source is the intended incident. Exact substring matching is not a truth or semantic check. `validate` repeats automated checks without calling Gemini or writing to Neo4j.
4. Only after reviewing, run `import --approve`. The importer revalidates the files and writes separate `DisasterReport` and `ReportedFact` nodes connected by `HAS_REPORTED_FACT`. It does not update fire, tower, county, spatial, or NOAA records. `ReportedFact` properties identify the model, supporting excerpt, report-derived origin, and user approval. Stable keys and constraints avoid duplicate nodes on rerun.

No automatic name-based links to `FirePerimeter` are created: incident names are not unique in the prepared graph, and a source report's statement must not be conflated with a mapped perimeter. Use [reported-fact queries](../queries/reported_facts.cypher) to inspect source URLs and evidence. The extension generates no natural-language graph explanations; the dashboard remains available without Gemini. If explanations are added later, they must be based on retrieved graph results and show supporting records.

## Setup and review

Install the requirements and set `GEMINI_API_KEY` in the environment of the PowerShell window that will run the extraction. Do not put keys in project files or share them in chat. One way to enter it without displaying it is:

```powershell
$secureKey = Read-Host 'Gemini API key' -AsSecureString
$env:GEMINI_API_KEY = [System.Net.NetworkCredential]::new('', $secureKey).Password
Remove-Variable secureKey
```

By default the script uses `gemini-4-hydrogen`; use `--model` to select another model supported by your Gemini account. API availability, quotas and costs depend on the account.

From the project root, choose one report and a **new** destination directory:

```powershell
python scripts\report_extraction.py extract thomas --out data\report_extractions\thomas-2
python scripts\report_extraction.py validate data\report_extractions\thomas-2
```

Substitute `camp` or `woolsey` and a different output directory for the other reports. If the automated CAL FIRE download returns HTTP 403, open the official URL in your browser and save the page as an HTML file using the normal browser save function. Then provide that local file:

```powershell
python scripts\report_extraction.py extract thomas --html ".\data\Thomas Fire _ CAL FIRE.html" --out data\report_extractions\thomas-2
```

The script labels these files `user_supplied_html`: it cannot authenticate that a local file really came from CAL FIRE. Verify the URL and saved page yourself. If direct access is denied, do not bypass the site's access controls. Every extraction directory preserves a snapshot, but its SHA-256 checksums detect accidental changes; they do not prove source authenticity.

Inspect `source.txt` and `extraction.json` in the output directory. Remove incorrect proposed facts from the JSON rather than approving them. An extraction with no remaining facts cannot be imported. Run `validate` again, then start Neo4j, apply the schema, and explicitly approve only after review:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\apply_schema.ps1
python scripts\report_extraction.py import data\report_extractions\thomas-2 --approve
```

The approval flag is your attestation, not a record of independent expert verification. Imported facts are report-derived claims and may be outdated, incomplete, or conflict with other sources. Importing revised model output adds distinct claims rather than deleting older ones; inspect provenance and reconcile revisions manually before drawing conclusions. Source files are stored locally in the selected output directory, and `source_url`, `source_origin`, and checksums are stored in Neo4j.

## Current verification status

On 2026-12-06, Gemini extracted seven facts from the user-saved Thomas Fire page. Their excerpts were checked against the saved source, and the user approved importing them. Neo4j contains one `DisasterReport`, seven separate `ReportedFact` nodes, and seven `HAS_REPORTED_FACT` links for this report. Repeating the import preserved those counts. The source is labeled `user_supplied_html`, so authenticity of the local copy is not automatically verified.

The automated CAL FIRE download returned HTTP 403. The Camp and Woolsey incident summaries have not yet been extracted or imported; the planned multi-report step remains incomplete. The schema, evidence validation, explicit approval gate, separate graph labels, and stable-key import are also covered by focused tests.
