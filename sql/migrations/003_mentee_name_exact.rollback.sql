-- Rollback of 003. Fails if two names differ only in case or accents.

ALTER TABLE `mentee` MODIFY `mentee_user_name` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci DEFAULT NULL;
DELETE FROM `schema_migrations` WHERE `version` = 3;
