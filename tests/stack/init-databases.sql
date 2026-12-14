-- Extra empty databases for the MySQL integration tests; the db container runs this once, on first start.
CREATE DATABASE bmh_transaction_test;
GRANT ALL ON bmh_transaction_test.* TO 'bmh_test'@'%';
CREATE DATABASE bmh_migration_test;
GRANT ALL ON bmh_migration_test.* TO 'bmh_test'@'%';
CREATE DATABASE bmh_injection_test;
GRANT ALL ON bmh_injection_test.* TO 'bmh_test'@'%';
CREATE DATABASE bmh_security_settings_test;
GRANT ALL ON bmh_security_settings_test.* TO 'bmh_test'@'%';
CREATE DATABASE bmh_account_link_test;
GRANT ALL ON bmh_account_link_test.* TO 'bmh_test'@'%';
CREATE DATABASE bmh_cooldown_test;
GRANT ALL ON bmh_cooldown_test.* TO 'bmh_test'@'%';
