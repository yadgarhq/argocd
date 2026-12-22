-- Runbook step 10 of the projects refactor cut-over (yaadgaar #1071, stage PX8).
-- Source: yadgarhq/docs plans/projects-refactor-2026-12-22.md,
-- "The cut-over runbook (R7)", step 10. The statements below are copied from
-- that step exactly; Max's user id and the scratch name are filled in.
--
-- ONLY MAX RUNS THIS FILE, BY HAND, INSIDE THE CUT-OVER WINDOW. No agent, CI
-- job, Argo sync or hook runs it. Nothing in this repository reads it.
--
-- When: after step 9 (this PR merged and `yadgar` synced by hand, so
-- project-db runs migration 8) and BEFORE step 11 (merging PX9).
--
-- How: with the `mariadb` client against project-db, as ONE transaction:
--   START TRANSACTION;  then this file;  then the checks below;
--   COMMIT only when every check holds, otherwise ROLLBACK.
-- This file deliberately carries no START TRANSACTION and no COMMIT.
-- A STATEMENT THAT FAILS (any error, a duplicate key included) MEANS ROLLBACK,
-- NEVER COMMIT: the statements after it depend on it, and a COMMIT would keep
-- a half-converted registry.
--
-- Pre-flight, BEFORE `START TRANSACTION` (expect 0 rows). project-db migration
-- 8 adds UNIQUE uq_project_owner_path (owner_key, path). The R3 UPDATE below
-- makes the `m-agahi/%`, `maxagahi/%` and `quinyx/aws-work` org rows Max's, and
-- the OQ12 strip then turns Max's `local/<seg>/<rest>` into `<rest>` with the
-- same owner_key. A Max row whose stripped name equals one of those org rows
-- is a duplicate key, and the whole strip UPDATE fails. Each row listed here
-- must be resolved with Max (renamed, merged or deleted) before the window
-- goes on. The scratch row is left out: the first DELETE below removes it.
--
--   SELECT l.id, l.path AS max_local_path, o.id AS org_id, o.path AS org_path
--     FROM project l
--     JOIN project o
--       ON o.owner_user_id IS NULL
--      AND o.path = SUBSTRING(l.path, LENGTH(SUBSTRING_INDEX(l.path, '/', 2)) + 2)
--      AND (o.path LIKE 'm-agahi/%' OR o.path LIKE 'maxagahi/%' OR o.path = 'quinyx/aws-work')
--    WHERE l.path LIKE 'local/%/%/%'
--      AND l.owner_user_id = 'yadgar:user:01a14b5f-09cc-778e-a7d2-d73135411799'
--      AND l.path <> 'local/01a14b5f-09cc-778e-a7d2-d73135411799/m-agahi/y1056-e2e-scratch';
--
-- Checks inside the transaction, before COMMIT:
--   - BEFORE the anchor delete (the `m-agahi` / `maxagahi` DELETE below), in
--     task-db: SELECT COUNT(*) FROM task WHERE project_id IN (<the two anchor ids>);
--     is 0. Read the two ids first:
--     SELECT id FROM project WHERE path IN ('m-agahi', 'maxagahi') AND owner_user_id IS NULL;
--   - The final INSERT into project_alias must add exactly ONE row. If it
--     adds 0, ROLLBACK.
--   - After the last statement: no ADR-1767 row is left.
--       SELECT COUNT(*) FROM project WHERE path LIKE 'local/%/%/%';
--     Expect 0; if not 0, ROLLBACK.
--
-- Max's user id: yadgar:user:01a14b5f-09cc-778e-a7d2-d73135411799
-- (argocd/applications/yadgar.yaml:534 when the plan was written).

-- R7: the E2E scratch project
DELETE FROM project WHERE path = 'local/01a14b5f-09cc-778e-a7d2-d73135411799/m-agahi/y1056-e2e-scratch';
-- R3: seeded personal projects become Max's private projects, same ids
UPDATE project
   SET owner_user_id = 'yadgar:user:01a14b5f-09cc-778e-a7d2-d73135411799',
       source_repo = NULL, visibility = 1 /* PRIVATE */,
       version = version + 1, updated_at = CURRENT_TIMESTAMP,
       updated_by = 'yadgar:user:01a14b5f-09cc-778e-a7d2-d73135411799'
 WHERE owner_user_id IS NULL
   AND (path LIKE 'm-agahi/%' OR path LIKE 'maxagahi/%'
        OR path = 'quinyx/aws-work');
-- grants on those rows go (cascade covers only deletes)
DELETE g FROM project_grant g JOIN project p ON p.id = g.project_id
 WHERE p.owner_user_id IS NOT NULL;
-- OQ4: the two anchors are deleted; they hold no data (ADR-0673)
DELETE FROM project WHERE path IN ('m-agahi', 'maxagahi') AND owner_user_id IS NULL;
-- OQ12: ADR-1767 rows of every user: local/<seg>/<rest> becomes <rest>, owner unchanged
UPDATE project SET path = SUBSTRING(path, LENGTH(SUBSTRING_INDEX(path, '/', 2)) + 2),
       version = version + 1, updated_at = CURRENT_TIMESTAMP
 WHERE path LIKE 'local/%/%/%';
-- OQ5: quinyx/aws-work becomes Max's local/aws-work, same id, NO alias.
-- maxagahi/scaleway becomes Max's m-agahi/agahi.online (its git origin),
-- same id, old name kept as Max's alias.
UPDATE project SET path = 'local/aws-work', version = version + 1,
       updated_at = CURRENT_TIMESTAMP
 WHERE path = 'quinyx/aws-work'
   AND owner_user_id = 'yadgar:user:01a14b5f-09cc-778e-a7d2-d73135411799';
UPDATE project SET path = 'm-agahi/agahi.online', version = version + 1,
       updated_at = CURRENT_TIMESTAMP
 WHERE path = 'maxagahi/scaleway'
   AND owner_user_id = 'yadgar:user:01a14b5f-09cc-778e-a7d2-d73135411799';
INSERT INTO project_alias (owner_key, alias_path, project_id)
  SELECT owner_key, 'maxagahi/scaleway', id FROM project
   WHERE path = 'm-agahi/agahi.online'
     AND owner_user_id = 'yadgar:user:01a14b5f-09cc-778e-a7d2-d73135411799';
