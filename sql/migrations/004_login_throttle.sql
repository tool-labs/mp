-- 004: failed logins per account (2026-11).
--
-- The columns are in mentor_auth because that table is never in the public dumps.
-- The old code does not read them: apply BEFORE the new code is deployed.
--
-- Rollback: sql/migrations/004_login_throttle.rollback.sql

-- ma_updated has ON UPDATE, but ALTER TABLE does not change it
ALTER TABLE `mentor_auth`
  ADD `ma_failed_count` smallint unsigned NOT NULL DEFAULT 0 COMMENT 'failed logins since ma_failed_since',
  ADD `ma_failed_since` datetime DEFAULT NULL COMMENT 'first failed login of the current period (UTC)';

INSERT INTO `schema_migrations` (`version`, `description`) VALUES (4, 'failed logins per account');
