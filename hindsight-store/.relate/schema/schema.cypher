CREATE RANGE INDEX `Commit_id` FOR (n:`Commit`) ON (n.`id`);
CREATE RANGE INDEX `File_id` FOR (n:`File`) ON (n.`id`);
CREATE RANGE INDEX `Symbol_id` FOR (n:`Symbol`) ON (n.`id`);
CREATE RANGE INDEX `Test_id` FOR (n:`Test`) ON (n.`id`);
