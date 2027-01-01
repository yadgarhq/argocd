"""`scripts/migration_classifier.py`: which added -db migration auto-pin admits (ADR-1099, car C10 part 3).

PURE. The classifier reads the Rust `sql:` expression of one migration and
nothing else, so every case here is a string.

One constructed case per arm:

- the Rust literal: a plain, a continued (`\\` + newline), an escaped and a raw
  literal decode to the bytes rustc builds; `format!`, `concat!` and a const
  are non-literal and red;
- the lexer: a `;` inside a string, a backtick identifier or a comment does not
  split; a second statement is red, one trailing `;` is not; an executable
  comment, an unterminated literal and a backslash in a string are red;
- class A: CREATE TABLE green, with its own CHECK, FOREIGN KEY and UNIQUE KEY
  and a LIKE inside a CHECK; OR REPLACE, TEMPORARY, a SELECT anywhere, `LIKE
  t`, `(LIKE t)`, `(VALUES …)`, `(TABLE t)`, `(WITH …)` red; a name qualified by another database is red in every class;
- class B: a non-unique CREATE INDEX green; UNIQUE, FULLTEXT, ALGORITHM and
  LOCK red; the PostgreSQL form `ON t USING <method> (cols) [WITH (...)]`
  green for an allowlisted method (yaadgaar 1164), with memory-db v0.4.0's
  bm25 migration; an unknown method, a method in the MySQL trailing slot, an
  expression, an operator class off the pgvector allowlist, WHERE, INCLUDE, TABLESPACE, a non-literal
  WITH value, an off-list method (brin, spgist), a NULL storage parameter
  and a PostgreSQL reserved word as a name red;
- pgvector (yaadgaar 1172, memory-db M18): memory-db#30's two exact
  migrations green, `VECTOR(384)` as class C and `hnsw (embedding
  vector_cosine_ops) WITH (m = 16, ef_construction = 64)` as class B;
  VECTOR(0), VECTOR(-1), VECTOR(2001), a VECTOR with no or a non-integer
  dimension, any other operator class (vector_l2_ops, halfvec_cosine_ops),
  vector_cosine_ops on a method other than hnsw, a quoted, qualified,
  parameterised or ordered operator class, an expression key, an unknown
  WITH key and an out-of-range or non-integer m or ef_construction red;
- text PostgreSQL splits otherwise (review of argocd#318), red in every
  class for every module: a `#` comment, a nested `/*`, a `--` with no space
  after it, a carriage return inside a `--` comment (delta re-review) and a
  `$` outside a literal, with each smuggle a reviewer found, the overlapping
  `/*/*/` included, and the green boundary cases beside them;
- class C: ADD COLUMN nullable or NOT NULL DEFAULT <literal> green, every spec;
  NOT NULL without a default, a non-literal default, AUTO_INCREMENT, a
  generated column, an inline UNIQUE / CHECK / REFERENCES, ALGORITHM=, a type
  outside the allowlist (SERIAL is BIGINT AUTO_INCREMENT UNIQUE) and a spec
  that is not ADD COLUMN red;
- class D: an INSERT is red with an empty allowlist, green only for an entry of
  its module and exact table whose columns are exactly the INSERT's (ADR-1102),
  with one single-quoted ASCII string, number, NULL, TRUE or FALSE per column in
  every row; INSERT ... SELECT, a subquery, ON DUPLICATE, SET, RETURNING, a
  qualified name, a repeated column, a count mismatch and any other value red;
  an unusable allowlist makes every INSERT red with its reason, DDL untouched;
- everything else (UPDATE, DELETE, DROP, RENAME, MODIFY, ADD CONSTRAINT,
  unparseable) red;
- security review of argocd#214: class A table options are a positive list
  (ENGINE=InnoDB, CHARSET, COLLATE, COMMENT, each once); the lexer is ASCII (a
  Unicode space, a non-ASCII digit or letter outside a literal is red); a
  TIMESTAMP needs explicit NULL or a literal DEFAULT; a repeated column
  attribute is red; an invalid `\\u{…}` escape is non-literal, not a crash;
- yaadgaar 1527: each MariaDB-only shape (table options, backticks, the
  MariaDB index form's prefix and trailing options, MariaDB column types and
  attributes, INSERT IGNORE) is red on memory-db and wiki-db and stays green
  on iam-db; an unknown bm25 text_config is red; wiki-db migration 4's
  `COLLATE "C"` stays red (yaadgaar 1528).
"""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]

_spec = importlib.util.spec_from_file_location("migration_classifier", REPOSITORY / "scripts" / "migration_classifier.py")
mc = importlib.util.module_from_spec(_spec)
sys.modules["migration_classifier"] = mc
_spec.loader.exec_module(mc)


def lit(sql: str) -> str:
    """`sql` as the Rust expression a -db module writes: `"…".into()`."""
    return '"' + sql.replace("\\", "\\\\").replace('"', '\\"') + '".into()'


def verdict(sql: str, allowlist: tuple = (), module: str = "iam-db") -> "mc.MigrationVerdict":
    return mc.classify(lit(sql), module=module, allowlist=allowlist)


def green(sql: str, allowlist: tuple = (), module: str = "iam-db") -> str:
    found = verdict(sql, allowlist, module)
    assert found.admitted, found.reason
    return found.statement_class


def red(sql: str, allowlist: tuple = (), module: str = "iam-db") -> str:
    found = verdict(sql, allowlist, module)
    assert not found.admitted, (sql, found.statement_class)
    return found.reason


# yaadgaar 1356: the PostgreSQL index form is admitted only for a module on PostgreSQL (`POSTGRES_MODULES`).
def pg_green(sql: str) -> str:
    return green(sql, module="memory-db")


def pg_red(sql: str) -> str:
    return red(sql, module="memory-db")


# ── the Rust literal ────────────────────────────────────────────────────────


def test_a_plain_literal_decodes_to_its_bytes_and_checksum() -> None:
    found = mc.classify('"CREATE TABLE t (id INT)"\n            .into()', module="iam-db", allowlist=())
    assert found.sql == "CREATE TABLE t (id INT)"
    assert found.checksum == hashlib.sha256(b"CREATE TABLE t (id INT)").hexdigest()


@pytest.mark.parametrize(
    ("expression", "decoded"),
    [
        pytest.param('"a\\\n      b".into()', "ab", id="continuation-skips-the-newline-and-indent"),
        pytest.param('"a\\n\\t\\\\\\"\\x41\\u{e9}".to_string()', 'a\n\t\\"Aé', id="escapes"),
        pytest.param('r#"a "quoted" b"#.into()', 'a "quoted" b', id="raw-hashes"),
        pytest.param('r"a\\nb".to_owned()', "a\\nb", id="raw-keeps-backslash"),
        pytest.param('r##"a"#b"##.into()', 'a"#b', id="raw-longer-hash-delimiter"),
        pytest.param('String::from("x")', "x", id="string-from"),
        pytest.param('"line one\r\n  two".into()', "line one\n  two", id="crlf-is-lf"),
    ],
)
def test_the_rust_literal_decodes_as_rustc_does(expression: str, decoded: str) -> None:
    assert mc.rust_literal(expression) == decoded


@pytest.mark.parametrize(
    "expression",
    [
        pytest.param('format!("ALTER TABLE task ADD CONSTRAINT {TITLE_CHECK} CHECK (1)")', id="format"),
        pytest.param('concat!("CREATE TABLE ", "t (id INT)").into()', id="concat"),
        pytest.param("CREATE_T.into()", id="const"),
        pytest.param("CREATE_T", id="bare-const"),
        pytest.param('"CREATE TABLE t (id INT)".into() // trailing', id="comment"),
        pytest.param('b"CREATE TABLE t (id INT)".into()', id="byte-string"),
        pytest.param('"CREATE TABLE t (id INT)".replace("t", "u")', id="method"),
        pytest.param('"unknown \\q escape".into()', id="bad-escape"),
        pytest.param('r#"a"#.to_string() + X + r#"b"#', id="raw-plus-raw"),
        pytest.param('"a".to_string() + &x + "b"', id="plain-plus-plain"),
        pytest.param('concat!("a", X)', id="concat-const"),
        pytest.param('r#"a"# r#"b"#', id="adjacent-raw"),
        pytest.param('r#"a"#r#"b"#.into()', id="adjacent-raw-no-space"),
        pytest.param('String::from(r#"a"#.to_string() + X + r#"b"#)', id="string-from-raw-plus"),
        pytest.param('"a\\" + X + "b".into()', id="escaped-quote-plus"),
    ],
)
def test_a_non_literal_sql_is_red(expression: str) -> None:
    found = mc.classify(expression, module="task-db", allowlist=())
    assert not found.admitted and "non-literal" in found.reason, found.reason
    assert found.checksum is None


# ── the lexer ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE TABLE t (a VARCHAR(8) NOT NULL DEFAULT 'x;y')", id="string"),
        pytest.param("CREATE TABLE `t;u` (a INT)", id="backtick"),
        pytest.param("CREATE TABLE t (a INT) -- a; b\n", id="dash-comment"),
        pytest.param("CREATE TABLE t (a INT /* a; b */)", id="block-comment"),
        pytest.param("CREATE TABLE t (a VARCHAR(8) NOT NULL DEFAULT 'it''s;')", id="doubled-quote"),
    ],
)
def test_a_semicolon_in_a_string_comment_or_backtick_does_not_split(sql: str) -> None:
    assert green(sql) == "A"


def test_a_semicolon_in_a_double_quoted_text_does_not_split() -> None:
    """Moved out of the green list above (yaadgaar 511): a double-quoted text is red now (an identifier under
    ANSI_QUOTES), but the lexer still reads it as one token, so the statement is one, not two."""
    sql = 'CREATE TABLE t (a VARCHAR(8) NOT NULL DEFAULT "x;y")'
    assert len(mc.statements(sql)) == 1
    assert "ANSI_QUOTES" in red(sql)


def test_one_trailing_semicolon_is_one_statement() -> None:
    assert green("CREATE TABLE t (a INT);\n") == "A"


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE TABLE t (a INT); CREATE TABLE u (a INT)", id="two-green"),
        pytest.param(
            "CREATE TABLE IF NOT EXISTS l (id TINYINT) ENGINE=InnoDB; INSERT IGNORE INTO l (id) VALUES (1)",
            id="project-db-5",
        ),
        pytest.param("CREATE TABLE t (a INT);;", id="double-trailing"),
        pytest.param("; CREATE TABLE t (a INT)", id="leading"),
    ],
)
def test_a_multi_statement_migration_is_red(sql: str) -> None:
    assert "multi-statement" in red(sql)


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE TABLE t (a INT) /*! , b INT */", id="mysql"),
        pytest.param("CREATE TABLE t (a INT) /*M!100100 , b INT */", id="mariadb"),
        pytest.param("CREATE TABLE t (a INT) /*!50001 ; DROP TABLE x */", id="hidden-drop"),
    ],
)
def test_executable_comments_are_red(sql: str) -> None:
    assert "executable comment" in red(sql)


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE TABLE t (a VARCHAR(8) DEFAULT 'open", id="unterminated-string"),
        pytest.param("CREATE TABLE t (a INT) /* open", id="unterminated-comment"),
        pytest.param("CREATE TABLE `t (a INT)", id="unterminated-backtick"),
        pytest.param("CREATE TABLE t (a VARCHAR(8) DEFAULT 'x\\'; DROP TABLE u; -- ')", id="backslash"),
        pytest.param("CREATE TABLE t (a INT", id="unbalanced-paren"),
        pytest.param("CREATE TABLE t (a INT))", id="extra-close-paren"),
        pytest.param("", id="empty"),
        pytest.param("   -- only a comment\n", id="comment-only"),
        pytest.param("CREATE TABLE t (a INT) \x01", id="stray-character"),
    ],
)
def test_an_unparseable_statement_is_red(sql: str) -> None:
    assert "unparseable" in red(sql)


# ── class A: CREATE TABLE ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE TABLE t (id BIGINT PRIMARY KEY)", id="plain"),
        pytest.param("create table if not exists t (id INT) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4", id="if-not-exists"),
        pytest.param(
            "CREATE TABLE p (id TINYINT NOT NULL PRIMARY KEY, team VARCHAR(96), UNIQUE KEY uq (team),"
            " CONSTRAINT ck CHECK (id = 1), CONSTRAINT fk FOREIGN KEY (team) REFERENCES t (id) ON DELETE CASCADE)",
            id="own-constraints",
        ),
        pytest.param("CREATE TABLE p (path VARCHAR(9), CHECK ((path LIKE 'local/%')))", id="like-in-check"),
    ],
)
def test_create_table_is_class_a(sql: str) -> None:
    assert green(sql) == "A"


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE OR REPLACE TABLE t (id INT)", id="or-replace"),
        pytest.param("CREATE TEMPORARY TABLE t (id INT)", id="temporary"),
        pytest.param("CREATE TABLE t (id INT) SELECT id FROM u", id="select"),
        pytest.param("CREATE TABLE t (id INT) AS SELECT id FROM u", id="as-select"),
        pytest.param("CREATE TABLE t AS SELECT id FROM u", id="no-columns"),
        pytest.param("CREATE TABLE t LIKE u", id="like"),
        pytest.param("CREATE TABLE t (LIKE u)", id="paren-like"),
        pytest.param("CREATE TABLE t (SELECT id FROM u)", id="paren-select"),
        pytest.param("CREATE TABLE t (id INT, CHECK (id IN (SELECT 1)))", id="select-inside"),
        pytest.param("CREATE TABLE t (VALUES (1))", id="paren-values"),
        pytest.param("CREATE TABLE t (TABLE u)", id="paren-table"),
        pytest.param("CREATE TABLE t (WITH c AS (SELECT 1) SELECT * FROM c)", id="paren-with"),
        pytest.param("CREATE TABLE t ((SELECT 1))", id="nested-paren"),
        pytest.param("CREATE TABLE t (id INT) VALUES (1)", id="trailing-values"),
        pytest.param("CREATE TABLE t (id INT) TABLE u", id="trailing-table"),
    ],
)
def test_create_or_replace_select_like_are_red(sql: str) -> None:
    red(sql)


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE TABLE db.t (id INT)", id="create-table"),
        pytest.param("CREATE INDEX ix ON db.t (a)", id="create-index"),
        pytest.param("ALTER TABLE db.t ADD COLUMN a INT NULL", id="alter-table"),
    ],
)
def test_a_name_qualified_by_another_database_is_red(sql: str) -> None:
    assert "qualified" in red(sql)


# ── class B: CREATE INDEX ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE INDEX ix ON t (a)", id="plain"),
        pytest.param("CREATE INDEX IF NOT EXISTS ix ON t (a, b(16) DESC) USING BTREE COMMENT 'x'", id="options"),
    ],
)
def test_a_non_unique_create_index_is_class_b(sql: str) -> None:
    assert green(sql) == "B"


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE UNIQUE INDEX ix ON t (a)", id="unique"),
        pytest.param("CREATE FULLTEXT INDEX ix ON t (a)", id="fulltext"),
        pytest.param("CREATE OR REPLACE INDEX ix ON t (a)", id="or-replace"),
        pytest.param("CREATE INDEX ix ON t (a) ALGORITHM=INPLACE", id="algorithm"),
        pytest.param("CREATE INDEX ix ON t (a) LOCK=NONE", id="lock"),
        pytest.param("CREATE INDEX ix ON t ((a + 1))", id="expression"),
    ],
)
def test_a_unique_or_optioned_index_is_red(sql: str) -> None:
    red(sql)


# ── class B, the PostgreSQL form (yaadgaar 1164) ────────────────────────────


@pytest.mark.parametrize("method", ["btree", "hash", "gin", "gist", "bm25", "BTREE", "Gin"])
def test_the_postgresql_index_form_is_class_b_for_an_allowlisted_method(method: str) -> None:
    assert pg_green(f"CREATE INDEX ix ON t USING {method} (a, b DESC)") == "B"


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE INDEX memory_bm25_english ON memory USING bm25 (content) WITH (text_config = 'english')", id="memory-db-3"),
        pytest.param("CREATE INDEX IF NOT EXISTS ix ON t USING hnsw (e vector_cosine_ops) WITH (m = 16, ef_construction = 64)", id="two-numbers"),
        pytest.param("CREATE INDEX ix ON t USING gin (a) WITH (fastupdate = off)", id="off"),
    ],
)
def test_the_postgresql_index_form_takes_a_with_clause_of_literals(sql: str) -> None:
    assert pg_green(sql) == "B"


def test_the_real_memory_db_bm25_migration_is_class_b() -> None:
    """memory-db v0.4.0 `src/schema.rs`, migration 3, as the module writes it (a `\\` line continuation)."""
    expression = '"CREATE INDEX memory_bm25_english ON memory USING bm25 (content) \\\n              WITH (text_config = \'english\')"\n            .into()'
    found = mc.classify(expression, module="memory-db", allowlist=())
    assert found.admitted and found.statement_class == "B", found.reason
    sql = "CREATE INDEX memory_bm25_english ON memory USING bm25 (content) WITH (text_config = 'english')"
    assert found.sql == sql and found.checksum == hashlib.sha256(sql.encode()).hexdigest()


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE INDEX ix ON t USING foo (a)", id="unknown-method"),
        pytest.param("CREATE INDEX ix ON t USING (a)", id="no-method"),
        pytest.param("CREATE INDEX ix ON t (a) USING GIN", id="mysql-slot-takes-btree-hash-only"),
        pytest.param("CREATE INDEX ix ON t USING btree (a(16))", id="expression-not-prefix"),
        pytest.param("CREATE INDEX ix ON t USING btree (a text_pattern_ops)", id="opclass"),
        pytest.param("CREATE INDEX ix ON t USING btree ((a + 1))", id="expression"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) COMMENT 'x'", id="comment"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) USING BTREE", id="second-using"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WHERE a > 1", id="partial"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) INCLUDE (b)", id="include"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) TABLESPACE x", id="tablespace"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH (f = g + 1)", id="with-expression"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH (f = \"x\")", id="with-double-quoted"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH (f = 1, f = 2)", id="with-twice"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH ()", id="with-empty"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH (f = 1) WITH (g = 2)", id="two-with"),
        pytest.param("CREATE INDEX CONCURRENTLY ix ON t USING btree (a)", id="concurrently"),
        pytest.param("CREATE INDEX ON t USING btree (a)", id="nameless"),
        pytest.param("CREATE INDEX ix ON ONLY t USING btree (a)", id="only"),
        pytest.param("CREATE UNIQUE INDEX ix ON t USING btree (a)", id="unique"),
        pytest.param("CREATE INDEX ix ON s.t USING btree (a)", id="qualified"),
    ],
)
def test_the_postgresql_index_form_is_red_outside_its_grammar(sql: str) -> None:
    pg_red(sql)


@pytest.mark.parametrize("method", ["brin", "spgist", "ivfflat", "rum"])
def test_a_real_postgresql_method_off_the_allowlist_is_red(method: str) -> None:
    assert "access method" in pg_red(f"CREATE INDEX ix ON t USING {method} (a)")


def test_a_null_storage_parameter_is_red() -> None:
    assert "storage parameter" in pg_red("CREATE INDEX ix ON t USING btree (a) WITH (f = NULL)")


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE INDEX CONCURRENTLY ON t USING btree (a)", id="concurrently-as-name"),
        pytest.param("CREATE INDEX IF NOT EXISTS concurrently ON t USING btree (a)", id="concurrently-lower"),
        pytest.param("CREATE INDEX ix ON t USING btree (current_user)", id="current_user"),
        pytest.param("CREATE INDEX ix ON t USING btree (a, current_date)", id="current_date"),
        pytest.param("CREATE INDEX ix ON t USING btree (session_user)", id="session_user"),
        pytest.param("CREATE INDEX ix ON t USING btree (localtime)", id="localtime"),
        pytest.param("CREATE INDEX ix ON t USING btree (asc)", id="asc"),
        pytest.param("CREATE INDEX ix ON t USING btree (left)", id="type-func-name-keyword"),
        pytest.param("CREATE INDEX ix ON user USING btree (a)", id="table"),
    ],
)
def test_a_postgresql_reserved_word_as_a_name_is_red_in_the_postgresql_form(sql: str) -> None:
    assert "reserved word" in pg_red(sql)


def test_the_reserved_words_are_postgresql_17s_two_reserved_categories() -> None:
    """kwlist.h: RESERVED_KEYWORD (78) and TYPE_FUNC_NAME_KEYWORD (23); checked against libpg_query (pglast 8.9)."""
    assert len(mc.PG_RESERVED) == 101
    assert {"CONCURRENTLY", "CURRENT_USER", "SYSTEM_USER", "ASC", "LEFT"} <= mc.PG_RESERVED
    assert not {"CONTENT", "TEXT_CONFIG", "MEMORY", "NAME"} & mc.PG_RESERVED


# ── pgvector: VECTOR(n) and the hnsw operator class (yaadgaar 1172) ─────────

# memory-db#30 (M18), migrations 4 and 5, byte for byte as yaadgaar 1172 records them.
M18_COLUMN = (
    "ALTER TABLE memory ADD COLUMN embedding VECTOR(384) NULL, ADD COLUMN embedding_checkpoint_sha256 TEXT NULL, "
    "ADD COLUMN embedding_model TEXT NULL"
)
M18_INDEX = "CREATE INDEX memory_embedding_hnsw ON memory USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"


@pytest.mark.parametrize(("sql", "expected"), [pytest.param(M18_COLUMN, "C", id="m18-4"), pytest.param(M18_INDEX, "B", id="m18-5")])
def test_memory_db_m18s_two_migrations_are_admitted(sql: str, expected: str) -> None:
    found = mc.classify(lit(sql), module="memory-db", allowlist=())
    assert found.admitted and found.statement_class == expected, found.reason
    assert found.sql == sql and found.checksum == hashlib.sha256(sql.encode()).hexdigest()


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(1) NULL", id="one"),
        pytest.param("ALTER TABLE t ADD COLUMN e vector(2000)", id="hnsw-max-lowercase"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops)", id="opclass-no-with"),
        pytest.param("CREATE INDEX ix ON t USING HNSW (e VECTOR_COSINE_OPS) WITH (ef_construction = 1000)", id="upper-one-key"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (m = 2, ef_construction = 4)", id="minimums"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (M = 100, ef_construction = 200)", id="m-max"),
    ],
)
def test_the_pgvector_boundaries_are_admitted(sql: str) -> None:
    assert pg_green(sql) in ("B", "C")


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(0) NULL", id="zero"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(-1) NULL", id="negative"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(2001) NULL", id="over-hnsw-max"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(99999999999999999999) NULL", id="huge"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR NULL", id="no-dimension"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR() NULL", id="empty-dimension"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(384.5) NULL", id="decimal"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR('384') NULL", id="string"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(384, 1) NULL", id="two-arguments"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(+384) NULL", id="signed"),
    ],
)
def test_a_vector_column_without_a_bounded_positive_dimension_is_red(sql: str) -> None:
    assert "VECTOR needs one dimension" in red(sql)


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(" + "9" * 5000 + ") NULL", id="vector-5000-nines"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(" + "0" * 5000 + "384) NULL", id="vector-5000-zeros-then-384"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (m = " + "9" * 5000 + ")", id="m-5000-nines"),
    ],
)
def test_an_integer_too_long_for_python_is_red_not_a_crash(sql: str) -> None:
    """Python 3.11+ int() raises ValueError above 4300 digits; classify() catches only Red (argocd#384 review, F1)."""
    pg_red(sql)


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_l2_ops)", id="l2"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_ip_ops)", id="ip"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e halfvec_cosine_ops)", id="halfvec"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e \"vector_cosine_ops\")", id="double-quoted"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e `vector_cosine_ops`)", id="backtick"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e \"vector_cosine_ops \")", id="quoted-trailing-space"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e public.vector_cosine_ops)", id="qualified"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops (x = 1))", id="parameterised"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops DESC)", id="ordered"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops, f vector_cosine_ops)", id="two-keys"),
        pytest.param("CREATE INDEX ix ON t USING hnsw ((e + e) vector_cosine_ops)", id="expression-key"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (lower(e) vector_cosine_ops)", id="function-key"),
    ],
)
def test_an_operator_class_off_the_allowlist_or_out_of_shape_is_red(sql: str) -> None:
    pg_red(sql)


@pytest.mark.parametrize("method", ["btree", "gin", "gist", "hash", "bm25"])
def test_vector_cosine_ops_on_a_method_other_than_hnsw_is_red(method: str) -> None:
    assert "hnsw" in pg_red(f"CREATE INDEX ix ON t USING {method} (e vector_cosine_ops)")


@pytest.mark.parametrize(
    "with_clause",
    [
        pytest.param("ef_search = 40", id="unknown-key"),
        pytest.param("fillfactor = 70", id="fillfactor"),
        pytest.param("m = 16, m = 16", id="m-twice"),
        pytest.param("m = 16.5", id="decimal-m"),
        pytest.param("m = '16'", id="string-m"),
        pytest.param("m = on", id="on-m"),
        pytest.param("m = -16", id="negative-m"),
        pytest.param("m = 1", id="m-under-min"),
        pytest.param("m = 101", id="m-over-max"),
        pytest.param("ef_construction = 3", id="ef-under-min"),
        pytest.param("ef_construction = 1001", id="ef-over-max"),
        pytest.param("ef_construction = 64.0", id="decimal-ef"),
        pytest.param("\"m\" = 16", id="quoted-key"),
    ],
)
def test_an_hnsw_operator_class_index_takes_only_bounded_integer_m_and_ef_construction(with_clause: str) -> None:
    assert "hnsw storage parameter" in pg_red(f"CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH ({with_clause})")


# ── text PostgreSQL splits otherwise (review of argocd#318) ─────────────────

# Each smuggle is ONE statement to this lexer (MariaDB's) and two or three to PostgreSQL (checked with pglast 8.9,
# libpg_query). The first is the reviewer's against this PR; the others were green on main for classes A and C.
SMUGGLES = [
    pytest.param("CREATE INDEX i ON t USING btree (a) WITH (fillfactor = /* /* */ '1 */ 70); DROP TABLE users; --')", "/*", id="nested-comment-with-b"),
    pytest.param("CREATE TABLE t (a INT DEFAULT /* /* */ '1 */ 1); DROP TABLE users; --')", "/*", id="nested-comment-a"),
    pytest.param("CREATE TABLE t (a INT DEFAULT 1 # 1); DROP TABLE users; CREATE TABLE z (b INT\n)", "#", id="hash-a"),
    pytest.param("ALTER TABLE t ADD COLUMN a INT DEFAULT 1 # 1; DROP TABLE users; ALTER TABLE z ADD COLUMN b INT\n", "#", id="hash-c"),
    pytest.param("CREATE TABLE t (a INT DEFAULT 1 --'\n); DROP TABLE users; CREATE TABLE z (b INT --'\n)", "--", id="dashes-a"),
    pytest.param("CREATE TABLE t (a TEXT DEFAULT $$'$$); DROP TABLE users; CREATE TABLE z (b TEXT DEFAULT $$'$$)", "$", id="dollar-a"),
    # Delta re-review of argocd#318: an overlapping nested comment, `/*/*/` and `/* /*/`, where the second `/*` shares
    # its `*` with MariaDB's closing `*/`; and a carriage return, which ends a `--` comment for PostgreSQL only.
    pytest.param("CREATE TABLE t (a VARCHAR(50) DEFAULT /*/*/ ' */ */ 1); DROP TABLE users; CREATE TABLE u (b INT) -- ')", "/*", id="overlap-a"),
    pytest.param("CREATE INDEX i ON t USING gin (a) WITH (fastupdate = /*/*/ 'x */ */ off); DROP TABLE users; --')", "/*", id="overlap-b"),
    pytest.param("ALTER TABLE t ADD COLUMN a VARCHAR(50) DEFAULT /*/*/ ' */ */ 1; DROP TABLE users; ALTER TABLE u ADD COLUMN b INT -- '", "/*", id="overlap-c"),
    pytest.param("CREATE TABLE t (a VARCHAR(50) DEFAULT /* /*/ ' */ */ 1); DROP TABLE users; CREATE TABLE u (b INT) -- ')", "/*", id="spaced-overlap-a"),
    pytest.param("CREATE INDEX i ON t USING gin (a) WITH (fastupdate = /* /*/ 'x */ */ off); DROP TABLE users; --')", "/*", id="spaced-overlap-b"),
    pytest.param("CREATE TABLE t (a INT) -- x\r; DROP TABLE users\n", "\r", id="cr-a"),
    pytest.param("ALTER TABLE t ADD COLUMN a INT -- x\r; DROP TABLE users\n", "\r", id="cr-c"),
    pytest.param("CREATE INDEX i ON t USING btree (a) -- x\r; DROP TABLE users\n", "\r", id="cr-b"),
    pytest.param("CREATE TABLE t (a INT) --\r; DROP TABLE users\n", "\r", id="bare-cr-a"),
    pytest.param("ALTER TABLE t ADD COLUMN a INT --\r; DROP TABLE users\n", "\r", id="bare-cr-c"),
    pytest.param("CREATE INDEX i ON t USING btree (a) --\r; DROP TABLE users\n", "\r", id="bare-cr-b"),
]


@pytest.mark.parametrize("module", ["memory-db", "iam-db"])
@pytest.mark.parametrize(("sql", "construct"), SMUGGLES)
def test_a_statement_smuggled_past_the_lexer_is_red_for_every_module(sql: str, construct: str, module: str) -> None:
    found = mc.classify(lit(sql), module=module, allowlist=())
    assert not found.admitted and found.reason == mc.shown(mc.LEXER_SPLITS[construct]), found.reason


# A NUL byte (yaadgaar 1180, ADR-1837): refused anywhere, comments and literals included. PostgreSQL's wire protocol
# refuses an embedded NUL and MariaDB may stop at it; either way the lexer must not model text a server may not run.
NUL_SQL = [
    pytest.param("CREATE TABLE t (a INT) -- x\x00; DROP TABLE users\n", id="line-comment"),
    pytest.param("CREATE TABLE t (a INT) /* x\x00 */; DROP TABLE users\n", id="block-comment"),
    pytest.param("CREATE TABLE t (a VARCHAR(8) DEFAULT 'x\x00')", id="single-quoted-string"),
    pytest.param("CREATE TABLE t (a TEXT DEFAULT $$x\x00$$)", id="dollar-quoted-string"),
    pytest.param("CREATE TABLE t (a INT) \x00", id="bare"),
    pytest.param("CREATE TABLE t (a INT)\x00; DROP TABLE users\n", id="bare-then-statement"),
]


@pytest.mark.parametrize("module", ["memory-db", "iam-db"])
@pytest.mark.parametrize("sql", NUL_SQL)
def test_a_nul_byte_anywhere_is_red_for_every_module(sql: str, module: str) -> None:
    found = mc.classify(lit(sql), module=module, allowlist=())
    assert not found.admitted and found.reason == mc.shown(mc.LEXER_SPLITS["\0"]), found.reason


@pytest.mark.parametrize(
    ("sql", "construct"),
    [
        pytest.param("CREATE TABLE t (a INT) # a; b\n", "#", id="hash-comment"),
        pytest.param("CREATE TABLE t (a INT /* x /* y */)", "/*", id="nested-open"),
        pytest.param("CREATE TABLE t (a INT) --x\n", "--", id="dashes-no-space"),
        pytest.param("CREATE TABLE t$ (a INT)", "$", id="dollar-in-name"),
    ],
)
def test_each_construct_postgresql_splits_otherwise_is_red_alone(sql: str, construct: str) -> None:
    assert red(sql) == mc.shown(mc.LEXER_SPLITS[construct])


def test_a_plain_block_comment_and_a_spaced_dash_comment_stay_green() -> None:
    assert green("CREATE TABLE t (a INT /* x * / y */) -- z /* w\n") == "A"


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE TABLE t (a INT /**/)", id="empty-block"),
        pytest.param("CREATE TABLE t (a INT /*/ x */)", id="slash-first"),
        pytest.param("CREATE TABLE t (a INT /* a */)", id="block"),
        pytest.param("CREATE TABLE t (a INT) -- ok\n", id="dash-comment"),
        pytest.param("CREATE TABLE t (a INT) --", id="dashes-at-end"),
        pytest.param("CREATE TABLE t (a INT)\r\n", id="crlf-outside-a-comment"),
    ],
)
def test_the_boundary_cases_beside_the_split_points_stay_green(sql: str) -> None:
    assert green(sql) == "A"


# ── class C: ALTER TABLE ADD COLUMN ─────────────────────────────────────────


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("ALTER TABLE iam_user ADD COLUMN credential_epoch BIGINT UNSIGNED NOT NULL DEFAULT 0", id="iam-db-16"),
        pytest.param("ALTER TABLE t ADD COLUMN tags JSON NOT NULL DEFAULT '[]', ADD COLUMN links JSON NOT NULL DEFAULT '[]'", id="task-db-2"),
        pytest.param("ALTER TABLE t ADD COLUMN f BINARY(32) NULL DEFAULT NULL", id="nullable"),
        pytest.param("ALTER TABLE t ADD COLUMN f DECIMAL(10,2)", id="bare-nullable"),
        pytest.param("ALTER TABLE t ADD COLUMN f INT NOT NULL DEFAULT -1 COMMENT 'x' AFTER g", id="negative-after"),
        pytest.param(
            "ALTER TABLE t ADD COLUMN IF NOT EXISTS f VARCHAR(9) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL FIRST",
            id="charset",
        ),
        pytest.param("ALTER TABLE t ADD COLUMN f ENUM('a','b') NOT NULL DEFAULT 'a'", id="enum"),
    ],
)
def test_add_column_with_literal_default_is_green(sql: str) -> None:
    assert green(sql) == "C"


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("ALTER TABLE t ADD COLUMN f INT NOT NULL", id="no-default"),
        pytest.param("ALTER TABLE t ADD COLUMN f INT NOT NULL DEFAULT NULL", id="default-null"),
        pytest.param("ALTER TABLE t ADD COLUMN f TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP", id="function-default"),
    ],
)
def test_add_column_not_null_without_default_is_red(sql: str) -> None:
    assert "NOT NULL" in red(sql)


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL, ADD COLUMN b INT NOT NULL", id="second-not-null"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL, ADD COLUMN b INT AUTO_INCREMENT", id="auto-increment"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL, ADD COLUMN b INT AS (a + 1)", id="generated-as"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL, ADD COLUMN b INT GENERATED ALWAYS AS (a) STORED", id="generated"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL, ADD COLUMN b INT NULL UNIQUE", id="inline-unique"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL, ADD COLUMN b INT NULL CHECK (b > 0)", id="inline-check"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL, ADD COLUMN b INT NULL REFERENCES u (id)", id="inline-fk"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL, ADD COLUMN b INT NULL PRIMARY KEY", id="inline-pk"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL, ALGORITHM=INSTANT", id="algorithm"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL, LOCK=NONE", id="lock"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL, ADD INDEX ix (a)", id="add-index"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL, DROP COLUMN b", id="drop"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL, MODIFY b INT NULL", id="modify"),
        pytest.param("ALTER TABLE t ADD a INT NULL", id="no-column-keyword"),
        pytest.param("ALTER TABLE t ADD COLUMN (a INT NULL, b INT NULL)", id="parenthesised"),
        pytest.param("ALTER TABLE t ADD COLUMN a TIMESTAMP NULL ON UPDATE CURRENT_TIMESTAMP", id="on-update"),
        pytest.param("ALTER ONLINE TABLE t ADD COLUMN a INT NULL", id="online"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL, ADD COLUMN s SERIAL", id="serial"),
        pytest.param("ALTER TABLE t ADD COLUMN b AS (1)", id="as-in-the-type-slot"),
        pytest.param("ALTER TABLE t ADD COLUMN b NULL", id="no-type"),
        pytest.param("ALTER TABLE t ADD COLUMN b MY_DOMAIN NULL", id="unknown-type"),
    ],
)
def test_a_multi_spec_alter_with_one_bad_spec_is_red(sql: str) -> None:
    red(sql)


# ── class D: the seed INSERT, behind the allowlist hook ─────────────────────

SEED = "INSERT INTO iam_team_sync_lock (id) VALUES (1)"


def test_an_insert_is_red_while_the_allowlist_is_empty() -> None:
    """The allowlist ships empty (car 3), so iam-db 21's seed stays NEEDS-HUMAN until an entry lands on main."""
    assert "allowlist" in red(SEED)


def test_the_allowlist_hook_admits_a_listed_literal_insert() -> None:
    entry = mc.SeedEntry(module="iam-db", table="iam_team_sync_lock", columns=("id",), reason="sentinel row", adr="ADR-1099")
    assert green(SEED, (entry,)) == "D"
    assert green("INSERT IGNORE INTO iam_team_sync_lock (id) VALUES (1), (2)", (entry,)) == "D"
    other_module = mc.SeedEntry(module="task-db", table="iam_team_sync_lock", columns=("id",), reason="r", adr="ADR-1099")
    assert "allowlist" in red(SEED, (other_module,))
    assert "allowlist" in red("INSERT INTO iam_team_sync_lock (id, x) VALUES (1, 2)", (entry,))
    assert red("INSERT INTO iam_team_sync_lock (id) SELECT 1", (entry,))
    assert red("INSERT INTO iam_team_sync_lock (id) VALUES (1) ON DUPLICATE KEY UPDATE id = 1", (entry,))
    assert red("INSERT INTO iam_team_sync_lock (id) VALUES (NOW())", (entry,))


# ── class D with car 3's allowlist (PR B) ───────────────────────────────────

LOCK = mc.SeedEntry(module="iam-db", table="iam_team_sync_lock", columns=("id",), reason="sentinel row", adr="ADR-1099")
SETTING = mc.SeedEntry(
    module="iam-db", table="iam_org_setting", columns=("name", "value", "locked"), reason="org setting seed", adr="ADR-0522"
)


def test_an_insert_into_a_table_not_on_the_allowlist_is_red() -> None:
    reason = red("INSERT INTO iam_team (id) VALUES (1)", (LOCK, SETTING))
    assert reason == "seed INSERT into iam_team (id) is not on the seed allowlist for iam-db", reason


def test_an_allowlisted_insert_with_literals_is_green_and_names_its_entry() -> None:
    found = verdict("INSERT INTO iam_org_setting (name, value, locked)\n    VALUES ('owner_reads_own_record', 2, 1)", (LOCK, SETTING))
    assert found.admitted and found.statement_class == "D" and found.seed_entry == SETTING, found
    rows = verdict("INSERT IGNORE INTO iam_team_sync_lock (id) VALUES (1), (-2), (NULL), (TRUE), (FALSE), ('x')", (LOCK,))
    assert rows.admitted and rows.seed_entry == LOCK, rows.reason
    assert verdict("CREATE TABLE t (id INT)", (LOCK,)).seed_entry is None, "only class D names an entry"


def test_the_insert_columns_must_equal_the_entry_columns() -> None:
    """ADR-1102 (supersedes ADR-1101's subset rule): the INSERT names exactly the entry's columns, no fewer, no more."""
    assert green("INSERT INTO iam_org_setting (name, value, locked) VALUES ('a', 1, 0)", (SETTING,)) == "D"
    assert green("INSERT INTO iam_org_setting (locked, name, value) VALUES (0, 'a', 1)", (SETTING,)) == "D", "order is free"


def test_an_insert_of_a_subset_of_the_entry_columns_is_red_and_names_the_missing_ones() -> None:
    reason = red("INSERT INTO iam_org_setting (name, value) VALUES ('a', 1)", (SETTING,))
    assert reason == (
        "seed INSERT into iam_org_setting (name, value) is not on the seed allowlist for iam-db: "
        "the iam-db entry for iam_org_setting lists exactly (name, value, locked); missing locked (ADR-1102)"
    ), reason


def test_an_insert_of_a_superset_of_the_entry_columns_is_red_and_names_the_extra_ones() -> None:
    reason = red("INSERT INTO iam_org_setting (name, value, locked, owner) VALUES ('a', 1, 0, 2)", (SETTING,))
    assert reason == (
        "seed INSERT into iam_org_setting (name, value, locked, owner) is not on the seed allowlist for iam-db: "
        "the iam-db entry for iam_org_setting lists exactly (name, value, locked); extra owner (ADR-1102)"
    ), reason
    both = red("INSERT INTO iam_org_setting (name, owner) VALUES ('a', 2)", (SETTING,))
    assert both.endswith("missing value, locked; extra owner (ADR-1102)"), both


def test_an_exact_column_set_in_another_case_is_green() -> None:
    """Column names compare case-insensitively, as MariaDB's do, after the ASCII check."""
    assert green("INSERT INTO iam_org_setting (LOCKED, Name, `VALUE`) VALUES (0, 'a', 1)", (SETTING,)) == "D"


def test_a_non_ascii_column_is_red_even_when_it_would_fold_into_the_exact_set() -> None:
    """U+212A KELVIN SIGN lowercases to ASCII `k`: the ASCII check runs first, so the exact set never matches."""
    reason = red("INSERT INTO iam_x (name, value, `\u212aey`) VALUES ('a', 1, 2)", (KEY_ENTRY,))
    assert "not an ASCII name" in reason, reason


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("INSERT INTO iam_team_sync_lock (id) SELECT 1", id="insert-select"),
        pytest.param("INSERT INTO iam_team_sync_lock (id) VALUES ((SELECT 1))", id="subquery-value"),
        pytest.param("INSERT INTO iam_team_sync_lock (id) VALUES (1) ON DUPLICATE KEY UPDATE id = 1", id="on-duplicate"),
        pytest.param("INSERT INTO iam_team_sync_lock SET id = 1", id="set-form"),
        pytest.param("INSERT INTO iam_team_sync_lock (id) VALUES (1) RETURNING id", id="returning"),
        pytest.param("INSERT INTO iam_team_sync_lock VALUES (1)", id="no-column-list"),
        pytest.param("INSERT INTO iam_team_sync_lock (id) VALUE (1)", id="value-singular"),
        pytest.param("INSERT LOW_PRIORITY INTO iam_team_sync_lock (id) VALUES (1)", id="priority"),
        pytest.param("REPLACE INTO iam_team_sync_lock (id) VALUES (1)", id="replace"),
        pytest.param("INSERT INTO iam.iam_team_sync_lock (id) VALUES (1)", id="qualified-table"),
        pytest.param("INSERT INTO iam_team_sync_lock (iam_team_sync_lock.id) VALUES (1)", id="qualified-column"),
    ],
)
def test_an_insert_outside_the_values_grammar_is_red_even_when_allowlisted(sql: str) -> None:
    red(sql, (LOCK,))


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("NOW()", id="function-call"),
        pytest.param("@v", id="user-variable"),
        pytest.param("id", id="column-reference"),
        pytest.param("1 + 1", id="expression"),
        pytest.param("X'41'", id="hex-string"),
        pytest.param("_utf8'a'", id="introducer"),
        pytest.param("'a' 'b'", id="adjacent-strings"),
        pytest.param("1e5", id="exponent"),
        pytest.param("0x41", id="hex-number"),
        pytest.param("DEFAULT", id="default-keyword"),
        pytest.param('"a"', id="double-quoted-is-an-identifier-under-ANSI_QUOTES"),
        pytest.param("'café'", id="non-ascii-inside-a-string"),
        pytest.param("１", id="non-ascii-digit-outside-a-string"),
        pytest.param("1 ", id="non-ascii-space-outside-a-string"),
        pytest.param("", id="empty"),
    ],
)
def test_a_non_literal_or_non_ascii_insert_value_is_red(value: str) -> None:
    red(f"INSERT INTO iam_team_sync_lock (id) VALUES ({value})", (LOCK,))


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("INSERT INTO iam_team_sync_lock (id) VALUES (1, 2)", id="more-values"),
        pytest.param("INSERT INTO iam_org_setting (name, value) VALUES ('a')", id="fewer-values"),
        pytest.param("INSERT INTO iam_org_setting (name, value) VALUES ('a', 1), ('b')", id="second-row-short"),
    ],
)
def test_a_column_and_value_count_mismatch_is_red(sql: str) -> None:
    assert "values" in red(sql, (LOCK, SETTING))


def test_a_repeated_insert_column_is_red() -> None:
    assert "twice" in red("INSERT INTO iam_org_setting (name, NAME) VALUES ('a', 'b')", (SETTING,))


def test_the_insert_table_matches_the_entry_case_exactly() -> None:
    """Table names are case-sensitive on MariaDB under Linux (lower_case_table_names=0): IAM_TEAM_SYNC_LOCK is another table."""
    assert "not on the seed allowlist" in red("INSERT INTO IAM_TEAM_SYNC_LOCK (id) VALUES (1)", (LOCK,))
    assert green("INSERT INTO `iam_team_sync_lock` (`id`) VALUES (1)", (LOCK,)) == "D"


KEY_ENTRY = mc.SeedEntry(module="iam-db", table="iam_x", columns=("name", "value", "key"), reason="r", adr="ADR-1099")


@pytest.mark.parametrize("column", ["\u212aey", "k\u0131y", "\u00e9"], ids=["kelvin-sign-lowercases-to-k", "dotless-i", "e-acute"])
def test_a_non_ascii_backticked_insert_column_is_red_before_any_case_fold(column: str) -> None:
    """Security review of argocd#216: Python lowercases U+212A KELVIN SIGN to ASCII `k`, so `Key` matched `key`."""
    assert "ASCII" in red(f"INSERT INTO iam_x (`{column}`) VALUES (1)", (KEY_ENTRY,))
    assert green("INSERT INTO iam_x (name, value, `key`) VALUES ('a', 1, 2)", (KEY_ENTRY,)) == "D"


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("INSERT INTO `t\n::error::x` (id) VALUES (1)", id="insert-table"),
        pytest.param("INSERT INTO iam_team_sync_lock (`a\r\n::error::x`) VALUES (1)", id="insert-column"),
        pytest.param("CREATE TABLE `t` (`a\n::error::x` INT) ENGINE `x\n::warning::y`", id="create-table-option"),
        pytest.param("ALTER TABLE t ADD COLUMN `c\n::error::x` INT NOT NULL", id="alter-column"),
        pytest.param("ALTER TABLE t ADD COLUMN `c``x` INT NOT NULL", id="alter-column-backtick"),
        pytest.param("UPDATE `t\u2028::error::x` SET a = 1", id="other-statement"),
        pytest.param("CREATE TABLE `t (a INT)", id="lexer-error-names-a-backtick"),
    ],
)
def test_a_reason_carries_no_line_break_workflow_command_or_raw_backtick(sql: str) -> None:
    """yaadgaar 511: a quoted name reaches the reason, the PR body and stderr; it must not break a line, start a
    `::error::` workflow command or close a markdown code span."""
    found = verdict(sql, (LOCK,))
    assert not found.admitted
    for text in (found.reason, *(s.reason for s in found.statements), *(s.text for s in found.statements)):
        assert not any(ord(c) < 32 or c in "\x7f\u0085\u2028\u2029" for c in text), repr(text)
        assert "::" not in text, repr(text)
        assert "`" not in text.replace("\\`", ""), repr(text)


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param('ALTER TABLE t ADD COLUMN c VARCHAR(8) NOT NULL DEFAULT "x"', id="class-c-default"),
        pytest.param('CREATE TABLE t (c VARCHAR(8) NOT NULL DEFAULT "x")', id="class-a-default"),
        pytest.param('CREATE TABLE t (c INT) COMMENT "x"', id="class-a-comment"),
        pytest.param('ALTER TABLE t ADD COLUMN c INT NULL COMMENT "x"', id="class-c-column-comment"),
        pytest.param('CREATE INDEX i ON t (c) COMMENT "x"', id="class-b-index-comment"),
    ],
)
def test_a_double_quoted_default_is_an_identifier_under_ansi_quotes_and_red(sql: str) -> None:
    """yaadgaar 511: under ANSI_QUOTES `"x"` is an identifier, not a string; single quotes stay green.

    yaadgaar 512 item 3: a double-quoted COMMENT was red in class A only; B and C now refuse it the same way."""
    red(sql)
    assert green(sql.replace('"', "'")) in ("A", "B", "C")


def test_shown_breaks_every_pair_of_colons() -> None:
    """`str.replace` does not overlap, so `:::` kept a `::` (yaadgaar 512 item 1)."""
    for text in ("::", ":::", "::::", "a:::error:::b"):
        assert "::" not in mc.shown(text), (text, mc.shown(text))


def test_a_red_statement_reason_is_sanitised_once_not_twice() -> None:
    """`red(only.reason)` re-ran `shown` on a reason already shown: a backtick came out escaped twice (512 item 2)."""
    found = verdict("ALTER TABLE t ADD COLUMN `c``x` INT NOT NULL")
    assert not found.admitted
    assert found.reason == found.statements[0].reason
    assert "\\\\`" not in found.reason and "\\`" in found.reason, found.reason


def test_an_unusable_allowlist_makes_every_insert_red_with_its_reason_and_leaves_ddl_alone() -> None:
    found = mc.classify(lit(SEED), module="iam-db", allowlist=(), allowlist_problem="scripts/gates/x.json: not JSON")
    assert not found.admitted and "scripts/gates/x.json: not JSON" in found.reason, found.reason
    ddl = mc.classify(lit("CREATE TABLE t (id INT)"), module="iam-db", allowlist=(), allowlist_problem="not JSON")
    assert ddl.admitted and ddl.statement_class == "A"


# ── everything else ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("ALTER TABLE task ADD CONSTRAINT ck CHECK (CHAR_LENGTH(title) <= 128)", id="add-constraint"),
        pytest.param("UPDATE task SET visibility = 1 WHERE visibility NOT IN (1, 2, 3)", id="update"),
        pytest.param("DELETE FROM task", id="delete"),
        pytest.param("DROP TABLE task", id="drop"),
        pytest.param("RENAME TABLE a TO b", id="rename"),
        pytest.param("ALTER TABLE project MODIFY path VARCHAR(255) NOT NULL", id="modify"),
        pytest.param("TRUNCATE task", id="truncate"),
        pytest.param("SET FOREIGN_KEY_CHECKS = 0", id="set"),
    ],
)
def test_check_constraint_update_delete_drop_rename_are_red(sql: str) -> None:
    red(sql)


def test_every_verdict_names_its_statements() -> None:
    found = verdict("CREATE TABLE t (a INT)")
    assert [(s.statement_class, s.reason) for s in found.statements] == [("A", mc.CLASSES["A"])]
    found = verdict("DROP TABLE t")
    assert found.statements[0].statement_class is None and "DROP" in found.statements[0].reason


# ── class A table options: a positive list (security review of argocd#214) ──


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE TABLE t (id INT) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4", id="corpus-shape"),
        pytest.param("CREATE TABLE t (id INT) engine innodb COLLATE = utf8mb4_bin COMMENT = 'x'", id="no-equals-any-case"),
        pytest.param("CREATE TABLE t (id INT) CHARACTER SET utf8mb4 DEFAULT COLLATE utf8mb4_bin ENGINE=InnoDB", id="any-order"),
        pytest.param("CREATE TABLE t (id INT)", id="none"),
    ],
)
def test_the_admitted_table_options_are_green(sql: str) -> None:
    assert green(sql) == "A"


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE TABLE t (id INT) DATA DIRECTORY='/tmp/x'", id="data-directory"),
        pytest.param("CREATE TABLE t (id INT) INDEX DIRECTORY='/tmp/x'", id="index-directory"),
        pytest.param("CREATE TABLE t (id INT) ENGINE=CONNECT", id="connect"),
        pytest.param("CREATE TABLE t (id INT) ENGINE=MERGE UNION=(u)", id="merge-union"),
        pytest.param("CREATE TABLE t (id INT) ENGINE=FEDERATED CONNECTION='mysql://h/db/t'", id="federated"),
        pytest.param("CREATE TABLE t (id INT) ENGINE=InnoDB CONNECTION='x'", id="connection"),
        pytest.param("CREATE TABLE t (id INT) ENGINE=BLACKHOLE", id="blackhole"),
        pytest.param("CREATE TABLE t (id INT) ENGINE=MEMORY", id="memory"),
        pytest.param("CREATE TABLE t (id INT) PARTITION BY HASH(id) PARTITIONS 4", id="partition"),
        pytest.param("CREATE TABLE t (id INT) ENGINE=InnoDB ENGINE=MEMORY", id="engine-twice"),
        pytest.param("CREATE TABLE t (id INT) DEFAULT CHARSET=utf8mb4 CHARACTER SET latin1", id="charset-twice"),
        pytest.param("CREATE TABLE t (id INT) ENGINE=InnoDB ENGINE=InnoDB", id="innodb-twice"),
        pytest.param("CREATE TABLE t (id INT) ENGINE=InnoDB, DEFAULT CHARSET=utf8mb4", id="comma"),
        pytest.param("CREATE TABLE t (id INT) AUTO_INCREMENT=5", id="auto-increment"),
        pytest.param("CREATE TABLE t (id INT) COMMENT=x", id="comment-not-a-string"),
    ],
)
def test_any_other_table_option_is_red(sql: str) -> None:
    red(sql)


# ── the lexer is ASCII, as MariaDB's is ─────────────────────────────────────


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE TABLE t (a INT) -- ; DROP TABLE u", id="nbsp-after-dashes"),
        pytest.param("CREATE TABLE t (a INT) ", id="line-separator-as-space"),
        pytest.param("CREATE TABLE t (a INT) ", id="nbsp-as-space"),
        pytest.param("ALTER TABLE t ADD COLUMN a VARCHAR(٣) NULL", id="arabic-digit"),
        pytest.param("CREATE TABLE té (a INT)", id="non-ascii-word"),
    ],
)
def test_a_non_ascii_character_outside_a_literal_is_red(sql: str) -> None:
    red(sql)


def test_non_ascii_inside_a_string_identifier_or_comment_is_kept() -> None:
    assert green("CREATE TABLE `té` (a VARCHAR(8) NOT NULL DEFAULT 'é') COMMENT ' ' -- é\n") == "A"
    assert green("CREATE TABLE t (a INT) --\t; x\n") == "A"


# ── ADD COLUMN: TIMESTAMP needs explicit NULL or a literal DEFAULT; no repeats ─


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("ALTER TABLE t ADD COLUMN at TIMESTAMP", id="bare-timestamp"),
        pytest.param("ALTER TABLE t ADD COLUMN at TIMESTAMP DEFAULT NULL", id="timestamp-default-null-only"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NOT NULL DEFAULT 1 DEFAULT NULL", id="default-twice"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL NOT NULL DEFAULT 1", id="nullness-twice"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT UNSIGNED UNSIGNED NULL", id="attribute-twice"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL COMMENT 'x' COMMENT 'y'", id="comment-twice"),
        pytest.param("ALTER TABLE t ADD COLUMN a INT NULL AFTER b FIRST", id="position-twice"),
    ],
)
def test_a_timestamp_without_explicit_null_or_a_repeated_attribute_is_red(sql: str) -> None:
    red(sql)


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("ALTER TABLE t ADD COLUMN at TIMESTAMP NULL DEFAULT NULL", id="timestamp-null"),
        pytest.param("ALTER TABLE t ADD COLUMN at TIMESTAMP NOT NULL DEFAULT '2026-01-01 00:00:00'", id="timestamp-literal"),
    ],
)
def test_a_timestamp_with_explicit_null_or_a_literal_default_is_green(sql: str) -> None:
    assert green(sql) == "C"


@pytest.mark.parametrize("escape", ["\\u{D800}", "\\u{DFFF}", "\\u{110000}"])
def test_an_invalid_unicode_escape_is_non_literal_not_a_crash(escape: str) -> None:
    found = mc.classify(f'"CREATE TABLE t (a VARCHAR(8) DEFAULT \'{escape}\')".into()', module="iam-db", allowlist=())
    assert not found.admitted and "non-literal" in found.reason, found.reason


# ── yaadgaar 1356: WITH narrowed per access method; shapes that pass E4 but fail at apply ───────────────────────────


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE INDEX memory_bm25_english ON memory USING bm25 (content) WITH (text_config = 'english')", id="memory-db-3"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (m = 32, ef_construction = 64)", id="hnsw-ef-exactly-2m"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (m = 2)", id="hnsw-m-min"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (ef_construction = 32)", id="hnsw-ef-2x-default-m"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (m = 32)", id="hnsw-m-half-default-ef"),
        pytest.param("CREATE INDEX ix ON t USING gin (a) WITH (fastupdate = off)", id="gin-off"),
        pytest.param("CREATE INDEX ix ON t USING gin (a) WITH (fastupdate = TRUE, gin_pending_list_limit = 4096)", id="gin-both"),
        pytest.param("CREATE INDEX ix ON t USING gin (a) WITH (gin_pending_list_limit = 64)", id="gin-limit-min"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH (fillfactor = 10)", id="btree-fillfactor-min"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH (fillfactor = 100, deduplicate_items = on)", id="btree-both"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH (deduplicate_items = false)", id="btree-dedup-false"),
        pytest.param("CREATE INDEX ix ON t USING hash (a) WITH (fillfactor = 75)", id="hash-fillfactor"),
        pytest.param("CREATE INDEX ix ON t USING gist (a) WITH (FILLFACTOR = 90)", id="gist-fillfactor-upper"),
        pytest.param("CREATE INDEX ix ON t USING bm25 (content) WITH (TEXT_CONFIG = 'simple')", id="bm25-upper-key"),
    ],
)
def test_each_access_method_takes_its_own_bounded_storage_parameters(sql: str) -> None:
    assert pg_green(sql) == "B"


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (foo = 1)", id="hnsw-unknown-key"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (m = 1)", id="hnsw-m-under"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (m = 101)", id="hnsw-m-over"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (ef_construction = 1001)", id="hnsw-ef-over"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (m = '16')", id="hnsw-m-string"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (fillfactor = 70)", id="hnsw-fillfactor"),
        pytest.param("CREATE INDEX ix ON t USING gin (a) WITH (fastupdate = 1)", id="gin-fastupdate-number"),
        pytest.param("CREATE INDEX ix ON t USING gin (a) WITH (fastupdate = 'off')", id="gin-fastupdate-string"),
        pytest.param("CREATE INDEX ix ON t USING gin (a) WITH (gin_pending_list_limit = 63)", id="gin-limit-under"),
        pytest.param("CREATE INDEX ix ON t USING gin (a) WITH (gin_pending_list_limit = on)", id="gin-limit-bool"),
        pytest.param("CREATE INDEX ix ON t USING gin (a) WITH (fillfactor = 70)", id="gin-fillfactor"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH (fillfactor = 9)", id="btree-fillfactor-under"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH (fillfactor = 101)", id="btree-fillfactor-over"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH (fillfactor = 70.5)", id="btree-fillfactor-decimal"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH (deduplicate_items = 'on')", id="btree-dedup-string"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH (foo = 1)", id="btree-unknown-key"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH (fillfactor = 70, fillfactor = 80)", id="btree-twice"),
        pytest.param("CREATE INDEX ix ON t USING hash (a) WITH (deduplicate_items = on)", id="hash-dedup"),
        pytest.param("CREATE INDEX ix ON t USING gist (a) WITH (buffering = on)", id="gist-buffering"),
        pytest.param("CREATE INDEX ix ON t USING bm25 (content) WITH (k1 = 1.2)", id="bm25-k1"),
        pytest.param("CREATE INDEX ix ON t USING bm25 (content) WITH (k1 = 1)", id="bm25-k1-integer"),
        pytest.param("CREATE INDEX ix ON t USING bm25 (content) WITH (text_config = 'english', b = 1)", id="bm25-b"),
        pytest.param("CREATE INDEX ix ON t USING bm25 (content) WITH (text_config = english)", id="bm25-config-word"),
        pytest.param("CREATE INDEX ix ON t USING bm25 (content) WITH (text_config = 1)", id="bm25-config-number"),
        pytest.param("CREATE INDEX ix ON t USING bm25 (content) WITH (text_config = 'pg_catalog.english')", id="bm25-config-qualified"),
        pytest.param("CREATE INDEX ix ON t USING bm25 (content) WITH (text_config = 'eng lish')", id="bm25-config-space"),
        pytest.param("CREATE INDEX ix ON t USING bm25 (content) WITH (text_config = '')", id="bm25-config-empty"),
        pytest.param("CREATE INDEX ix ON t USING bm25 (content) WITH (\"text_config\" = 'english')", id="quoted-key"),
        pytest.param("CREATE INDEX ix ON t USING bm25 (content) WITH (text_config = '" + "a" * 64 + "')", id="bm25-config-64-chars"),
        pytest.param("CREATE INDEX ix ON t USING bm25 (content) WITH (text_config = \"english\")", id="bm25-config-double-quoted"),
        pytest.param("CREATE INDEX ix ON t USING btree (a) WITH (fillfactor = 90 foo)", id="two-value-tokens"),
        pytest.param("CREATE INDEX ix ON t USING hash (a) WITH (fillfactor = 9)", id="hash-fillfactor-under"),
        pytest.param("CREATE INDEX ix ON t USING gist (a) WITH (fillfactor = 9)", id="gist-fillfactor-under"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (m = 100, ef_construction = 4)", id="hnsw-ef-under-2m"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (m = 33, ef_construction = 65)", id="hnsw-ef-one-under-2m"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (ef_construction = 31)", id="hnsw-ef-under-2x-default-m"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (e vector_cosine_ops) WITH (m = 33)", id="hnsw-m-over-half-default-ef"),
    ],
)
def test_a_storage_parameter_outside_its_methods_list_or_bounds_is_red(sql: str) -> None:
    assert "storage parameter" in pg_red(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE INDEX ix ON t USING hnsw (e)",
        "CREATE INDEX ix ON t USING hnsw (e) WITH (m = 16, ef_construction = 64)",
        "CREATE INDEX ix ON t USING HNSW (a, b DESC)",
    ],
    ids=["bare", "with", "two-keys"],
)
def test_an_hnsw_index_without_an_operator_class_is_red(sql: str) -> None:
    """Review of argocd#424: pgvector defines no default hnsw operator class, so this fails at apply."""
    assert "operator class" in pg_red(sql)


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE INDEX `ix` ON t USING btree (a)", id="index"),
        pytest.param("CREATE INDEX ix ON `t` USING btree (a)", id="table"),
        pytest.param("CREATE INDEX ix ON t USING btree (`a`)", id="column"),
        pytest.param("CREATE INDEX ix ON t USING hnsw (`e` vector_cosine_ops)", id="opclass-column"),
    ],
)
def test_a_backtick_identifier_in_the_postgresql_form_is_red(sql: str) -> None:
    assert "backtick" in pg_red(sql)


@pytest.mark.parametrize("module", ["iam-db", "task-db", "tag-db", "module-template-db"])
def test_the_postgresql_index_form_on_a_mariadb_module_is_red(module: str) -> None:
    assert "PostgreSQL" in red("CREATE INDEX ix ON t USING btree (a)", module=module)


@pytest.mark.parametrize("module", ["memory-db", "wiki-db"])
def test_the_postgresql_index_form_on_a_postgresql_module_is_green(module: str) -> None:
    assert green("CREATE INDEX ix ON t USING btree (a)", module=module) == "B"


def test_the_mariadb_index_form_on_a_mariadb_module_stays_green() -> None:
    assert green("CREATE INDEX ix ON t (a) USING BTREE") == "B"


@pytest.mark.parametrize(
    ("sql", "attribute"),
    [
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(3) COLLATE utf8mb4_bin", "COLLATE", id="collate"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(3) CHARACTER SET utf8mb4", "CHARACTER SET", id="charset"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(3) NOT NULL DEFAULT 0", "DEFAULT", id="not-null-default-0"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(3) DEFAULT '[1,2,3]'", "DEFAULT", id="default-vector-literal"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(3) NULL DEFAULT 1", "DEFAULT", id="null-default-1"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(3) DEFAULT TRUE", "DEFAULT", id="default-true"),
    ],
)
def test_a_vector_column_attribute_postgresql_refuses_is_red(sql: str, attribute: str) -> None:
    reason = pg_red(sql)
    assert "VECTOR" in reason and attribute in reason, reason


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(3) DEFAULT NULL", id="default-null"),
        pytest.param("ALTER TABLE t ADD COLUMN e VECTOR(3) NULL DEFAULT NULL", id="null-default-null"),
    ],
)
def test_a_vector_column_with_default_null_stays_green(sql: str) -> None:
    assert pg_green(sql) == "C"


# ── yaadgaar 1527: MariaDB-only shapes on a PostgreSQL module (POSTGRES_MODULES) ───────────────────────────────────
# Each passes E4 on a MariaDB module and fails at apply on PostgreSQL (a syntax error at the module's migrate step).
# Narrowing only (ADR-1898): the same statement stays green on iam-db.

MARIADB_ONLY_SHAPES = [
    # class A table options
    pytest.param("CREATE TABLE t (id BIGINT NOT NULL) ENGINE=InnoDB", "ENGINE", id="a-engine"),
    pytest.param("CREATE TABLE t (id BIGINT NOT NULL) DEFAULT CHARSET=utf8mb4", "CHARSET", id="a-default-charset"),
    pytest.param("CREATE TABLE t (id BIGINT NOT NULL) CHARACTER SET utf8mb4", "CHARSET", id="a-character-set"),
    pytest.param("CREATE TABLE t (id BIGINT NOT NULL) COLLATE utf8mb4_bin", "COLLATE", id="a-collate"),
    pytest.param("CREATE TABLE t (id BIGINT NOT NULL) COMMENT = 'x'", "COMMENT", id="a-comment"),
    # class A column-list words PostgreSQL has no meaning for
    pytest.param("CREATE TABLE t (id BIGINT NOT NULL AUTO_INCREMENT, PRIMARY KEY (id))", "AUTO_INCREMENT", id="a-auto-increment"),
    pytest.param("CREATE TABLE t (id BIGINT UNSIGNED NOT NULL)", "UNSIGNED", id="a-unsigned"),
    pytest.param("CREATE TABLE t (id INT ZEROFILL NULL)", "ZEROFILL", id="a-zerofill"),
    pytest.param("CREATE TABLE t (f TINYINT NULL)", "TINYINT", id="a-tinyint"),
    pytest.param("CREATE TABLE t (b MEDIUMTEXT NULL)", "MEDIUMTEXT", id="a-mediumtext"),
    pytest.param("CREATE TABLE t (at DATETIME NULL)", "DATETIME", id="a-datetime"),
    pytest.param("CREATE TABLE t (x DOUBLE NULL)", "DOUBLE", id="a-double"),
    pytest.param("CREATE TABLE t (x ENUM('a', 'b') NULL)", "ENUM", id="a-enum"),
    pytest.param("CREATE TABLE t (x BLOB NULL)", "BLOB", id="a-blob"),
    pytest.param("CREATE TABLE t (x YEAR NULL)", "YEAR", id="a-year"),
    pytest.param("CREATE TABLE t (x VARBINARY(16) NULL)", "VARBINARY", id="a-varbinary"),
    pytest.param("CREATE TABLE t (x TEXT CHARACTER SET utf8mb4 NULL)", "CHARACTER SET", id="a-column-character-set"),
    pytest.param("CREATE TABLE t (x TEXT CHARSET utf8mb4 NULL)", "CHARACTER SET", id="a-column-charset"),
    pytest.param("CREATE TABLE t (x TEXT COLLATE utf8mb4_bin NULL)", "COLLATE", id="a-column-collate"),
    pytest.param("CREATE TABLE t (x TEXT NULL COMMENT 'x')", "COMMENT", id="a-column-comment"),
    pytest.param("CREATE TABLE t (at TIMESTAMP NULL DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP)", "ON UPDATE", id="a-on-update"),
    pytest.param("CREATE TABLE t (a INT NULL, KEY ix (a))", "KEY", id="a-inline-key"),
    pytest.param("CREATE TABLE t (a INT NULL, INDEX ix (a))", "INDEX", id="a-inline-index"),
    pytest.param("CREATE TABLE t (a TEXT NULL, FULLTEXT ix (a))", "FULLTEXT", id="a-inline-fulltext"),
    pytest.param("CREATE TABLE t (a INT NULL, UNIQUE KEY ux (a))", "UNIQUE KEY", id="a-unique-key"),
    pytest.param("CREATE TABLE t (a INT NULL, CONSTRAINT ux UNIQUE INDEX (a))", "UNIQUE INDEX", id="a-unique-index"),
    # backticks in classes A, C, D and the MariaDB index form
    pytest.param("CREATE TABLE `t` (id BIGINT NOT NULL)", "backtick", id="a-backtick-table"),
    pytest.param("CREATE TABLE t (`id` BIGINT NOT NULL)", "backtick", id="a-backtick-column"),
    pytest.param("ALTER TABLE `t` ADD COLUMN a TEXT NULL", "backtick", id="c-backtick-table"),
    pytest.param("ALTER TABLE t ADD COLUMN `a` TEXT NULL", "backtick", id="c-backtick-column"),
    pytest.param("CREATE INDEX `ix` ON t (a)", "backtick", id="b-mariadb-backtick-index"),
    pytest.param("CREATE INDEX ix ON `t` (a)", "backtick", id="b-mariadb-backtick-table"),
    pytest.param("CREATE INDEX ix ON t (`a`)", "backtick", id="b-mariadb-backtick-column"),
    # the MariaDB index form's trailing options and prefix
    pytest.param("CREATE INDEX ix ON t (a) USING BTREE", "USING BTREE", id="b-using-btree"),
    pytest.param("CREATE INDEX ix ON t (a) USING HASH", "USING HASH", id="b-using-hash"),
    pytest.param("CREATE INDEX ix ON t (a) COMMENT 'x'", "COMMENT", id="b-comment"),
    pytest.param("CREATE INDEX ix ON t (a(10))", "prefix", id="b-prefix"),
    # ADD COLUMN attributes and types
    pytest.param("ALTER TABLE t ADD COLUMN a TEXT NULL COMMENT 'x'", "COMMENT", id="c-comment"),
    pytest.param("ALTER TABLE t ADD COLUMN a TEXT NULL AFTER b", "AFTER", id="c-after"),
    pytest.param("ALTER TABLE t ADD COLUMN a TEXT NULL FIRST", "FIRST", id="c-first"),
    pytest.param("ALTER TABLE t ADD COLUMN a INT UNSIGNED NULL", "UNSIGNED", id="c-unsigned"),
    pytest.param("ALTER TABLE t ADD COLUMN a INT SIGNED NULL", "SIGNED", id="c-signed"),
    pytest.param("ALTER TABLE t ADD COLUMN a INT ZEROFILL NULL", "ZEROFILL", id="c-zerofill"),
    pytest.param("ALTER TABLE t ADD COLUMN a TEXT CHARACTER SET utf8mb4 NULL", "CHARACTER SET", id="c-character-set"),
    pytest.param("ALTER TABLE t ADD COLUMN a TEXT CHARSET utf8mb4 NULL", "CHARACTER SET", id="c-charset"),
    pytest.param("ALTER TABLE t ADD COLUMN a TINYINT NULL", "TINYINT", id="c-tinyint"),
    pytest.param("ALTER TABLE t ADD COLUMN a MEDIUMTEXT NULL", "MEDIUMTEXT", id="c-mediumtext"),
    pytest.param("ALTER TABLE t ADD COLUMN a DATETIME NULL", "DATETIME", id="c-datetime"),
    pytest.param("ALTER TABLE t ADD COLUMN a DOUBLE NULL", "DOUBLE", id="c-double"),
    pytest.param("ALTER TABLE t ADD COLUMN a ENUM('x', 'y') NULL", "ENUM", id="c-enum"),
    pytest.param("ALTER TABLE t ADD COLUMN a BLOB NULL", "BLOB", id="c-blob"),
    pytest.param("ALTER TABLE t ADD COLUMN a VARCHAR('8') NULL", "type argument", id="c-string-type-argument"),
    pytest.param("ALTER TABLE t ADD COLUMN a TEXT COLLATE c NULL", "COLLATE", id="c-collate-unquoted"),
    pytest.param("ALTER TABLE t ADD COLUMN a TEXT COLLATE utf8mb4_bin NULL", "COLLATE", id="c-collate-mariadb"),
]


@pytest.mark.parametrize(("sql", "construct"), MARIADB_ONLY_SHAPES)
def test_a_mariadb_only_shape_is_red_on_a_postgresql_module(sql: str, construct: str) -> None:
    reason = pg_red(sql)
    assert construct in reason and "PostgreSQL" in reason, reason
    assert construct in red(sql, module="wiki-db")


@pytest.mark.parametrize(
    ("sql", "construct"),
    [p for p in MARIADB_ONLY_SHAPES if p.id not in ("c-double", "c-string-type-argument", "c-blob", "c-enum", "a-on-update")]
    + [pytest.param("ALTER TABLE t ADD COLUMN a DOUBLE NULL", "", id="c-double")],
)
def test_the_same_mariadb_shape_stays_green_on_a_mariadb_module(sql: str, construct: str) -> None:
    assert green(sql, module="iam-db") in ("A", "B", "C")


def test_a_backtick_in_a_seed_insert_is_red_on_a_postgresql_module() -> None:
    entry = mc.SeedEntry(module="memory-db", table="t", columns=("a",), reason="r", adr="ADR-1099")
    reason = red("INSERT INTO t (`a`) VALUES (1)", allowlist=(entry,), module="memory-db")
    assert "backtick" in reason and "PostgreSQL" in reason, reason
    iam = mc.SeedEntry(module="iam-db", table="t", columns=("a",), reason="r", adr="ADR-1099")
    assert green("INSERT INTO t (`a`) VALUES (1)", allowlist=(iam,)) == "D"


def test_insert_ignore_is_red_on_a_postgresql_module() -> None:
    entry = mc.SeedEntry(module="memory-db", table="t", columns=("a",), reason="r", adr="ADR-1099")
    reason = red("INSERT IGNORE INTO t (a) VALUES (1)", allowlist=(entry,), module="memory-db")
    assert "IGNORE" in reason and "PostgreSQL" in reason, reason
    assert green("INSERT INTO t (a) VALUES (1)", allowlist=(entry,), module="memory-db") == "D"


@pytest.mark.parametrize("name", ["concurrently", "user", "order"])
def test_a_postgresql_reserved_word_in_the_mariadb_index_form_is_red_on_a_postgresql_module(name: str) -> None:
    for sql in (f"CREATE INDEX {name} ON t (a)", f"CREATE INDEX ix ON {name} (a)", f"CREATE INDEX ix ON t ({name})"):
        assert "reserved word" in pg_red(sql), sql


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("CREATE INDEX ix ON t (a, b DESC)", id="b-mariadb-plain"),
        pytest.param("CREATE TABLE t (id BIGINT NOT NULL, note TEXT NULL, PRIMARY KEY (id))", id="a-plain"),
        pytest.param("CREATE TABLE IF NOT EXISTS t (at TIMESTAMP NULL, ok BOOLEAN NOT NULL DEFAULT FALSE)", id="a-if-not-exists"),
        pytest.param("ALTER TABLE t ADD COLUMN IF NOT EXISTS a VARCHAR(64) NOT NULL DEFAULT 'x'", id="c-varchar-default"),
        pytest.param("ALTER TABLE t ADD COLUMN a NUMERIC(10, 2) NULL, ADD COLUMN b SMALLINT NULL", id="c-two-columns"),
        pytest.param("ALTER TABLE t ADD COLUMN a TIMESTAMP NULL", id="c-timestamp"),
        pytest.param("ALTER TABLE t ADD COLUMN a JSON NULL", id="c-json"),
        pytest.param(
            "CREATE TABLE t (id BIGINT NOT NULL, d DOUBLE PRECISION NULL, s CHARACTER VARYING(8) NULL, comment TEXT NULL, "
            "p BIGINT NULL REFERENCES q (id) ON DELETE SET NULL ON UPDATE CASCADE, PRIMARY KEY (id), UNIQUE (s), "
            "FOREIGN KEY (p) REFERENCES q (id) ON UPDATE NO ACTION)",
            id="a-postgresql-keywords",
        ),
    ],
)
def test_a_portable_shape_stays_green_on_a_postgresql_module(sql: str) -> None:
    assert pg_green(sql) in ("A", "B", "C")


@pytest.mark.parametrize("config", ["klingon", "English", "pg_catalog", "english_stem", "a" * 63])
def test_an_unknown_bm25_text_config_is_red(config: str) -> None:
    reason = pg_red(f"CREATE INDEX ix ON t USING bm25 (content) WITH (text_config = '{config}')")
    assert "text_config" in reason, reason


@pytest.mark.parametrize("config", ["english", "simple", "german", "yiddish", "armenian"])
def test_a_built_in_bm25_text_config_stays_green(config: str) -> None:
    assert pg_green(f"CREATE INDEX ix ON t USING bm25 (content) WITH (text_config = '{config}')") == "B"


def test_wiki_db_migration_4s_double_quoted_collation_stays_red() -> None:
    """yaadgaar 1528: E4 is not widened for `COLLATE "C"`; the verdict and its reason are unchanged."""
    reason = red('CREATE TABLE wiki_page_chunk (search_text TEXT COLLATE "C" NOT NULL)', module="wiki-db")
    assert "double-quoted" in reason, reason


# Review of argocd#425 (yaadgaar 1527): SIGNED in class A, type arguments PostgreSQL refuses, and PostgreSQL reserved
# words as names in classes A, C and D, on a PostgreSQL module.
REVIEW_425_SHAPES = [
    pytest.param("CREATE TABLE t (a INT SIGNED NULL)", "SIGNED", id="a-signed"),
    pytest.param("ALTER TABLE t ADD COLUMN a INT(11) NULL", "type argument", id="c-int-display-width"),
    pytest.param("ALTER TABLE t ADD COLUMN a BIGINT(20) NOT NULL DEFAULT 0", "type argument", id="c-bigint-display-width"),
    pytest.param("CREATE TABLE t (a INT(11) NOT NULL)", "type argument", id="a-int-display-width"),
    pytest.param("ALTER TABLE t ADD COLUMN a BOOLEAN(1) NULL", "type argument", id="c-boolean-argument"),
    pytest.param("ALTER TABLE t ADD COLUMN a FLOAT(7, 2) NULL", "type argument", id="c-float-two-arguments"),
    pytest.param("ALTER TABLE t ADD COLUMN a TEXT(100) NULL", "type argument", id="c-text-argument"),
    pytest.param("ALTER TABLE t ADD COLUMN a VARCHAR(0) NULL", "type argument", id="c-varchar-zero"),
    pytest.param("CREATE TABLE t (a VARCHAR(0) NULL)", "type argument", id="a-varchar-zero"),
    pytest.param("ALTER TABLE t ADD COLUMN a TIMESTAMP(7) NULL", "type argument", id="c-timestamp-seven"),
    pytest.param("CREATE TABLE user (id BIGINT NOT NULL)", "reserved word", id="a-reserved-table"),
    pytest.param("CREATE TABLE IF NOT EXISTS offset (id BIGINT NOT NULL)", "reserved word", id="a-reserved-table-if-not-exists"),
    pytest.param("CREATE TABLE t (id BIGINT NOT NULL, offset INT NULL)", "reserved word", id="a-reserved-column"),
    pytest.param("ALTER TABLE t ADD COLUMN user TEXT NULL", "reserved word", id="c-reserved-column"),
    pytest.param("ALTER TABLE user ADD COLUMN a TEXT NULL", "reserved word", id="c-reserved-table"),
    pytest.param("ALTER TABLE t ADD COLUMN IF NOT EXISTS end TEXT NULL", "reserved word", id="c-reserved-column-if-not-exists"),
]


@pytest.mark.parametrize(("sql", "construct"), REVIEW_425_SHAPES)
def test_a_review_425_shape_is_red_on_a_postgresql_module(sql: str, construct: str) -> None:
    reason = pg_red(sql)
    assert construct in reason and "PostgreSQL" in reason, reason
    assert construct in red(sql, module="wiki-db")


@pytest.mark.parametrize(("sql", "construct"), [p for p in REVIEW_425_SHAPES if "zero" not in p.id and "seven" not in p.id])
def test_a_review_425_shape_stays_green_on_a_mariadb_module(sql: str, construct: str) -> None:
    assert green(sql, module="iam-db") in ("A", "C")


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("INSERT INTO user (a) VALUES (1)", id="table"),
        pytest.param("INSERT INTO t (offset) VALUES (1)", id="column"),
    ],
)
def test_a_reserved_word_in_a_seed_insert_is_red_on_a_postgresql_module(sql: str) -> None:
    entries = tuple(mc.SeedEntry(module="memory-db", table=t, columns=(c,), reason="r", adr="ADR-1099") for t, c in (("user", "a"), ("t", "offset")))
    reason = red(sql, allowlist=entries, module="memory-db")
    assert "reserved word" in reason, reason


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("ALTER TABLE t ADD COLUMN a VARCHAR(1) NULL, ADD COLUMN b CHAR(10485760) NULL", id="c-char-bounds"),
        pytest.param("ALTER TABLE t ADD COLUMN a NUMERIC(10, 2) NULL, ADD COLUMN b DECIMAL(1000) NULL", id="c-numeric"),
        pytest.param("ALTER TABLE t ADD COLUMN a FLOAT(53) NULL, ADD COLUMN b BIT(8) NULL", id="c-float-bit"),
        pytest.param("ALTER TABLE t ADD COLUMN a TIMESTAMP(0) NULL, ADD COLUMN b TIME(6) NULL", id="c-precision"),
        pytest.param("CREATE TABLE t (a VARCHAR(96) NOT NULL, b NUMERIC(12, 4) NULL, c TIMESTAMPTZ NOT NULL, d BYTEA NULL)", id="a-arguments"),
        pytest.param("CREATE TABLE t (id BIGINT NOT NULL, name TEXT NULL, version BIGINT NULL, CONSTRAINT pk PRIMARY KEY (id))", id="a-names"),
    ],
)
def test_a_postgresql_type_argument_and_name_stay_green(sql: str) -> None:
    assert pg_green(sql) in ("A", "C")


def test_a_collate_reason_does_not_claim_no_built_in_collation() -> None:
    reason = pg_red("ALTER TABLE t ADD COLUMN a TEXT COLLATE pg_c_utf8 NULL")
    assert "COLLATE" in reason and "no built-in" not in reason, reason
    reason = pg_red("CREATE TABLE t (a TEXT COLLATE ucs_basic NULL)")
    assert "COLLATE" in reason and "MariaDB only" not in reason, reason
