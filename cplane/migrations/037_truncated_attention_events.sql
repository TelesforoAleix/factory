-- Restore the type lost by the old runner's sentence bound, retaining history.
UPDATE cplane_slices AS s
SET document = jsonb_set(s.document, '{log}', (
    SELECT jsonb_agg(
        CASE WHEN e.value->>'kind' = 'truncated'
                  AND split_part(e.value->>'event', ': ', 1) IN
                      ('question', 'escalation', 'merge', 'node-step', 'owner-check', 'contract-change', 'docs-graph')
                  AND strpos(e.value->>'event', ': ') > 0
        THEN e.value || jsonb_build_object(
            'kind', 'attention',
            'data', jsonb_build_object(
                'attention_kind', split_part(e.value->>'event', ': ', 1),
                'first_line', substr(e.value->>'event', strpos(e.value->>'event', ': ') + 2)))
        ELSE e.value END ORDER BY e.position)
    FROM jsonb_array_elements(s.document->'log') WITH ORDINALITY AS e(value, position)
))
WHERE EXISTS (
    SELECT 1 FROM jsonb_array_elements(s.document->'log') AS e
    WHERE e->>'kind' = 'truncated'
      AND split_part(e->>'event', ': ', 1) IN
          ('question', 'escalation', 'merge', 'node-step', 'owner-check', 'contract-change', 'docs-graph')
      AND strpos(e->>'event', ': ') > 0
);
