BEGIN;

CREATE TABLE IF NOT EXISTS archivio_comunale.buste_firmate (
    sha256 bytea GENERATED ALWAYS AS (sha256(contenuto)) STORED PRIMARY KEY,
    file_pdf_id bigint NOT NULL REFERENCES archivio_comunale.file_originali,
    nome_originale text NOT NULL,
    contenuto bytea NOT NULL
);
CREATE INDEX IF NOT EXISTS buste_per_pdf ON archivio_comunale.buste_firmate(file_pdf_id);

COMMIT;
