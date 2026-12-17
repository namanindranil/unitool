-- A separate database for the test suite, so tests never touch local development data.
CREATE DATABASE unitool_test OWNER unitool;
-- The Compose "stack" profile's database.
CREATE DATABASE unitool_stack OWNER unitool;
