-- Runbook step 8 of the projects refactor cut-over (yaadgaar #1071, stage PX8).
-- Source: yadgarhq/docs plans/projects-refactor-2026-12-22.md,
-- "The cut-over runbook (R7)", step 8. The statements below are copied from
-- that step exactly; only the scratch name is filled in.
--
-- ONLY MAX RUNS THIS FILE, BY HAND, INSIDE THE CUT-OVER WINDOW. No agent, CI
-- job, Argo sync or hook runs it. Nothing in this repository reads it.
--
-- When: after step 7 (map.tsv exported from project-db) and BEFORE step 9
-- (merging this PR and syncing `yadgar` by hand). task-db migration 9 boots
-- only once this rewrite is done.
--
-- How: with the `mariadb` client against task-db, as ONE transaction:
--   START TRANSACTION;  then this file;  then the verify queries below;
--   COMMIT only when both verify counts are 0, otherwise ROLLBACK.
-- This file deliberately carries no START TRANSACTION and no COMMIT.
--
-- Before running: replace the PMAP PLACEHOLDER below with the generated
-- INSERT (see the comment there). Run nothing with the placeholder in place:
-- with an empty `pmap` the three UPDATEs change nothing and the final DELETE
-- removes every task_write row.
--
-- Verify (both must be 0 before COMMIT):
--   SELECT COUNT(*) FROM task         WHERE project_id NOT LIKE 'yadgar:project:%';
--   SELECT COUNT(*) FROM task_counter WHERE project_id NOT LIKE 'yadgar:project:%';
--
-- Before the window every stored name is unique across users (M1), so `pmap`
-- needs no owner column.

-- The scratch project's rows go FIRST, while they still carry its name; after
-- the rewrite they would carry an id that step 10 deletes, and become orphans.
DELETE FROM task         WHERE project_id = 'local/01a14b5f-09cc-778e-a7d2-d73135411799/m-agahi/y1056-e2e-scratch';
DELETE FROM task_counter WHERE project_id = 'local/01a14b5f-09cc-778e-a7d2-d73135411799/m-agahi/y1056-e2e-scratch';
DELETE FROM task_write   WHERE project_id = 'local/01a14b5f-09cc-778e-a7d2-d73135411799/m-agahi/y1056-e2e-scratch';
CREATE TEMPORARY TABLE pmap (
  name VARCHAR(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci PRIMARY KEY,
  id   VARCHAR(96) NOT NULL);

-- ======================== PMAP PLACEHOLDER: REPLACE ========================
-- INSERT INTO pmap VALUES (...);   generated from map.tsv
--
-- Generate it at window time from step 7's map.tsv (three tab-separated
-- columns: name, owner or empty, id), for example:
--
--   awk -F'\t' 'BEGIN { print "INSERT INTO pmap (name, id) VALUES" }
--     { gsub(/\\/, "\\\\", $1); gsub(/\x27/, "\\\x27", $1);
--       printf "%s(\x27%s\x27, \x27%s\x27)", (NR > 1 ? ",\n" : ""), $1, $3 }
--     END { print ";" }' map.tsv > pmap-insert.sql
--
-- Check before pasting: one row per line of map.tsv, every id starts
-- `yadgar:project:`, and no name repeats (the PRIMARY KEY refuses a repeat).
-- ===========================================================================

UPDATE task t JOIN pmap m
    ON t.project_id COLLATE utf8mb4_general_ci = m.name SET t.project_id = m.id;
UPDATE task_counter c JOIN pmap m
    ON c.project_id COLLATE utf8mb4_general_ci = m.name SET c.project_id = m.id;
UPDATE task_write w JOIN pmap m
    ON w.project_id COLLATE utf8mb4_general_ci = m.name SET w.project_id = m.id;
DELETE FROM task_write WHERE project_id NOT LIKE 'yadgar:project:%';
