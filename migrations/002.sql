CREATE TABLE public_doc_text (
    code TEXT NOT NULL, version INTEGER NOT NULL, clauses TEXT NOT NULL,
    PRIMARY KEY(code,version), FOREIGN KEY(code,version) REFERENCES docs(code,version) ON DELETE CASCADE
);
CREATE TABLE private_doc_text (
    code TEXT NOT NULL, version INTEGER NOT NULL, clauses TEXT NOT NULL,
    PRIMARY KEY(code,version), FOREIGN KEY(code,version) REFERENCES docs(code,version) ON DELETE CASCADE
);

INSERT INTO public_doc_text SELECT code,version,clauses FROM docs WHERE kind='public';
INSERT INTO private_doc_text SELECT code,version,clauses FROM docs WHERE kind<>'public';
ALTER TABLE docs DROP COLUMN clauses;

CREATE VIEW public_documents AS
    SELECT docs.*, public_doc_text.clauses
    FROM docs JOIN public_doc_text USING(code,version) WHERE docs.kind='public';
CREATE VIEW private_documents AS
    SELECT docs.*, private_doc_text.clauses
    FROM docs JOIN private_doc_text USING(code,version) WHERE docs.kind<>'public';

PRAGMA user_version=2;
