BEGIN;
SET LOCAL search_path = archivio_comunale, pg_catalog;
ALTER TABLE documenti DROP CONSTRAINT IF EXISTS documenti_categoria_check;
ALTER TABLE documenti ADD CONSTRAINT documenti_categoria_check
    CHECK (categoria IN ('ordinanza','determinazione','delibera','Altro'));
CREATE TABLE IF NOT EXISTS altro (
    documento_id bigint PRIMARY KEY REFERENCES documenti(id),
    sottocategoria text
);
ALTER TABLE altro ADD COLUMN IF NOT EXISTS sottocategoria text;

-- I database precedenti possono contenere dati soltanto nella tabella figlia.
DO $$
BEGIN
    IF EXISTS (SELECT FROM information_schema.columns WHERE table_schema='archivio_comunale'
               AND table_name='altro' AND column_name='oggetto') THEN
        IF EXISTS (SELECT FROM altro a JOIN documenti d ON d.id=a.documento_id
                   WHERE a.oggetto <> d.oggetto) THEN
            RAISE EXCEPTION 'Valori discordanti tra altro.oggetto e documenti.oggetto';
        END IF;
        UPDATE documenti d SET oggetto=a.oggetto FROM altro a
        WHERE d.id=a.documento_id AND d.oggetto IS NULL AND a.oggetto IS NOT NULL;
        ALTER TABLE altro DROP COLUMN oggetto;
    END IF;
    IF EXISTS (SELECT FROM information_schema.columns WHERE table_schema='archivio_comunale'
               AND table_name='altro' AND column_name='data_emissione') THEN
        IF EXISTS (SELECT FROM altro a JOIN documenti d ON d.id=a.documento_id
                   WHERE a.data_emissione <> d.data_atto) THEN
            RAISE EXCEPTION 'Valori discordanti tra altro.data_emissione e documenti.data_atto';
        END IF;
        UPDATE documenti d SET data_atto=a.data_emissione FROM altro a
        WHERE d.id=a.documento_id AND d.data_atto IS NULL AND a.data_emissione IS NOT NULL;
        ALTER TABLE altro DROP COLUMN data_emissione;
    END IF;
END $$;
COMMIT;
