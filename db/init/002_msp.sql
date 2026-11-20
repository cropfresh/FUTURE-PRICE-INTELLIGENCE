-- MSP reference prices, CACP official 2025-26 kharif/rabi recommendations (₹/quintal).
-- Used by the best-price recommendation engine as a floor reference, not a market price.
-- Source: https://cacp.gov.in (captured 2026-11-19).

CREATE TABLE IF NOT EXISTS msp_prices (
    commodity      varchar(120) NOT NULL,
    marketing_year varchar(9)   NOT NULL,   -- e.g. '2025-26'
    msp_inr_qtl    numeric      NOT NULL,
    crop_season    varchar(10),             -- kharif / rabi / other
    source         varchar(40)  NOT NULL DEFAULT 'cacp',
    PRIMARY KEY (commodity, marketing_year)
);

INSERT INTO msp_prices (commodity, marketing_year, msp_inr_qtl, crop_season) VALUES
    ('Paddy (Common)',        '2025-26', 2369, 'kharif'),
    ('Paddy Grade - A',       '2025-26', 2413, 'kharif'),
    ('Kharif Maize',          '2025-26', 2400, 'kharif'),
    ('Bajra',                 '2025-26', 2600, 'kharif'),
    ('Jowar (Hybrid)',        '2025-26', 3400, 'kharif'),
    ('Ragi',                  '2025-26', 3954, 'kharif'),
    ('Tur (Arhar)',           '2025-26', 8050, 'kharif'),
    ('Moong',                 '2025-26', 8682, 'kharif'),
    ('Urad',                  '2025-26', 7800, 'kharif'),
    ('Groundnut',             '2025-26', 7263, 'kharif'),
    ('Sunflower',             '2025-26', 7710, 'kharif'),
    ('Soybean',               '2025-26', 5328, 'kharif'),
    ('Sesamum',               '2025-26', 9940, 'kharif'),
    ('Nigerseed',             '2025-26', 8870, 'kharif'),
    ('Cotton (Medium Staple)','2025-26', 7710, 'kharif'),
    ('Cotton (Long Staple)',  '2025-26', 8050, 'kharif'),
    ('Wheat',                 '2025-26', 2425, 'rabi'),
    ('Barley',                '2025-26', 2050, 'rabi'),
    ('Gram (Chana)',          '2025-26', 5875, 'rabi'),
    ('Masoor (Lentil)',       '2025-26', 6425, 'rabi'),
    ('Mustard',               '2025-26', 5950, 'rabi'),
    ('Safflower',             '2025-26', 6900, 'rabi'),
    ('Rape Seed',             '2025-26', 5950, 'rabi'),
    ('Copra',                 '2025-26', 11585, 'other')
ON CONFLICT (commodity, marketing_year) DO NOTHING;
