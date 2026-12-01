CREATE TABLE branch_state (repo VARCHAR NOT NULL, branch VARCHAR NOT NULL, snapshot_id VARCHAR, PRIMARY KEY(repo,branch));
CREATE TABLE snapshots (id VARCHAR PRIMARY KEY, repo VARCHAR NOT NULL, branch VARCHAR NOT NULL, payload CLOB NOT NULL);
CREATE TABLE drafts (repo VARCHAR NOT NULL, branch VARCHAR NOT NULL, actor VARCHAR NOT NULL, payload CLOB NOT NULL, PRIMARY KEY(repo,branch,actor));
CREATE TABLE settings (entry VARCHAR PRIMARY KEY, entry_value VARCHAR NOT NULL);
CREATE TABLE mr (repo VARCHAR NOT NULL, iid BIGINT NOT NULL, payload CLOB NOT NULL, PRIMARY KEY(repo,iid));
CREATE TABLE runs (
  seq BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE, id VARCHAR PRIMARY KEY, repo VARCHAR NOT NULL, iid BIGINT NOT NULL,
  task_key VARCHAR(64) NOT NULL, attempt INT NOT NULL, status VARCHAR NOT NULL, payload CLOB NOT NULL, UNIQUE(task_key,attempt)
);
CREATE INDEX ix_run_mr ON runs(repo,iid,seq);
CREATE INDEX ix_run_status ON runs(status,seq);
CREATE TABLE findings (
  id VARCHAR PRIMARY KEY, repo VARCHAR NOT NULL, iid BIGINT NOT NULL, identity_key VARCHAR NOT NULL,
  assignee VARCHAR, assignment_status VARCHAR NOT NULL, payload CLOB NOT NULL, UNIQUE(repo,iid,identity_key)
);
CREATE INDEX ix_finding_assignee ON findings(repo,assignee);
CREATE INDEX ix_finding_pending ON findings(repo,assignment_status);
CREATE TABLE finding_history (seq BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, finding_id VARCHAR NOT NULL, payload CLOB NOT NULL,
  FOREIGN KEY(finding_id) REFERENCES findings(id));
CREATE INDEX ix_finding_history ON finding_history(finding_id,seq);
