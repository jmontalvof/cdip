-- CR-0009 (ADR-027): multiformat units, chunk locators and structured datasets. "page" is the unit number of the
-- document: PDF page, spreadsheet sheet, slide, DOCX section or block of lines; the locator gives the exact position.

ALTER TABLE pages DROP CONSTRAINT pages_source_check;
ALTER TABLE pages ADD CONSTRAINT pages_source_check
    CHECK (source IN ('text', 'ocr', 'empty', 'sheet', 'slide', 'section', 'lines', 'path'));
ALTER TABLE chunks DROP CONSTRAINT chunks_source_check;
ALTER TABLE chunks ADD CONSTRAINT chunks_source_check
    CHECK (source IN ('text', 'ocr', 'sheet', 'slide', 'section', 'lines', 'path'));
ALTER TABLE chunks ADD COLUMN locator jsonb;

ALTER TABLE documents ADD COLUMN format text NOT NULL DEFAULT 'pdf';

-- Parquet files live on M04's data volume: <data_dir>/datasets/<document>/<version>/<idx>.parquet (derived data).
CREATE TABLE datasets (
    document_id uuid    NOT NULL,
    version     integer NOT NULL,
    idx         integer NOT NULL CHECK (idx >= 0),
    record      jsonb   NOT NULL,          -- contract docintel.dataset@1.0.0 (without document id and version)
    PRIMARY KEY (document_id, version, idx),
    FOREIGN KEY (document_id, version) REFERENCES documents (document_id, version) ON DELETE CASCADE
);
