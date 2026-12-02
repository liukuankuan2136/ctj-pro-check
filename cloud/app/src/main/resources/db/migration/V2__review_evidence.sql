CREATE TABLE review_evidence (
  seq BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE,
  id VARCHAR PRIMARY KEY,
  repo VARCHAR NOT NULL,
  head_sha VARCHAR(64) NOT NULL,
  payload CLOB NOT NULL
);
CREATE INDEX ix_review_evidence_revision ON review_evidence(repo,head_sha,seq);
