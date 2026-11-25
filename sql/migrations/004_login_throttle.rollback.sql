-- Rollback of 004. Deploy the code from before 004 first.

ALTER TABLE `mentor_auth` DROP `ma_failed_count`, DROP `ma_failed_since`;
DELETE FROM `schema_migrations` WHERE `version` = 4;
