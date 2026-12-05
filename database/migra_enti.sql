BEGIN;

UPDATE archivio_comunale.documenti AS d
SET ente = nomi.corretto
FROM (VALUES
    ('comune di pesaro', 'Comune di Pesaro'),
    ('comune di regione marche', 'Regione Marche'),
    ('regione marche', 'Regione Marche'),
    ('comune di provincia di pesaro e urbino', 'Provincia di Pesaro e Urbino'),
    ('provincia di pesaro e urbino', 'Provincia di Pesaro e Urbino')
) AS nomi(precedente, corretto)
WHERE lower(btrim(regexp_replace(d.ente, '[[:space:]]+', ' ', 'g'))) = nomi.precedente
  AND d.ente IS DISTINCT FROM nomi.corretto;

COMMIT;
