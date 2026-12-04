-- CR-0007: traceability of every version (previous version, change description, validation result).
ALTER TABLE document_versions ADD COLUMN parent_version integer;
ALTER TABLE document_versions ADD COLUMN change_description text NOT NULL DEFAULT '';
ALTER TABLE document_versions ADD COLUMN validation jsonb NOT NULL DEFAULT '{}'::jsonb;

-- Immutability now also covers the new columns (only the integrity flag may change).
CREATE OR REPLACE FUNCTION versions_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.document_id, NEW.version, NEW.owner_key, NEW.sha256, NEW.size_bytes, NEW.media_type,
        NEW.original_filename, NEW.page_count, NEW.pdf_version, NEW.encrypted, NEW.active_content,
        NEW.created_at, NEW.created_by, NEW.parent_version, NEW.change_description, NEW.validation)
       IS DISTINCT FROM
       (OLD.document_id, OLD.version, OLD.owner_key, OLD.sha256, OLD.size_bytes, OLD.media_type,
        OLD.original_filename, OLD.page_count, OLD.pdf_version, OLD.encrypted, OLD.active_content,
        OLD.created_at, OLD.created_by, OLD.parent_version, OLD.change_description, OLD.validation) THEN
        RAISE EXCEPTION 'document versions are immutable';
    END IF;
    RETURN NEW;
END $$;
