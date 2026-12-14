# Architecture

## System
```mermaid
flowchart LR
 UI["ui.app and workflow pages"] --> I["core + ingestion"]
 I --> X["extraction"]
 X --> S["semantic"]
 S --> V["validation"]
 V --> R["registry + Alembic"]
 V --> P["reporting"]
 R --> P
 UI --> R
 UI --> P
```

## Document processing
```mermaid
flowchart TD
 B["Filename and bytes"] --> I["ingestion.documents.inspect_document"]
 I -->|rejected| E["DocumentError"]
 I --> C["extraction.classify"]
 C --> D["extraction.digital"]
 C --> O["preprocess + PaddleBackend"]
 D --> L["extraction.layout"]
 O --> L
 L --> R["DocumentResult: page results and issues"]
```

## Semantic extraction
```mermaid
flowchart LR
 P["Page lines and tables"] --> A["semantic.aliases and candidates"]
 A --> N["Normalize and rank"]
 N --> E["Selected field and alternatives"]
 P --> I["semantic.items"]
 I --> R["InvoiceData"]
 E --> R
```

## Validation and duplicate detection
```mermaid
flowchart LR
 I["InvoiceData + Policy"] --> V["validation.service.validate"]
 V --> F["Rules and Decimal reconciliation"]
 I --> D["DuplicateInput"]
 D --> C["Compare authorized session and saved peers"]
 F --> R["ReviewRecord"]
 C --> R
```

## Human review
```mermaid
stateDiagram-v2
 [*] --> awaiting_validation
 awaiting_validation --> validation_completed
 awaiting_validation --> needs_review
 awaiting_validation --> processing_failed
 validation_completed --> needs_review: duplicate candidate
 validation_completed --> under_review
 needs_review --> under_review
 processing_failed --> under_review
 under_review --> ready_for_approval
 ready_for_approval --> under_review: blocking revalidation or candidate
 ready_for_approval --> approved: confirmed decision
 under_review --> rejected
 ready_for_approval --> rejected
 under_review --> duplicate_confirmed
 approved --> under_review: reopen
 rejected --> under_review: reopen
 duplicate_confirmed --> under_review: reopen
```

An improved automated retry can re-route an untouched extraction. Existing human edits and saved versions are protected.

## Database persistence
```mermaid
sequenceDiagram
 participant U as ui.registry
 participant R as Registry.save
 participant D as SQLite
 U->>R: ReviewRecord, Intake, expected revision
 R->>D: BEGIN IMMEDIATE
 R->>D: Write current projections, versions and audit
 alt successful
 R->>D: Commit
 R-->>U: Revision
 else failure
 R->>D: Rollback
 R-->>U: RegistryError
 end
```

## Reports
```mermaid
flowchart LR
 C["ReportConfig"] --> S["reporting.collect"]
 W["Session reviews"] --> S
 R["Registry.reporting_inputs"] --> S
 S --> T["reporting.tables with shared balances"]
 T --> E["reporting.export"]
 T --> X["workbook.render_workbook"]
 X --> E
 E --> D["Session download artifacts"]
```

## Boundaries and trade-offs

`app.py` enters `ui.app.run`. UI pages connect independent services and manage uploads, drafts, extraction results, private previews and generated reports through session state. Demo SQLite is in memory per session. Local mode uses a configured file and optional original retention. The hosted demo forces demo storage. The CPU OCR backend shares model initialization and serializes inference; document results remain session-owned. Core types, geometry, semantic evidence, validation and persistence use separate models to preserve raw values, normalized values and decisions. Current database projections support querying while versions retain original and reviewed snapshots. Reporting batches database reads and shares existing ledger calculations.

Ingestion rejects bad files with `DocumentError`. Page failures can produce partial results with issues. Review raises `ReviewError` on disallowed transitions. Registry writes roll back atomically. Report limits constrain records, cells and bytes. Offline `demo` and `scripts` provide fixtures and evaluation labels outside inference.

[Technical guide](TECHNICAL_GUIDE.md) · [Storage schema](DATABASE_SCHEMA.md) · [Security](SECURITY.md)

