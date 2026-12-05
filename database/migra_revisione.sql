BEGIN;

ALTER TABLE archivio_comunale.file_originali
    ADD COLUMN IF NOT EXISTS da_revisionare boolean;

UPDATE archivio_comunale.file_originali
SET da_revisionare = (documento_id IS NULL)
WHERE da_revisionare IS NULL;

ALTER TABLE archivio_comunale.file_originali
    ALTER COLUMN da_revisionare SET DEFAULT true,
    ALTER COLUMN da_revisionare SET NOT NULL;

COMMIT;
