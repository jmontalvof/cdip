-- CR-0009: multiformat fragments. "page" is the unit number (PDF page, sheet, slide, section, line block) and the
-- locator gives the exact position inside it.

ALTER TABLE chunks DROP CONSTRAINT chunks_source_check;
ALTER TABLE chunks ADD CONSTRAINT chunks_source_check
    CHECK (source IN ('text', 'ocr', 'sheet', 'slide', 'section', 'lines', 'path'));
ALTER TABLE chunks ADD COLUMN locator jsonb;
