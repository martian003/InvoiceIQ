# SQLite schema

The [SQLAlchemy models](../invoiceiq/registry/models.py) and [initial Alembic migration](../migrations/versions/0001_initial_invoice_registry.py) define this schema. The dictionary is taken from a migrated temporary SQLite instance. The invoice primary key also references its source document. Child records for items, taxes, findings, duplicate links, saved versions, audit and payments use invoice foreign keys with cascading deletes. Normal user handling archives rather than deleting saved invoices.

```mermaid
erDiagram
 DOCUMENTS ||--o| INVOICES : describes
 VENDORS o|--o{ INVOICES : supplies
 CUSTOMERS o|--o{ INVOICES : receives
 INVOICES ||--o{ LINE_ITEMS : contains
 INVOICES ||--o{ TAX_BREAKDOWN : records
 INVOICES ||--o{ VALIDATION_RESULTS : has
 INVOICES ||--o{ DUPLICATE_RELATIONSHIPS : source
 INVOICES ||--o{ DUPLICATE_RELATIONSHIPS : candidate
 INVOICES ||--o{ REVIEW_VERSIONS : versions
 INVOICES ||--o{ AUDIT_EVENTS : history
 INVOICES ||--o{ PAYMENTS : ledger
 PAYMENTS o|--o| PAYMENTS : reverses
```

`DecimalText` writes finite base-ten strings into TEXT and returns Decimal without a float conversion. Monetary filters and ordering use the registered decimal collation. NULL remains unknown. Revision zero preserves the original extraction; later saved versions and audit events preserve review decisions. A payment reversal is a signed row tied to the original. Writes use `BEGIN IMMEDIATE`, check revision and uniqueness, and roll back atomically on failure. Reporting uses a bounded read snapshot. SQLite foreign keys are enabled on connection. Alembic upgrades managed databases to head; initialization refuses unmanaged nonempty files.

Demo mode uses a dedicated in-memory database per session. Local mode uses a configured file and optional retained originals. In local mode use **Invoice Registry → Workspace setup and backups → Prepare SQLite backup**. Store downloaded backups privately and verify a restored copy using a separate local path.

## Physical data dictionary

### `alembic_version`

| Column | SQLite type | Nullable | Key |
| --- | --- | --- | --- |
| `version_num` | VARCHAR(32) | No | PK |


### `audit_events`

| Column | SQLite type | Nullable | Key |
| --- | --- | --- | --- |
| `id` | INTEGER | No | PK |
| `invoice_id` | VARCHAR(64) | No | FK → invoices.id |
| `event_key` | VARCHAR(80) | No |  |
| `action` | VARCHAR(40) | No |  |
| `reviewer` | VARCHAR | No |  |
| `created_at` | DATETIME | No |  |
| `details` | JSON | No |  |

- Unique (invoice_id, event_key)

### `customers`

| Column | SQLite type | Nullable | Key |
| --- | --- | --- | --- |
| `id` | INTEGER | No | PK |
| `identity` | VARCHAR(512) | No |  |
| `name` | VARCHAR(255) | No |  |
| `tax_id` | VARCHAR | Yes |  |
| `billing_address` | VARCHAR | Yes |  |
| `shipping_address` | VARCHAR | Yes |  |
| `email` | VARCHAR | Yes |  |
| `phone` | VARCHAR | Yes |  |

- Unique (identity)

### `documents`

| Column | SQLite type | Nullable | Key |
| --- | --- | --- | --- |
| `id` | VARCHAR(64) | No | PK |
| `original_name` | VARCHAR(255) | Yes |  |
| `filename` | VARCHAR(120) | No |  |
| `sha256` | VARCHAR(64) | Yes |  |
| `format` | VARCHAR(16) | No |  |
| `size_bytes` | INTEGER | Yes |  |
| `page_count` | INTEGER | Yes |  |
| `processing_method` | VARCHAR(24) | Yes |  |
| `processing_status` | VARCHAR(32) | No |  |
| `source` | VARCHAR(24) | No |  |
| `uploaded_at` | DATETIME | Yes |  |
| `processed_at` | DATETIME | Yes |  |
| `duration` | FLOAT | Yes |  |
| `original_bytes` | BLOB | Yes |  |

- Unique (sha256)
- Index `ix_documents_source` (source)

### `duplicate_relationships`

| Column | SQLite type | Nullable | Key |
| --- | --- | --- | --- |
| `id` | INTEGER | No | PK |
| `invoice_id` | VARCHAR(64) | No | FK → invoices.id |
| `candidate_id` | VARCHAR(64) | No | FK → invoices.id |
| `classification` | VARCHAR | No |  |
| `evidence` | JSON | No |  |
| `decision` | VARCHAR | Yes |  |

- Unique (invoice_id, candidate_id)
- Index `ix_duplicate_relationships_candidate_id` (candidate_id)
- Check `invoice_id <> candidate_id`

### `invoices`

| Column | SQLite type | Nullable | Key |
| --- | --- | --- | --- |
| `id` | VARCHAR(64) | No | PK FK → documents.id |
| `vendor_id` | INTEGER | Yes | FK → vendors.id |
| `customer_id` | INTEGER | Yes | FK → customers.id |
| `number` | VARCHAR(100) | Yes |  |
| `invoice_date` | DATE | Yes |  |
| `due_date` | DATE | Yes |  |
| `purchase_order` | VARCHAR | Yes |  |
| `invoice_type` | VARCHAR | Yes |  |
| `currency` | VARCHAR(3) | Yes |  |
| `subtotal` | TEXT | Yes |  |
| `discount` | TEXT | Yes |  |
| `shipping` | TEXT | Yes |  |
| `additional_charges` | TEXT | Yes |  |
| `total_tax` | TEXT | Yes |  |
| `grand_total` | TEXT | Yes |  |
| `extracted_paid` | TEXT | Yes |  |
| `extracted_due` | TEXT | Yes |  |
| `opening_override` | TEXT | Yes |  |
| `payment_terms` | VARCHAR | Yes |  |
| `review_status` | VARCHAR(32) | No |  |
| `validation_status` | VARCHAR(32) | No |  |
| `revision` | INTEGER | No |  |
| `created_at` | DATETIME | No |  |
| `updated_at` | DATETIME | No |  |
| `archived_at` | DATETIME | Yes |  |

- Index `ix_invoices_due_date` (due_date)
- Index `ix_invoices_invoice_date` (invoice_date)
- Index `ix_invoices_number` (number)
- Index `ix_invoices_reporting` (archived_at, review_status, currency, invoice_date)
- Index `ix_invoices_vendor_id` (vendor_id)

### `line_items`

| Column | SQLite type | Nullable | Key |
| --- | --- | --- | --- |
| `id` | INTEGER | No | PK |
| `invoice_id` | VARCHAR(64) | No | FK → invoices.id |
| `position` | INTEGER | No |  |
| `description` | VARCHAR | Yes |  |
| `sku` | VARCHAR | Yes |  |
| `quantity` | TEXT | Yes |  |
| `unit` | VARCHAR | Yes |  |
| `currency` | VARCHAR(3) | Yes |  |
| `unit_price` | TEXT | Yes |  |
| `discount` | TEXT | Yes |  |
| `tax_rate` | TEXT | Yes |  |
| `tax_amount` | TEXT | Yes |  |
| `total` | TEXT | Yes |  |

- Unique (invoice_id, position)

### `payments`

| Column | SQLite type | Nullable | Key |
| --- | --- | --- | --- |
| `id` | VARCHAR(64) | No | PK |
| `invoice_id` | VARCHAR(64) | No | FK → invoices.id |
| `paid_on` | DATE | No |  |
| `amount` | TEXT | No |  |
| `currency` | VARCHAR(3) | No |  |
| `method` | VARCHAR | Yes |  |
| `reference` | VARCHAR | Yes |  |
| `notes` | VARCHAR | Yes |  |
| `reverses_id` | VARCHAR(64) | Yes | FK → payments.id |
| `created_at` | DATETIME | No |  |

- Unique (reverses_id)
- Index `ix_payments_invoice_date` (invoice_id, paid_on)

### `review_versions`

| Column | SQLite type | Nullable | Key |
| --- | --- | --- | --- |
| `id` | INTEGER | No | PK |
| `invoice_id` | VARCHAR(64) | No | FK → invoices.id |
| `revision` | INTEGER | No |  |
| `snapshot` | JSON | No |  |
| `created_at` | DATETIME | No |  |

- Unique (invoice_id, revision)

### `tax_breakdown`

| Column | SQLite type | Nullable | Key |
| --- | --- | --- | --- |
| `id` | INTEGER | No | PK |
| `invoice_id` | VARCHAR(64) | No | FK → invoices.id |
| `kind` | VARCHAR(16) | No |  |
| `rate` | TEXT | Yes |  |
| `base` | TEXT | Yes |  |
| `amount` | TEXT | Yes |  |

- Unique (invoice_id, kind)

### `validation_results`

| Column | SQLite type | Nullable | Key |
| --- | --- | --- | --- |
| `id` | INTEGER | No | PK |
| `invoice_id` | VARCHAR(64) | No | FK → invoices.id |
| `rule` | VARCHAR | No |  |
| `category` | VARCHAR | No |  |
| `severity` | VARCHAR | No |  |
| `status` | VARCHAR | No |  |
| `observed` | VARCHAR | Yes |  |
| `expected` | VARCHAR | Yes |  |
| `explanation` | VARCHAR | No |  |
| `details` | JSON | No |  |

- Index `ix_validation_results_invoice_id` (invoice_id)

### `vendors`

| Column | SQLite type | Nullable | Key |
| --- | --- | --- | --- |
| `id` | INTEGER | No | PK |
| `identity` | VARCHAR(512) | No |  |
| `name` | VARCHAR(255) | No |  |
| `normalized_name` | VARCHAR(255) | No |  |
| `tax_id` | VARCHAR(120) | Yes |  |
| `address` | VARCHAR | Yes |  |
| `email` | VARCHAR | Yes |  |
| `phone` | VARCHAR | Yes |  |
| `created_at` | DATETIME | No |  |
| `updated_at` | DATETIME | No |  |

- Unique (identity)
- Index `ix_vendors_normalized_name` (normalized_name)
- Index `ix_vendors_tax_id` (tax_id)
