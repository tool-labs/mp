-- 003: mentee.mentee_user_name is compared exactly (2026-11).
--
-- The unique key ignored case and accents, so a second mentee with a similar
-- name ("Muller" / "Müller", different accounts on dewiki) could not be added.
-- The web app sorts and searches with COLLATE utf8mb4_unicode_ci, so the order
-- of the lists stays the same. Apply after the code is deployed.
--
-- Rollback: sql/migrations/003_mentee_name_exact.rollback.sql

-- mentee_lastupdate has ON UPDATE, but ALTER TABLE does not change it
ALTER TABLE `mentee` MODIFY `mentee_user_name` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT NULL;

INSERT INTO `schema_migrations` (`version`, `description`) VALUES (3, 'mentee names are compared exactly');
