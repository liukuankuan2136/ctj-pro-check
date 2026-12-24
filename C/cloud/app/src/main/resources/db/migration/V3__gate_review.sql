CREATE TABLE gate_review (
    repository_id VARCHAR(200) NOT NULL,
    target_branch VARCHAR(255) NOT NULL,
    report_id VARCHAR(64) NOT NULL,
    capability VARCHAR(100) NOT NULL,
    rule_key VARCHAR(150) NOT NULL,
    revision INTEGER NOT NULL,
    payload CLOB NOT NULL,
    PRIMARY KEY (repository_id, target_branch, report_id, capability, rule_key, revision)
);
