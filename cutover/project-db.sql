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
--
-- Checks:
--   - BEFORE the anchor delete (the `m-agahi` / `maxagahi` DELETE below), in
--     task-db: SELECT COUNT(*) FROM task WHERE project_id IN (<the two anchor ids>);
--     is 0. Read the two ids first:
--     SELECT id FROM project WHERE path IN ('m-agahi', 'maxagahi') AND owner_user_id IS NULL;
--   - The final INSERT into project_alias must add exactly ONE row. If it
--     adds 0, ROLLBACK.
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
