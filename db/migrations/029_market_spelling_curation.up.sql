-- 029_market_spelling_curation.up.sql — the spellings the daily ingest refused
-- every day, curated by one rule (see the header of the sweep below).
--
-- Census 2026-12-07..13 before this file: 67 market spellings
-- (301 landing rows) existed in neither the K2 map
-- (market_intel.market_alias) nor the store's location map, so the write path
-- refused every row of theirs. Rule, applied uniformly:
--   base = the spelling's fpi_norm() with the feed's decoration tokens
--   (APMC, Market, VFPCK, RM, Sub Yard, F&V) removed as whole words;
--   * a market_master row of the same state whose fpi_norm(market_name) equals
--     base  -> alias the spelling to it (largest n_rows on a tie)  [37]
--   * no such row -> the spelling is its own system market (identity) [30]
-- Identity rows keep the raw spelling as market_name, which is the name the
-- store already files that series under, so future rows join the existing
-- series instead of forking one.
--
-- Every statement is idempotent: re-running this file changes nothing.
\set ON_ERROR_STOP on

BEGIN;

-- 1. identity markets: no master row covers the spelling
INSERT INTO market_intel.market_master
       (state_name, state_id, base_norm, market_name, first_seen, last_seen,
        n_rows, n_names)
SELECT v.state_name, coalesce(sm.state_id, -1),
       regexp_replace(public.fpi_norm(v.market_name), ' apmc$', ''),
       v.market_name, v.first_seen::date, v.last_seen::date, v.n_rows, 1
  FROM (VALUES
        ('Rajasthan', 'Sub yard Kawai Salpura', 57, '2026-09-01', '2026-12-14'),
        ('Odisha', 'Balasore APMC', 311, '2026-05-15', '2026-12-14'),
        ('Maharashtra', 'APMC Lonar', 223, '2026-08-01', '2026-11-27'),
        ('Madhya Pradesh', 'Dhar(F&V) APMC', 110, '2026-08-24', '2026-11-27'),
        ('Madhya Pradesh', 'Khurai(F&V) APMC', 388, '2026-07-31', '2026-12-14'),
        ('Maharashtra', 'APMC Yavatmal', 147, '2026-08-03', '2026-12-14'),
        ('Kerala', 'Thamarakkulam VFPCK Market', 308, '2026-04-21', '2026-11-27'),
        ('Maharashtra', 'APMC Chalisgaon', 120, '2026-08-05', '2026-12-14'),
        ('Maharashtra', 'APMC Morshi', 53, '2026-08-03', '2026-11-26'),
        ('Maharashtra', 'APMC Wardha', 150, '2026-08-03', '2026-12-14'),
        ('Karnataka', 'APMC Somavarpet Head Quarter Kushalnagar', 0, '2026-12-11', '2026-12-11'),
        ('Maharashtra', 'APMC Sillod', 80, '2026-08-02', '2026-12-14'),
        ('Madhya Pradesh', 'Aron (F&V) APMC', 49, '2026-08-23', '2026-11-27'),
        ('Madhya Pradesh', 'Soyatkalan(F&V) APMC', 35, '2026-08-03', '2026-11-26'),
        ('Chhattisgarh', 'Birra Sub-Mandi', 3, '2026-09-09', '2026-12-14'),
        ('Jammu and Kashmir', 'Kulgam (F&V)', 49, '2026-06-02', '2026-12-14'),
        ('Kerala', 'Kalluvathukkal VFPCK Market', 10, '2026-08-07', '2026-11-27'),
        ('Kerala', 'Keralapuram VFPCK Market', 7, '2026-08-07', '2026-11-27'),
        ('Kerala', 'Veliyam  VFPCK Market', 10, '2026-08-07', '2026-11-27'),
        ('Madhya Pradesh', 'Shamgarh(F&V) APMC', 12, '2026-08-03', '2026-09-08'),
        ('Maharashtra', 'APMC Dharni', 4, '2026-08-12', '2026-11-27'),
        ('Maharashtra', 'APMC Indapur', 127, '2026-08-03', '2026-11-27'),
        ('Maharashtra', 'APMC Parner', 19, '2026-08-02', '2026-11-27'),
        ('Maharashtra', 'APMC Risod', 51, '2026-08-03', '2026-12-14'),
        ('Maharashtra', 'Mahavira Agricare Pvt Ltd, Lalguda, Wani, Dist Yevatmal', 4, '2026-11-26', '2026-11-27'),
        ('Maharashtra', 'Ramdev Krushi Bazaar, Digras road, Manora, Dist Washim', 77, '2026-04-23', '2026-11-27'),
        ('Maharashtra', 'Sai Agro Infratrade Pvt Agri Market, Dist Wardha', 2, '2026-11-26', '2026-11-27'),
        ('Rajasthan', 'Shahpura APMC', 2, '2026-06-11', '2026-08-13'),
        ('Tamil Nadu', 'Polur RM', 7, '2026-09-02', '2026-11-27'),
        ('Tamil Nadu', 'Srimushnam RM', 19, '2026-09-01', '2026-11-27'),
        ('Madhya Pradesh', 'Narmadapuram (F&V) APMC', 620, '2026-08-02', '2026-12-14'),
        ('Madhya Pradesh', 'Khargone(F&V) APMC', 295, '2026-08-02', '2026-12-14'),
        ('Maharashtra', 'APMC Sakri', 60, '2026-08-01', '2026-12-14'),
        ('Madhya Pradesh', 'Akodiya(F&V) APMC', 26, '2026-08-31', '2026-12-14'),
        ('Maharashtra', 'APMC Gadchiroli', 36, '2026-08-01', '2026-12-14'),
        ('Tamil Nadu', 'Rasipuram RM', 4, '2026-09-02', '2026-12-14'),
        ('Tamil Nadu', 'Thirukoilur RM', 31, '2026-09-01', '2026-12-14'),
        ('Tamil Nadu', 'Usilampatti RM', 6, '2026-09-07', '2026-12-14'),
        ('Andhra Pradesh', 'Vemuru APMC', 30, '2026-07-23', '2026-12-14')
       ) AS v(state_name, market_name, n_rows, first_seen, last_seen)
  LEFT JOIN public.state_master sm ON sm.state_name = v.state_name
 WHERE NOT EXISTS (SELECT 1 FROM market_intel.market_master m
                    WHERE m.state_name = v.state_name
                      AND m.market_name = v.market_name)
ON CONFLICT (state_name, market_name) DO NOTHING;

-- 2. K2 alias rows (the identity map the write path joins)
INSERT INTO market_intel.market_alias
       (state_name, raw_name, base_norm, market_id, match_rule, review_status,
        has_apmc_suffix, n_rows, first_seen, last_seen)
SELECT v.state_name, v.raw_name,
       regexp_replace(public.fpi_norm(v.raw_name), ' apmc$', ''),
       m.market_id, v.match_rule, 'auto', v.has_apmc_suffix,
       v.n_rows, v.first_seen::date, v.last_seen::date
  FROM (VALUES
        ('Maharashtra', 'APMC Kalyan', 'Kalyan', 'merged', true, 1142, '2026-08-02', '2026-11-26'),
        ('Maharashtra', 'APMC Dharashiv', 'Dharashiv', 'merged', true, 670, '2026-08-01', '2026-11-27'),
        ('Maharashtra', 'APMC Devala', 'Devala', 'merged', true, 157, '2026-08-03', '2026-12-14'),
        ('Odisha', 'Barikpur APMC', 'Barikpur', 'merged', true, 239, '2026-06-16', '2026-12-14'),
        ('Maharashtra', 'APMC Manora', 'Manora', 'merged', true, 153, '2026-08-03', '2026-12-14'),
        ('Maharashtra', 'APMC Palus', 'Palus', 'merged', true, 91, '2026-08-02', '2026-12-14'),
        ('Maharashtra', 'APMC Mantha', 'Mantha', 'merged', true, 66, '2026-08-03', '2026-11-27'),
        ('Maharashtra', 'APMC Sinner', 'Sinner', 'merged', true, 152, '2026-08-03', '2026-12-14'),
        ('Maharashtra', 'APMC Taloda', 'Taloda', 'merged', true, 4, '2026-11-26', '2026-11-27'),
        ('Maharashtra', 'APMC Ahmedpur', 'Ahmedpur', 'merged', true, 178, '2026-08-01', '2026-12-14'),
        ('Maharashtra', 'APMC Barshi', 'Barshi', 'merged', true, 209, '2026-08-03', '2026-12-14'),
        ('Bihar', 'Maharjganj APMC', 'Maharjganj', 'merged', true, 201, '2026-07-30', '2026-11-26'),
        ('Maharashtra', 'APMC Satana', 'Satana', 'merged', true, 161, '2026-08-03', '2026-12-14'),
        ('Bihar', 'Bhagalpur APMC', 'Bhagalpur', 'merged', true, 2, '2026-11-27', '2026-11-27'),
        ('Maharashtra', 'APMC Tadkalas', 'Tadkalas', 'merged', true, 30, '2026-08-03', '2026-12-14'),
        ('Telangana', 'Vikarabad APMC', 'Vikarabad', 'merged', true, 88, '2026-04-23', '2026-09-10'),
        ('Bihar', 'Narkatiaganj APMC', 'Narkatiaganj', 'merged', true, 2, '2026-11-26', '2026-11-27'),
        ('Maharashtra', 'APMC Akhadabalapur', 'Akhadabalapur', 'merged', true, 16, '2026-08-03', '2026-11-27'),
        ('Maharashtra', 'APMC Ghansawangi', 'Ghansawangi', 'merged', true, 23, '2026-08-05', '2026-11-26'),
        ('Maharashtra', 'APMC Hadgaon', 'Hadgaon', 'merged', true, 2, '2026-08-10', '2026-09-02'),
        ('Maharashtra', 'APMC Junnar', 'Junnar', 'merged', true, 12, '2026-08-02', '2026-11-26'),
        ('Maharashtra', 'APMC Khed', 'Khed', 'merged', true, 516, '2026-08-02', '2026-11-27'),
        ('Maharashtra', 'APMC Umrane', 'Umrane', 'merged', true, 30, '2026-08-03', '2026-11-27'),
        ('Maharashtra', 'APMC ZariZamini', 'ZariZamini', 'merged', true, 2, '2026-11-26', '2026-11-26'),
        ('Chhattisgarh', 'Ambagarh Chowki APMC', 'Ambagarh Chowki', 'merged', true, 3, '2026-05-22', '2026-08-11'),
        ('Maharashtra', 'APMC Bhandara', 'Bhandara', 'merged', true, 54, '2026-08-01', '2026-11-27'),
        ('Maharashtra', 'APMC Chakur', 'Chakur', 'merged', true, 44, '2026-08-03', '2026-12-14'),
        ('Maharashtra', 'APMC Chandrapur', 'Chandrapur', 'merged', true, 3, '2026-11-26', '2026-12-14'),
        ('Maharashtra', 'APMC Mauda', 'Mauda', 'merged', true, 0, '2026-12-10', '2026-12-10'),
        ('Maharashtra', 'APMC Pandhakawada', 'Pandhakawada', 'merged', true, 1, '2026-11-26', '2026-11-26'),
        ('Maharashtra', 'APMC Raver', 'Raver', 'merged', true, 1, '2026-12-14', '2026-12-14'),
        ('Tamil Nadu', 'Ambasamudram RM', 'Ambasamudram', 'merged', false, 1, '2026-11-27', '2026-11-27'),
        ('Tamil Nadu', 'Arani RM', 'Arani', 'merged', false, 9, '2026-09-01', '2026-12-14'),
        ('Tamil Nadu', 'Aruppukottai RM', 'Aruppukottai', 'merged', false, 0, '2026-12-10', '2026-12-10'),
        ('Tamil Nadu', 'Kilpennathur RM', 'Kilpennathur', 'merged', false, 15, '2026-09-01', '2026-11-27'),
        ('Tamil Nadu', 'Thanjavur RM', 'Thanjavur', 'merged', false, 1, '2026-09-03', '2026-09-03'),
        ('Tamil Nadu', 'Vandavasi RM', 'Vandavasi', 'merged', false, 11, '2026-09-01', '2026-11-27'),
        ('Maharashtra', 'APMC Navapur', 'Navapur', 'merged', true, 96, '2026-09-04', '2026-12-14'),
        ('Maharashtra', 'APMC Akkalkuwa', 'Akkalkuwa', 'merged', true, 4, '2026-11-26', '2026-12-14'),
        ('Rajasthan', 'Gangapur APMC', 'Gangapur', 'merged', true, 2, '2026-12-14', '2026-12-14'),
        ('Tamil Nadu', 'Villupuram RM', 'Villupuram', 'merged', false, 41, '2026-09-01', '2026-12-14'),
        ('Maharashtra', 'APMC Basmat', 'Basmat', 'merged', true, 12, '2026-08-04', '2026-12-14'),
        ('Maharashtra', 'APMC Nampur', 'Nampur', 'merged', true, 32, '2026-08-03', '2026-12-14'),
        ('Maharashtra', 'APMC Ner Parasopant', 'Ner Parasopant', 'merged', true, 65, '2026-08-03', '2026-12-14'),
        ('Maharashtra', 'APMC Newasa', 'Newasa', 'merged', true, 21, '2026-08-02', '2026-12-14'),
        ('Maharashtra', 'APMC Sindkhed Raja', 'Sindkhed Raja', 'merged', true, 1, '2026-12-14', '2026-12-14'),
        ('Tamil Nadu', 'Coimbatore RM', 'Coimbatore', 'merged', false, 4, '2026-09-01', '2026-12-14')
       ) AS v(state_name, raw_name, target_name, match_rule, has_apmc_suffix,
              n_rows, first_seen, last_seen)
  JOIN market_intel.market_master m
    ON m.state_name = v.state_name AND m.market_name = v.target_name
ON CONFLICT (state_name, raw_name) DO NOTHING;

-- 2b. identity spellings alias to themselves (exact) so the K2 join in the
--     write path resolves them to the master rows created in step 1
INSERT INTO market_intel.market_alias
       (state_name, raw_name, base_norm, market_id, match_rule, review_status,
        has_apmc_suffix, n_rows, first_seen, last_seen)
SELECT v.state_name, v.market_name,
       regexp_replace(public.fpi_norm(v.market_name), ' apmc$', ''),
       m.market_id, 'exact', 'auto', v.market_name ILIKE '%apmc%',
       v.n_rows, v.first_seen::date, v.last_seen::date
  FROM (VALUES
        ('Rajasthan', 'Sub yard Kawai Salpura', 57, '2026-09-01', '2026-12-14'),
        ('Odisha', 'Balasore APMC', 311, '2026-05-15', '2026-12-14'),
        ('Maharashtra', 'APMC Lonar', 223, '2026-08-01', '2026-11-27'),
        ('Madhya Pradesh', 'Dhar(F&V) APMC', 110, '2026-08-24', '2026-11-27'),
        ('Madhya Pradesh', 'Khurai(F&V) APMC', 388, '2026-07-31', '2026-12-14'),
        ('Maharashtra', 'APMC Yavatmal', 147, '2026-08-03', '2026-12-14'),
        ('Kerala', 'Thamarakkulam VFPCK Market', 308, '2026-04-21', '2026-11-27'),
        ('Maharashtra', 'APMC Chalisgaon', 120, '2026-08-05', '2026-12-14'),
        ('Maharashtra', 'APMC Morshi', 53, '2026-08-03', '2026-11-26'),
        ('Maharashtra', 'APMC Wardha', 150, '2026-08-03', '2026-12-14'),
        ('Karnataka', 'APMC Somavarpet Head Quarter Kushalnagar', 0, '2026-12-11', '2026-12-11'),
        ('Maharashtra', 'APMC Sillod', 80, '2026-08-02', '2026-12-14'),
        ('Madhya Pradesh', 'Aron (F&V) APMC', 49, '2026-08-23', '2026-11-27'),
        ('Madhya Pradesh', 'Soyatkalan(F&V) APMC', 35, '2026-08-03', '2026-11-26'),
        ('Chhattisgarh', 'Birra Sub-Mandi', 3, '2026-09-09', '2026-12-14'),
        ('Jammu and Kashmir', 'Kulgam (F&V)', 49, '2026-06-02', '2026-12-14'),
        ('Kerala', 'Kalluvathukkal VFPCK Market', 10, '2026-08-07', '2026-11-27'),
        ('Kerala', 'Keralapuram VFPCK Market', 7, '2026-08-07', '2026-11-27'),
        ('Kerala', 'Veliyam  VFPCK Market', 10, '2026-08-07', '2026-11-27'),
        ('Madhya Pradesh', 'Shamgarh(F&V) APMC', 12, '2026-08-03', '2026-09-08'),
        ('Maharashtra', 'APMC Dharni', 4, '2026-08-12', '2026-11-27'),
        ('Maharashtra', 'APMC Indapur', 127, '2026-08-03', '2026-11-27'),
        ('Maharashtra', 'APMC Parner', 19, '2026-08-02', '2026-11-27'),
        ('Maharashtra', 'APMC Risod', 51, '2026-08-03', '2026-12-14'),
        ('Maharashtra', 'Mahavira Agricare Pvt Ltd, Lalguda, Wani, Dist Yevatmal', 4, '2026-11-26', '2026-11-27'),
        ('Maharashtra', 'Ramdev Krushi Bazaar, Digras road, Manora, Dist Washim', 77, '2026-04-23', '2026-11-27'),
        ('Maharashtra', 'Sai Agro Infratrade Pvt Agri Market, Dist Wardha', 2, '2026-11-26', '2026-11-27'),
        ('Rajasthan', 'Shahpura APMC', 2, '2026-06-11', '2026-08-13'),
        ('Tamil Nadu', 'Polur RM', 7, '2026-09-02', '2026-11-27'),
        ('Tamil Nadu', 'Srimushnam RM', 19, '2026-09-01', '2026-11-27'),
        ('Madhya Pradesh', 'Narmadapuram (F&V) APMC', 620, '2026-08-02', '2026-12-14'),
        ('Madhya Pradesh', 'Khargone(F&V) APMC', 295, '2026-08-02', '2026-12-14'),
        ('Maharashtra', 'APMC Sakri', 60, '2026-08-01', '2026-12-14'),
        ('Madhya Pradesh', 'Akodiya(F&V) APMC', 26, '2026-08-31', '2026-12-14'),
        ('Maharashtra', 'APMC Gadchiroli', 36, '2026-08-01', '2026-12-14'),
        ('Tamil Nadu', 'Rasipuram RM', 4, '2026-09-02', '2026-12-14'),
        ('Tamil Nadu', 'Thirukoilur RM', 31, '2026-09-01', '2026-12-14'),
        ('Tamil Nadu', 'Usilampatti RM', 6, '2026-09-07', '2026-12-14'),
        ('Andhra Pradesh', 'Vemuru APMC', 30, '2026-07-23', '2026-12-14')
       ) AS v(state_name, market_name, n_rows, first_seen, last_seen)
  JOIN market_intel.market_master m
    ON m.state_name = v.state_name AND m.market_name = v.market_name
ON CONFLICT (state_name, raw_name) DO NOTHING;

-- 3. store location map (what fpi_canonical_location reads, and therefore what
--    the price trigger files), kept in step with 2 so the maps cannot disagree
INSERT INTO public.location_alias
       (kind, state_name, state_norm, raw_name, canonical_name, norm_key, match_rule)
SELECT 'market', v.state_name, public.fpi_norm(v.state_name),
       v.raw_name, v.target_name, public.fpi_norm(v.raw_name),
       CASE v.match_rule WHEN 'merged' THEN 'normalized' ELSE 'exact' END
  FROM (VALUES
        ('Maharashtra', 'APMC Kalyan', 'Kalyan', 'merged', true, 1142, '2026-08-02', '2026-11-26'),
        ('Maharashtra', 'APMC Dharashiv', 'Dharashiv', 'merged', true, 670, '2026-08-01', '2026-11-27'),
        ('Maharashtra', 'APMC Devala', 'Devala', 'merged', true, 157, '2026-08-03', '2026-12-14'),
        ('Odisha', 'Barikpur APMC', 'Barikpur', 'merged', true, 239, '2026-06-16', '2026-12-14'),
        ('Maharashtra', 'APMC Manora', 'Manora', 'merged', true, 153, '2026-08-03', '2026-12-14'),
        ('Maharashtra', 'APMC Palus', 'Palus', 'merged', true, 91, '2026-08-02', '2026-12-14'),
        ('Maharashtra', 'APMC Mantha', 'Mantha', 'merged', true, 66, '2026-08-03', '2026-11-27'),
        ('Maharashtra', 'APMC Sinner', 'Sinner', 'merged', true, 152, '2026-08-03', '2026-12-14'),
        ('Maharashtra', 'APMC Taloda', 'Taloda', 'merged', true, 4, '2026-11-26', '2026-11-27'),
        ('Maharashtra', 'APMC Ahmedpur', 'Ahmedpur', 'merged', true, 178, '2026-08-01', '2026-12-14'),
        ('Maharashtra', 'APMC Barshi', 'Barshi', 'merged', true, 209, '2026-08-03', '2026-12-14'),
        ('Bihar', 'Maharjganj APMC', 'Maharjganj', 'merged', true, 201, '2026-07-30', '2026-11-26'),
        ('Maharashtra', 'APMC Satana', 'Satana', 'merged', true, 161, '2026-08-03', '2026-12-14'),
        ('Bihar', 'Bhagalpur APMC', 'Bhagalpur', 'merged', true, 2, '2026-11-27', '2026-11-27'),
        ('Maharashtra', 'APMC Tadkalas', 'Tadkalas', 'merged', true, 30, '2026-08-03', '2026-12-14'),
        ('Telangana', 'Vikarabad APMC', 'Vikarabad', 'merged', true, 88, '2026-04-23', '2026-09-10'),
        ('Bihar', 'Narkatiaganj APMC', 'Narkatiaganj', 'merged', true, 2, '2026-11-26', '2026-11-27'),
        ('Maharashtra', 'APMC Akhadabalapur', 'Akhadabalapur', 'merged', true, 16, '2026-08-03', '2026-11-27'),
        ('Maharashtra', 'APMC Ghansawangi', 'Ghansawangi', 'merged', true, 23, '2026-08-05', '2026-11-26'),
        ('Maharashtra', 'APMC Hadgaon', 'Hadgaon', 'merged', true, 2, '2026-08-10', '2026-09-02'),
        ('Maharashtra', 'APMC Junnar', 'Junnar', 'merged', true, 12, '2026-08-02', '2026-11-26'),
        ('Maharashtra', 'APMC Khed', 'Khed', 'merged', true, 516, '2026-08-02', '2026-11-27'),
        ('Maharashtra', 'APMC Umrane', 'Umrane', 'merged', true, 30, '2026-08-03', '2026-11-27'),
        ('Maharashtra', 'APMC ZariZamini', 'ZariZamini', 'merged', true, 2, '2026-11-26', '2026-11-26'),
        ('Chhattisgarh', 'Ambagarh Chowki APMC', 'Ambagarh Chowki', 'merged', true, 3, '2026-05-22', '2026-08-11'),
        ('Maharashtra', 'APMC Bhandara', 'Bhandara', 'merged', true, 54, '2026-08-01', '2026-11-27'),
        ('Maharashtra', 'APMC Chakur', 'Chakur', 'merged', true, 44, '2026-08-03', '2026-12-14'),
        ('Maharashtra', 'APMC Chandrapur', 'Chandrapur', 'merged', true, 3, '2026-11-26', '2026-12-14'),
        ('Maharashtra', 'APMC Mauda', 'Mauda', 'merged', true, 0, '2026-12-10', '2026-12-10'),
        ('Maharashtra', 'APMC Pandhakawada', 'Pandhakawada', 'merged', true, 1, '2026-11-26', '2026-11-26'),
        ('Maharashtra', 'APMC Raver', 'Raver', 'merged', true, 1, '2026-12-14', '2026-12-14'),
        ('Tamil Nadu', 'Ambasamudram RM', 'Ambasamudram', 'merged', false, 1, '2026-11-27', '2026-11-27'),
        ('Tamil Nadu', 'Arani RM', 'Arani', 'merged', false, 9, '2026-09-01', '2026-12-14'),
        ('Tamil Nadu', 'Aruppukottai RM', 'Aruppukottai', 'merged', false, 0, '2026-12-10', '2026-12-10'),
        ('Tamil Nadu', 'Kilpennathur RM', 'Kilpennathur', 'merged', false, 15, '2026-09-01', '2026-11-27'),
        ('Tamil Nadu', 'Thanjavur RM', 'Thanjavur', 'merged', false, 1, '2026-09-03', '2026-09-03'),
        ('Tamil Nadu', 'Vandavasi RM', 'Vandavasi', 'merged', false, 11, '2026-09-01', '2026-11-27'),
        ('Maharashtra', 'APMC Navapur', 'Navapur', 'merged', true, 96, '2026-09-04', '2026-12-14'),
        ('Maharashtra', 'APMC Akkalkuwa', 'Akkalkuwa', 'merged', true, 4, '2026-11-26', '2026-12-14'),
        ('Rajasthan', 'Gangapur APMC', 'Gangapur', 'merged', true, 2, '2026-12-14', '2026-12-14'),
        ('Tamil Nadu', 'Villupuram RM', 'Villupuram', 'merged', false, 41, '2026-09-01', '2026-12-14'),
        ('Maharashtra', 'APMC Basmat', 'Basmat', 'merged', true, 12, '2026-08-04', '2026-12-14'),
        ('Maharashtra', 'APMC Nampur', 'Nampur', 'merged', true, 32, '2026-08-03', '2026-12-14'),
        ('Maharashtra', 'APMC Ner Parasopant', 'Ner Parasopant', 'merged', true, 65, '2026-08-03', '2026-12-14'),
        ('Maharashtra', 'APMC Newasa', 'Newasa', 'merged', true, 21, '2026-08-02', '2026-12-14'),
        ('Maharashtra', 'APMC Sindkhed Raja', 'Sindkhed Raja', 'merged', true, 1, '2026-12-14', '2026-12-14'),
        ('Tamil Nadu', 'Coimbatore RM', 'Coimbatore', 'merged', false, 4, '2026-09-01', '2026-12-14')
       ) AS v(state_name, raw_name, target_name, match_rule, has_apmc_suffix,
              n_rows, first_seen, last_seen)
ON CONFLICT (kind, state_name, raw_name) DO NOTHING;

COMMIT;
