-- CATALOG-VISUAL — the photo inventory of ONE company's device catalogue, in plain SQL (READ ONLY).
--
-- The same report as `python manage.py catalog_photo_inventory --company <slug>` (store/catalog_photo_inventory.py),
-- for a database whose code does not have that command yet: one row per model × finish (a model without any colour has
-- one row, status `no_colour`). `store.test_catalog_photo_inventory` runs THIS file and holds it equal to the command.
--
--   psql "$DATABASE_URL" --csv -v company=<slug> -f backend/scripts/catalog_photo_inventory.sql
--
-- Production (prod-02) is a read: no GO and no lock (AGENTS §10). The session itself is read-only too:
--   docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' blackdog-postgres-1 \
--     sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" --csv -v company=<slug> -f -' \
--     < backend/scripts/catalog_photo_inventory.sql
--
-- An unknown slug is an error (psql exits non-zero), never an empty report. It prints no secret and no personal data:
-- model and option names, counts, statuses and only the HOST of an external cover. Never a person, a licence or
-- attribution text, a source address or a picture's address.
--
-- Rules (the same as the command):
--   * ASCII whitespace at both ends of an address is trimmed (what `urlsplit` drops); whitespace inside is not;
--   * a managed picture: an address that STARTS with `/api/storefront/images/<32 lower-case hex>` followed by `/`, `?`,
--     `#` or its end (`catalog_photo_inventory.shop_public_id`, case-sensitive). The same path under another host is
--     that host's picture (review of #489);
--   * an external cover's host: what `urllib.parse.urlsplit(address).hostname` reads — after `scheme://` or a bare
--     `//`, without user information or port, an IPv6 (or IPvFuture `v…`) literal without its brackets, lower-cased;
--     else `other`. Brackets that hold no IPv6 shape (`[foo]`, `[1.2.3.4]`) are `other`, as `urlsplit` refuses them;
--     a malformed IPv6 such as `[:::::]` is the one known difference (the SQL does not validate the address);
--   * option labels in a list: by their position, then `lower(label)`, then the label, in code-point order (the
--     command does the same). Known caveat: PostgreSQL's `lower()` of a NON-ASCII letter follows the database's
--     LC_CTYPE (with the C locale `Á` stays `Á`), while Python lowers every letter; two labels at the same position
--     that differ only there may list in another order. ASCII labels always agree;
--   * colour dimension (D-PRC-8): the company's attribute with role `color`; with none, its attributes of kind `color`;
--   * a model's options: its palette plus the options of its ACTIVE variants; a finish: a colour of those, or a colour
--     that already has finish pictures; the per-finish variant counts are NEW, active variants only;
--   * a photo is on the shop only when its file is a managed upload of the same company with its licence verified
--     (owner, 2026-11-23); status `ok` / `demo_only` / `pending_verification` / `missing` (`no_colour`: no finish).
\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;
SELECT set_config('catvis.company', :'company', true) AS company \gset

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM store_company WHERE slug = current_setting('catvis.company')) THEN
    RAISE EXCEPTION 'No existe la empresa «%».', current_setting('catvis.company');
  END IF;
END $$;

-- REPORT BEGIN
WITH company AS (
    SELECT id FROM store_company WHERE slug = current_setting('catvis.company')
), dim AS (
    SELECT a.id FROM store_variantattribute a JOIN company c ON a.company_id = c.id WHERE a.role = 'color'
    UNION ALL
    SELECT a.id FROM store_variantattribute a JOIN company c ON a.company_id = c.id
     WHERE a.kind = 'color'
       AND NOT EXISTS (SELECT 1 FROM store_variantattribute r WHERE r.company_id = c.id AND r.role = 'color')
), models AS (
    SELECT m.id, m.name, m.slug, m.published, m.from_reference,
           CASE
             WHEN m.address = '' THEN 'none'
             WHEN m.address ~ '^/api/storefront/images/[0-9a-f]{32}(?:/|$|[?#])' THEN 'managed'
             WHEN m.address ~ '^(?:[a-zA-Z][a-zA-Z0-9+.-]*:)?//(?:[^/?#]*@)?(?:\[(?:[0-9A-Fa-f.]*:[0-9A-Fa-f:.]*|[vV][0-9A-Fa-f]+\.[^]/?#]+)\]|[^/:?#@[]+)(?:[:/?#]|$)'
               THEN 'external ' || lower(btrim(substring(m.address
                      FROM '^(?:[a-zA-Z][a-zA-Z0-9+.-]*:)?//(?:[^/?#]*@)?(\[(?:[0-9A-Fa-f.]*:[0-9A-Fa-f:.]*|[vV][0-9A-Fa-f]+\.[^]/?#]+)\]|[^/:?#@[]+)(?:[:/?#]|$)'), '[]'))
             ELSE 'other'
           END AS cover
      FROM (SELECT p.id, p.name, p.slug, (p.is_published_online AND p.is_active) AS published,
                   p.reference_key <> '' AS from_reference, btrim(p.image_url, E' \t\n\r\f\v') AS address
              FROM store_productmodel p JOIN company c ON p.company_id = c.id) m
), variants AS (
    SELECT p.id, p.product_model_id AS model_id, p.condition_line, p.is_active, p.is_published_online,
           EXISTS (SELECT 1 FROM store_branchstock s WHERE s.product_id = p.id AND s.quantity > 0) AS with_stock
      FROM store_product p JOIN company c ON p.company_id = c.id
     WHERE p.product_model_id IS NOT NULL
), model_options AS (
    SELECT mo.model_id, mo.option_id FROM store_modeloption mo JOIN company c ON mo.company_id = c.id
    UNION
    SELECT v.model_id, pvo.option_id FROM store_productvariantoption pvo JOIN variants v ON v.id = pvo.product_id
     WHERE v.is_active
), options AS (
    SELECT mo.model_id, o.id AS option_id, o.label, o.sort_order, a.role, a.id IN (SELECT id FROM dim) AS is_colour
      FROM model_options mo
      JOIN store_variantoption o ON o.id = mo.option_id
      JOIN store_variantattribute a ON a.id = o.attribute_id
), finishes AS (
    SELECT model_id, option_id FROM options WHERE is_colour
    UNION
    SELECT fi.model_id, fi.color_option_id FROM store_modelfinishimage fi JOIN company c ON fi.company_id = c.id
), colour_of AS (
    SELECT v.model_id, pvo.option_id, v.is_published_online
      FROM variants v JOIN store_productvariantoption pvo ON pvo.product_id = v.id
     WHERE v.condition_line = 'new' AND v.is_active AND pvo.attribute_id IN (SELECT id FROM dim)
), photos AS (
    SELECT fi.model_id, fi.color_option_id AS option_id, fi.is_primary,
           coalesce(si.source_kind, 'unknown') AS kind,
           si.id IS NOT NULL AND si.license_verified_at IS NOT NULL AS verified,
           coalesce(si.license, '') <> '' AS has_license,
           coalesce(si.attribution, '') <> '' AS has_attribution,
           coalesce(si.source_url, '') <> '' AS has_source_url
      FROM store_modelfinishimage fi
      JOIN company c ON fi.company_id = c.id
      LEFT JOIN store_storefrontimage si
             ON si.company_id = fi.company_id
            AND si.public_id = substring(btrim(fi.image_url, E' \t\n\r\f\v')
                                         FROM '^/api/storefront/images/([0-9a-f]{32})(?:/|$|[?#])')
), per_model AS (
    SELECT m.id,
           (SELECT string_agg(label, ', ' ORDER BY sort_order, lower(label) COLLATE "C", label COLLATE "C") FROM options o
             WHERE o.model_id = m.id AND o.role = 'capacity' AND NOT o.is_colour) AS capacities,
           (SELECT string_agg(label, ', ' ORDER BY sort_order, lower(label) COLLATE "C", label COLLATE "C") FROM options o
             WHERE o.model_id = m.id AND o.is_colour) AS colours,
           (SELECT string_agg(label, ', ' ORDER BY sort_order, lower(label) COLLATE "C", label COLLATE "C") FROM options o
             WHERE o.model_id = m.id AND o.role = 'sim' AND NOT o.is_colour) AS sims,
           (SELECT string_agg(label, ', ' ORDER BY sort_order, lower(label) COLLATE "C", label COLLATE "C") FROM options o
             WHERE o.model_id = m.id AND o.role = 'region' AND NOT o.is_colour) AS regions,
           (SELECT count(*) FROM variants v WHERE v.model_id = m.id) AS variants,
           (SELECT count(*) FROM variants v WHERE v.model_id = m.id AND v.condition_line = 'new') AS new_variants,
           (SELECT count(*) FROM variants v WHERE v.model_id = m.id AND v.condition_line <> 'new') AS used_variants,
           (SELECT count(*) FROM variants v WHERE v.model_id = m.id AND v.is_active) AS active_variants,
           (SELECT count(*) FROM variants v WHERE v.model_id = m.id AND v.is_active AND v.is_published_online)
             AS published_variants,
           (SELECT count(*) FROM variants v WHERE v.model_id = m.id AND v.with_stock) AS variants_with_stock
      FROM models m
)
SELECT m.name AS model, m.slug, m.published, m.from_reference, m.cover,
       pm.capacities, pm.colours, pm.sims, pm.regions,
       pm.variants, pm.new_variants, pm.used_variants, pm.active_variants, pm.published_variants,
       pm.variants_with_stock,
       o.label AS finish,
       (o.attribute_id IN (SELECT id FROM dim)
        AND EXISTS (SELECT 1 FROM store_modeloption mo WHERE mo.model_id = m.id AND mo.option_id = f.option_id))
         AS in_palette,
       (SELECT count(*) FROM colour_of x WHERE x.model_id = m.id AND x.option_id = f.option_id) AS finish_new_variants,
       (SELECT count(*) FROM colour_of x WHERE x.model_id = m.id AND x.option_id = f.option_id AND x.is_published_online)
         AS finish_published_new_variants,
       count(p.*) AS photos,
       count(p.*) FILTER (WHERE p.verified) AS public_photos,
       count(p.*) FILTER (WHERE NOT p.verified) AS unverified,
       count(p.*) FILTER (WHERE p.kind = 'own_photo') AS own_photo,
       count(p.*) FILTER (WHERE p.kind = 'supplier_authorized') AS supplier_authorized,
       count(p.*) FILTER (WHERE p.kind = 'licensed_stock') AS licensed_stock,
       count(p.*) FILTER (WHERE p.kind = 'demo') AS demo,
       count(p.*) FILTER (WHERE p.kind NOT IN ('own_photo', 'supplier_authorized', 'licensed_stock', 'demo'))
         AS unknown_source,
       count(p.*) FILTER (WHERE p.has_license) AS with_license_text,
       count(p.*) FILTER (WHERE p.has_attribution) AS with_attribution,
       count(p.*) FILTER (WHERE p.has_source_url) AS with_source_url,
       coalesce(bool_or(p.is_primary), false) AS has_primary,
       CASE
         WHEN f.option_id IS NULL THEN 'no_colour'
         WHEN count(p.*) = 0 THEN 'missing'
         WHEN count(p.*) FILTER (WHERE p.verified) = 0 THEN 'pending_verification'
         WHEN count(p.*) FILTER (WHERE p.verified AND p.kind <> 'demo') = 0 THEN 'demo_only'
         ELSE 'ok'
       END AS status
  FROM models m
  JOIN per_model pm ON pm.id = m.id
  LEFT JOIN finishes f ON f.model_id = m.id
  LEFT JOIN store_variantoption o ON o.id = f.option_id
  LEFT JOIN photos p ON p.model_id = f.model_id AND p.option_id = f.option_id
 GROUP BY m.name, m.slug, m.published, m.from_reference, m.cover, m.id,
          pm.capacities, pm.colours, pm.sims, pm.regions, pm.variants, pm.new_variants, pm.used_variants,
          pm.active_variants, pm.published_variants, pm.variants_with_stock, f.option_id, o.label, o.sort_order,
          o.attribute_id
 ORDER BY m.name, m.id, o.sort_order, o.label
-- REPORT END
;

ROLLBACK;
