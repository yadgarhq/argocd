"""Which migration a -db pin may add without a human (ADR-1099, car C10 part 3).

PURE: a string in, a verdict out. No file, network or database is read here;
`pin_bump.migration_audit` (E4) hands in each added migration's Rust `sql:`
expression and the seed allowlist, and records the verdict.

A migration is admitted only when ALL of these hold:

1. its `sql:` is a Rust string literal (`"…".into()`, `.to_string()`,
   `.to_owned()`, `String::from("…")`, raw `r#"…"#`). `format!`, `concat!`, a
   const or anything else is non-literal: the SQL that runs is not the text
   read here;
2. the decoded SQL is ONE statement. The lexer splits on `;` outside quotes,
   backticks and comments; a single trailing `;` is allowed, any other `;` is
   red (Max, 2026-10-31: no statement-wise admission);
3. that statement is one of the four classes below, read by a positive
   grammar. A token the grammar does not expect is red, never skipped.

| Class | Statement |
| --- | --- |
| A | `CREATE TABLE [IF NOT EXISTS] t (…) [ENGINE=InnoDB] [CHARSET] [COLLATE] [COMMENT]`: no OR REPLACE, TEMPORARY, SELECT, LIKE, VALUES, TABLE, WITH |
| B | `CREATE INDEX [IF NOT EXISTS] i ON t (cols) [USING BTREE or HASH] [COMMENT '…']`, or PostgreSQL's `… ON t USING <method> (cols) [WITH (name = value, …)]`: non-unique |
| C | `ALTER TABLE t ADD COLUMN …[, ADD COLUMN …]`: each nullable or `NOT NULL DEFAULT <literal>`; `VECTOR(n)` with 1 ≤ n ≤ 2000 |
| D | `INSERT [IGNORE] INTO t (cols) VALUES (literals)[, …]` whose (module, table, cols) is allowlisted |

Class B's PostgreSQL form (yaadgaar 1164; memory-db is on PostgreSQL 17,
ADR-1638) is admitted only for a module on `POSTGRES_MODULES` (memory-db,
wiki-db; yaadgaar 1356): MariaDB refuses it at apply. It names its access
method before the key parts: one of `INDEX_METHODS` (btree, hash, gin, gist,
bm25, hnsw), any other red. Each key part is a bare column with ASC or DESC: an
expression, an operator class and a prefix are red, and so is an unquoted
PostgreSQL reserved word (`PG_RESERVED`: CONCURRENTLY, CURRENT_USER, …) as the
index, table or column name; a backtick-quoted identifier (MariaDB quoting) is
red anywhere in the statement. Only `WITH (name = value, …)` may follow, each
name once, held to its method's list (`INDEX_PARAMETERS`, yaadgaar 1356):
btree fillfactor 10..100 and deduplicate_items; hash and gist fillfactor
10..100; gin fastupdate and gin_pending_list_limit (64 up); hnsw m 2..100 and
ef_construction 4..1000, ef_construction at least 2 * m (defaults 16 and 64);
bm25 text_config, a single-quoted unqualified name.
A boolean is an unquoted ON, OFF, TRUE or FALSE, an integer an unsigned one.
INCLUDE, WHERE, TABLESPACE and anything else are red.

One operator-class shape is admitted (yaadgaar 1172, memory-db M18, ADR-1832):
`USING hnsw (column <opclass>)` with ONE key part (hnsw without one is red:
pgvector has no default hnsw opclass), the opclass an unquoted,
unqualified word from `HNSW_OPCLASSES` (vector_cosine_ops only), no ASC, DESC
or opclass parameters after it. Its WITH clause takes only `m` (2..100) and
`ef_construction` (4..1000), each once, each an unsigned integer, the bounds
pgvector's own (`src/hnsw.h`), with ef_construction at least 2 * m. Any other operator
class, an operator class on another method and any other WITH key are red.

MARIADB-ONLY SHAPES ARE RED ON A POSTGRESQL MODULE (yaadgaar 1527; `POSTGRES_MODULES`; narrowing only,
ADR-1898). Each passes on MariaDB and is a syntax error at PostgreSQL's apply: a backtick-quoted identifier in
any class; any class A table option (ENGINE, CHARSET, COLLATE, COMMENT) and, in the column list, a
`MARIADB_ONLY_WORDS` word (AUTO_INCREMENT, UNSIGNED, SIGNED, ZEROFILL, TINYINT, MEDIUMTEXT, DATETIME, …), a column type
off `POSTGRES_COLUMN_TYPES` (DOUBLE only with PRECISION), an inline KEY, INDEX, FULLTEXT, SPATIAL, UNIQUE KEY or
UNIQUE INDEX, CHARACTER SET, CHARSET, COLLATE, COMMENT '…' and ON UPDATE other than a referential action; in the class B
MariaDB form a column prefix, any option after the key parts (USING BTREE or HASH, COMMENT) and a PostgreSQL
reserved word as the index, table or column name; in class C a type off `POSTGRES_COLUMN_TYPES`, a type
argument that is not a number, and COMMENT, AFTER, FIRST, UNSIGNED, SIGNED, ZEROFILL, CHARACTER SET and COLLATE; in
class D INSERT IGNORE. On every module, bm25's text_config must name one of PostgreSQL 17's built-in
configurations (`TEXT_CONFIGS`), lowercase. Review of argocd#425: on a PostgreSQL module a type argument off
`POSTGRES_TYPE_ARGUMENTS` (INT(11), TEXT(100), VARCHAR(0)) is red in classes A and C, and an unquoted PostgreSQL
reserved word (`PG_RESERVED`) is red as a table or column name in classes A, C and D.

TEXT POSTGRESQL SPLITS OTHERWISE is red in every class, for every module
(`LEXER_SPLITS`, reviews of argocd#318). Six split points are refused: a NUL byte anywhere (a comment or a string included), a `#`
comment, a `/*` nested in a comment (an overlapping `/*/*/` included), a `--`
with no space after it, a carriage return inside a `--` comment and a `$`
outside a literal. Each hides from one server text the other runs, so a second
statement could pass as one. The list is the split points known so far, not a
proof that there are no others: this lexer does not model PostgreSQL's, and any
other PostgreSQL-only syntax is refused by the positive grammar or fails at
parse.

Class D (car 3) takes one value per column in every row, each a number, a
SINGLE-quoted ASCII string (a double-quoted one is an identifier under
ANSI_QUOTES), NULL, TRUE or FALSE; no repeated column. An allowlist entry of
the same module and the EXACT table name (MariaDB table names are
case-sensitive on Linux) admits it only when the INSERT names EXACTLY the
entry's columns, no fewer and no more, compared case-insensitively as MariaDB
compares column names, after the ASCII check (ADR-1102, which supersedes
ADR-1101's subset rule; Max, 2026-10-31). The red reason names the missing
and the extra columns. `pin_bump`
parses the allowlist from the base; when it is unusable, every INSERT is red
with that reason and the DDL classes are unaffected.

Class A is a NEW table, so its own CHECK, FOREIGN KEY and UNIQUE KEY touch no
existing row and stay green; LIKE is red only as `CREATE TABLE t LIKE s` or
`(LIKE s)`, never as an operator inside a CHECK; SELECT is red anywhere in the
statement, and after the column list only `ENGINE [=] InnoDB`, `[DEFAULT]
{CHARSET | CHARACTER SET} [=] name`, `[DEFAULT] COLLATE [=] name` and
`COMMENT [=] '…'` are allowed, each once: DATA / INDEX DIRECTORY, CONNECTION,
another engine and PARTITION BY are red. Class C allows per spec only: a type from `COLUMN_TYPES` and its
literal arguments, or pgvector's `VECTOR(n)` with exactly one unsigned integer n, 1 ≤ n ≤ `VECTOR_MAX_DIMENSIONS`
(2000, pgvector's HNSW limit, so every admitted column can take the admitted index; yaadgaar 1172; on a VECTOR column
no CHARACTER SET, no COLLATE and no DEFAULT but DEFAULT NULL, yaadgaar 1356), UNSIGNED / SIGNED / ZEROFILL, CHARACTER SET
/ CHARSET / COLLATE, NULL or NOT NULL, DEFAULT <literal>, COMMENT '<literal>',
AFTER <column> / FIRST, and IF NOT EXISTS, each attribute once; a TIMESTAMP
needs an explicit NULL or a literal DEFAULT; an inline UNIQUE, PRIMARY KEY,
CHECK, REFERENCES, AUTO_INCREMENT, a generated column, ON UPDATE and an
ALGORITHM= / LOCK= clause are red.

FAIL CLOSED in the lexer. It is ASCII, as MariaDB's is: whitespace is
`\t\n\v\f\r` and space only, `-- ` needs an ASCII space or control character
after it, digits are `[0-9]`, and any other non-ASCII character outside a
string, a quoted identifier or a comment is red. A backslash inside a string literal is red, because
whether it escapes the quote depends on the server's `NO_BACKSLASH_ESCAPES`,
and an under-split could hide a second statement. An executable comment
(`/*!…*/`, `/*M!…*/`) is red: the server runs what this lexer would skip.

The checksum is SHA-256 of the decoded literal's UTF-8 bytes, lowercase hex:
byte for byte what `yadgar-store` records in its ledger (`Migration::checksum`,
`store/src/migrate/checksum.rs`).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Sequence

CLASSES = {
    "A": "CREATE TABLE",
    "B": "non-unique CREATE INDEX",
    "C": "ALTER TABLE ADD COLUMN, nullable or NOT NULL DEFAULT <literal>",
    "D": "allowlisted literal INSERT",
}

MULTI_STATEMENT = "multi-statement migration; ruled red (ADR-1099)"
NON_LITERAL = "non-literal sql (not one Rust string literal: format!, concat!, a const or an expression); the SQL that runs cannot be read"


@dataclass(frozen=True, kw_only=True)
class SeedEntry:
    """One entry of `scripts/gates/migration_seed_allowlist.json` (ADR-1099), parsed from the BASE by `pin_bump`."""

    module: str
    table: str
    columns: tuple[str, ...]
    reason: str
    adr: str


@dataclass(frozen=True, kw_only=True)
class StatementVerdict:
    text: str
    statement_class: str | None
    reason: str


@dataclass(frozen=True, kw_only=True)
class MigrationVerdict:
    """`reason` is None when admitted; `sql` and `checksum` are None when the literal could not be read; `seed_entry`
    is the allowlist entry that admitted a class D INSERT (the first matching one in file order), else None."""

    sql: str | None
    checksum: str | None
    statements: tuple[StatementVerdict, ...]
    statement_class: str | None
    reason: str | None
    seed_entry: SeedEntry | None = None
    # yaadgaar 1367: the PostgreSQL extensions the admitted statement needs (`vector` for a VECTOR(n) column or an
    # hnsw vector opclass), sorted; empty when red. `pin_bump` E1 admits a CNPG Database extension append only for these.
    extensions: tuple[str, ...] = ()

    @property
    def admitted(self) -> bool:
        return self.reason is None


class Red(Exception):
    """A statement outside every class; the message is the reason."""


# ── the Rust literal ────────────────────────────────────────────────────────

_PLAIN = r'"(?P<plain>(?:[^"\\]|\\.)*)"'
# A raw literal ends at the FIRST `"` followed by its own hashes, as rustc ends it. A lazy `.*?` is not enough: under
# `fullmatch` it backtracks past that delimiter, so `r#"a"#.to_string() + X + r#"b"#` would read as one literal.
_RAW = r'r(?P<hashes>#*)"(?P<raw>(?:(?!"(?P=hashes)).)*)"(?P=hashes)'
_CONVERSION = r"(?:\s*\.\s*(?:into|to_string|to_owned)\s*\(\s*\))?"
LITERAL_EXPRESSION = re.compile(rf"(?:{_PLAIN}|{_RAW}){_CONVERSION}", re.DOTALL | re.ASCII)
STRING_FROM = re.compile(rf"String\s*::\s*from\s*\(\s*(?:{_PLAIN}|{_RAW})\s*\)", re.DOTALL | re.ASCII)
SIMPLE_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", "0": "\0", "'": "'", '"': '"'}


def _unescape(body: str) -> str | None:
    out: list[str] = []
    i = 0
    while i < len(body):
        char = body[i]
        if char != "\\":
            out.append(char)
            i += 1
            continue
        nxt = body[i + 1] if i + 1 < len(body) else ""
        if nxt in SIMPLE_ESCAPES:
            out.append(SIMPLE_ESCAPES[nxt])
            i += 2
        elif nxt == "\n":
            # A line continuation: rustc skips the newline and every whitespace character after it.
            i += 2
            while i < len(body) and body[i] in " \t\n\r":
                i += 1
        elif nxt == "x" and re.fullmatch(r"[0-7][0-9a-fA-F]", body[i + 2 : i + 4]):
            out.append(chr(int(body[i + 2 : i + 4], 16)))
            i += 4
        elif nxt == "u" and (match := re.match(r"u\{([0-9a-fA-F_]{1,8})\}", body[i + 1 :])):
            point = int(match.group(1).replace("_", ""), 16)
            if 0xD800 <= point <= 0xDFFF or point > 0x10FFFF:
                return None  # rustc refuses a surrogate or an out-of-range scalar
            out.append(chr(point))
            i += 1 + match.end()
        else:
            return None
    return "".join(out)


def rust_literal(expression: str) -> str | None:
    """The string the Rust `expression` builds when it is one string literal (converted to `String`); else None."""
    text = expression.strip().replace("\r\n", "\n")
    match = LITERAL_EXPRESSION.fullmatch(text) or STRING_FROM.fullmatch(text)
    if not match:
        return None
    if match.group("raw") is not None:
        return match.group("raw")
    return _unescape(match.group("plain"))


# ── the lexer ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Token:
    kind: str  # word, ident, string, number, punct
    value: str  # a word upper-cased; an identifier or string unquoted
    raw: str = field(default="", compare=False)  # the source text, quotes included: a word's case, a string's quote

    def is_word(self, *words: str) -> bool:
        return self.kind == "word" and self.value in words


WORD = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*", re.ASCII)
NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?", re.ASCII)
# MariaDB's lexer is ASCII: only these are whitespace, and `-- ` needs an ASCII space or control character after it.
# A Unicode space (U+00A0, U+2028) is no separator to the server, so it is red here, never skipped.
WHITESPACE = " \t\n\v\f\r"
PUNCT = set("(),;=.-+*<>!%/&|^~:")


def _quoted(sql: str, start: int) -> tuple[str, int]:
    quote, i, out = sql[start], start + 1, []
    while i < len(sql):
        if sql[i] == "\\" and quote != "`":
            raise Red("unparseable: a backslash in a string literal (its meaning depends on NO_BACKSLASH_ESCAPES)")
        if sql[i] == quote:
            if sql.startswith(quote * 2, i):
                out.append(quote)
                i += 2
                continue
            return "".join(out), i + 1
        out.append(sql[i])
        i += 1
    raise Red(f"unparseable: unterminated {quote} literal")


# TEXT POSTGRESQL SPLITS OTHERWISE (reviews of argocd#318). This lexer is MariaDB's, and memory-db runs PostgreSQL
# 17 (ADR-1638). Each construct below hides text from one server that the other runs, so a second statement can sit
# where this lexer reads a comment or a string. MariaDB needs none of them in a migration, so each is red for every
# class and every module. These are the split points known so far, not a complete list: anything else PostgreSQL
# lexes differently is refused by the positive grammar or fails at parse.
LEXER_SPLITS = {
    "#": "a # comment is not admitted (MariaDB skips it, PostgreSQL reads # as an operator and runs the rest)",
    "/*": "a nested /* inside a comment is not admitted (PostgreSQL nests block comments, MariaDB ends at the first */)",
    "--": "-- with no space after it is not admitted (a comment to PostgreSQL, two minus signs to MariaDB)",
    "\r": "a carriage return inside a -- comment is not admitted (PostgreSQL ends the comment there, MariaDB at the line feed)",
    "$": "a $ outside a literal is not admitted (PostgreSQL reads $$ … $$ as a string, MariaDB as an identifier)",
    "\0": "a NUL byte is not admitted anywhere (PostgreSQL refuses it, MariaDB may stop reading at it; a comment or a string could hide text)",
}


def tokens(sql: str) -> list[Token]:
    """MariaDB's lexing of `sql`: comments dropped, literals unquoted. Raises `Red` on anything it cannot read, and on
    the text PostgreSQL is known to split differently (`LEXER_SPLITS`): a `#` comment, a nested `/*`, a `--` with no
    space after it, a carriage return inside a `--` comment, and a `$` outside a literal."""
    if "\0" in sql:
        raise Red(LEXER_SPLITS["\0"])
    found: list[Token] = []
    i = 0
    while i < len(sql):
        char = sql[i]
        if char in WHITESPACE:
            i += 1
        elif sql.startswith("--", i) and (i + 2 == len(sql) or sql[i + 2] == " " or ord(sql[i + 2]) < 32):
            stop = sql.find("\n", i)
            stop = len(sql) if stop < 0 else stop
            if "\r" in sql[i:stop]:
                raise Red(LEXER_SPLITS["\r"])
            i = stop
        elif sql.startswith("--", i):
            raise Red(LEXER_SPLITS["--"])
        elif char == "#":
            raise Red(LEXER_SPLITS["#"])
        elif sql.startswith("/*", i):
            if sql.startswith("/*!", i) or sql.startswith("/*M!", i):
                raise Red("executable comment (/*! */): the server runs what a comment hides")
            stop = sql.find("*/", i + 2)
            if stop < 0:
                raise Red("unparseable: unterminated /* comment")
            # Up to and including the `*` of the closing `*/`: in `/*/*/` PostgreSQL reads that `*` as a nested `/*`.
            if "/*" in sql[i + 2 : stop + 1]:
                raise Red(LEXER_SPLITS["/*"])
            i = stop + 2
        elif char in "'\"`":
            value, stop = _quoted(sql, i)
            found.append(Token("ident" if char == "`" else "string", value, sql[i:stop]))
            i = stop
        elif match := NUMBER.match(sql, i):
            found.append(Token("number", match.group(), match.group()))
            i = match.end()
        elif match := WORD.match(sql, i):
            if "$" in match.group():
                raise Red(LEXER_SPLITS["$"])
            found.append(Token("word", match.group().upper(), match.group()))
            i = match.end()
        elif char in PUNCT:
            found.append(Token("punct", char))
            i += 1
        else:
            raise Red(f"unparseable: unexpected character {char!r}")
    return found


def statements(sql: str) -> list[list[Token]]:
    """`sql`'s statements, split on `;` outside literals and comments; one trailing `;` ends the last one."""
    pieces: list[list[Token]] = [[]]
    for token in tokens(sql):
        if token == Token("punct", ";"):
            pieces.append([])
        else:
            pieces[-1].append(token)
    if len(pieces) > 1 and not pieces[-1]:
        pieces.pop()
    return pieces


# ── the grammar ─────────────────────────────────────────────────────────────


class Cursor:
    def __init__(self, items: list[Token]) -> None:
        self.items, self.at = items, 0
        self.extensions: set[str] = set()  # the PostgreSQL extensions the statement read so far needs (yaadgaar 1367)

    def peek(self, offset: int = 0) -> Token | None:
        index = self.at + offset
        return self.items[index] if index < len(self.items) else None

    def done(self) -> bool:
        return self.at >= len(self.items)

    def take(self) -> Token:
        token = self.peek()
        if token is None:
            raise Red("unparseable: the statement ends early")
        self.at += 1
        return token

    def accept(self, *words: str) -> bool:
        """Consume the words in sequence when they all come next."""
        if all((t := self.peek(k)) is not None and t.is_word(w) for k, w in enumerate(words)):
            self.at += len(words)
            return True
        return False

    def expect(self, *words: str, why: str) -> None:
        if not self.accept(*words):
            raise Red(why)

    def punct(self, char: str) -> bool:
        if self.peek() == Token("punct", char):
            self.at += 1
            return True
        return False

    def name(self, what: str) -> str:
        token = self.take()
        if token.kind not in ("word", "ident"):
            raise Red(f"unparseable: expected a {what} name")
        if self.peek() == Token("punct", "."):
            raise Red(f"a qualified {what} name is not admitted")
        return token.value.lower() if token.kind == "word" else token.value

    def group(self) -> list[Token]:
        """The tokens between a `(` at the cursor and its matching `)`, both consumed."""
        if not self.punct("("):
            raise Red("unparseable: expected (")
        depth, start = 1, self.at
        while depth:
            token = self.take()
            depth += {Token("punct", "("): 1, Token("punct", ")"): -1}.get(token, 0)
        return self.items[start : self.at - 1]


def _balanced(items: list[Token]) -> bool:
    depth = 0
    for token in items:
        depth += {Token("punct", "("): 1, Token("punct", ")"): -1}.get(token, 0)
        if depth < 0:
            return False
    return depth == 0


def _split_commas(items: list[Token]) -> list[list[Token]]:
    parts: list[list[Token]] = [[]]
    depth = 0
    for token in items:
        if token == Token("punct", ",") and depth == 0:
            parts.append([])
            continue
        depth += {Token("punct", "("): 1, Token("punct", ")"): -1}.get(token, 0)
        parts[-1].append(token)
    return parts


def _single_quoted(token: Token | None) -> bool:
    """A SINGLE-quoted string token. A double-quoted text is an identifier under ANSI_QUOTES (yaadgaar 511, 512)."""
    return token is not None and token.kind == "string" and token.raw.startswith("'")


def _literal(cursor: Cursor) -> bool:
    """Consume one SQL literal (single-quoted string, signed number, NULL, TRUE, FALSE); False, consuming nothing, if
    none. A double-quoted text is an identifier under ANSI_QUOTES, so it is no literal (yaadgaar 511)."""
    token = cursor.peek()
    if token is None:
        return False
    if token.kind == "string" and not token.raw.startswith("'"):
        return False
    if token.kind in ("string", "number") or token.is_word("NULL", "TRUE", "FALSE"):
        cursor.at += 1
        return True
    nxt = cursor.peek(1)
    if token in (Token("punct", "-"), Token("punct", "+")) and nxt is not None and nxt.kind == "number":
        cursor.at += 2
        return True
    return False


def _create_table(cursor: Cursor, module: str) -> str:
    cursor.accept("IF", "NOT", "EXISTS")
    if module in POSTGRES_MODULES:
        _not_reserved(cursor.peek(), "table", form="module")
    cursor.name("table")
    if cursor.peek() is None or cursor.peek() != Token("punct", "("):
        raise Red("CREATE TABLE without a column list (LIKE, AS SELECT) is not admitted")
    if any(token.is_word("SELECT") for token in cursor.items):
        raise Red("CREATE TABLE with a SELECT is not admitted (it copies existing rows)")
    if any(token.kind == "string" and not token.raw.startswith("'") for token in cursor.items):
        raise Red("CREATE TABLE with a double-quoted text is not admitted (an identifier under ANSI_QUOTES, not a string)")
    body = cursor.group()
    if not body or body[0].is_word("LIKE", "VALUES", "TABLE", "WITH") or body[0] == Token("punct", "("):
        raise Red(f"CREATE TABLE ({body[0].value if body else ''} …) is not admitted; only column and key definitions")
    if module in POSTGRES_MODULES:
        # yaadgaar 1527: PostgreSQL has no table options and none of these words; each fails at apply.
        _postgres_table_body(body)
        if not cursor.done():
            option = cursor.peek()
            shown_option = "CHARSET" if option.is_word("DEFAULT", "CHARACTER") else option.value
            raise Red(f"CREATE TABLE option {shown_option} is not admitted on a PostgreSQL module (MariaDB only; PostgreSQL has no table options)")
    _table_options(cursor)
    return "A"


def _postgres_table_body(body: list[Token]) -> None:
    """Red on a MariaDB-only shape in a CREATE TABLE column list on a POSTGRES_MODULES module (yaadgaar 1527). A
    blocklist, because class A does not parse its column list: a `MARIADB_ONLY_WORDS` word anywhere; per element, an
    inline KEY / INDEX / FULLTEXT / SPATIAL or UNIQUE KEY / INDEX, a column type off `POSTGRES_COLUMN_TYPES` among
    `COLUMN_TYPES` (DOUBLE only with PRECISION); anywhere, CHARACTER SET, CHARSET, COLLATE (unquoted it folds to
    reads no collation name against the server; double-quoted it is red above), COMMENT '…' and ON UPDATE other
    than a referential action. Per column element too (review of argocd#425): a PostgreSQL reserved word as the
    column name and a type argument `POSTGRES_TYPE_ARGUMENTS` does not admit."""

    def refuse(what: str, why: str = "MariaDB only; PostgreSQL refuses it") -> None:
        raise Red(f"CREATE TABLE with {what} is not admitted on a PostgreSQL module ({why})")

    if word := next((t.value for t in body if t.kind == "word" and t.value in MARIADB_ONLY_WORDS), None):
        refuse(word)
    for element in _split_commas(body):
        head = element[0] if element else None
        if head is not None and head.is_word("KEY", "INDEX", "FULLTEXT", "SPATIAL"):
            refuse(f"an inline {head.value}")
        if head is not None and head.kind in ("word", "ident") and not head.is_word("CONSTRAINT", "PRIMARY", "FOREIGN", "UNIQUE", "CHECK", "EXCLUDE"):
            _not_reserved(head, "column", form="module")
            kind = element[1] if len(element) > 1 else None
            after = element[2] if len(element) > 2 else None
            if kind is not None and kind.kind == "word" and kind.value in COLUMN_TYPES - POSTGRES_COLUMN_TYPES:
                if not (kind.is_word("DOUBLE") and after is not None and after.is_word("PRECISION")):
                    refuse(f"type {kind.value}")
            if kind is not None and kind.kind == "word" and kind.value in COLUMN_TYPES and after == Token("punct", "("):
                _postgres_type_arguments(kind.value, _split_commas(Cursor(element[2:]).group()), f"column {head.value}")
    for token, nxt in zip(body, body[1:] + [Token("punct", "")]):
        if token.is_word("UNIQUE") and nxt.is_word("KEY", "INDEX"):
            refuse(f"UNIQUE {nxt.value}")
        if (token.is_word("CHARACTER") and nxt.is_word("SET")) or token.is_word("CHARSET"):
            refuse("CHARACTER SET")
        if token.is_word("COLLATE"):
            refuse("COLLATE", COLLATE_WHY)
        if token.is_word("COMMENT") and nxt.kind == "string":
            refuse("COMMENT")
    for index, token in enumerate(body[:-2]):
        if token.is_word("ON") and body[index + 1].is_word("UPDATE") and not body[index + 2].is_word("CASCADE", "RESTRICT", "SET", "NO"):
            refuse(f"ON UPDATE {body[index + 2].value}")


def _table_options(cursor: Cursor) -> None:
    """A positive list, each at most once, in any order: ENGINE [=] InnoDB, [DEFAULT] {CHARSET | CHARACTER SET} [=]
    name, [DEFAULT] COLLATE [=] name, COMMENT [=] '…'. Anything else (DATA / INDEX DIRECTORY, CONNECTION, another
    engine, PARTITION BY, a comma) is red: those reach the filesystem, another server, or a non-transactional
    engine."""
    seen: set[str] = set()

    def once(option: str) -> None:
        if option in seen:
            raise Red(f"CREATE TABLE option {option} given twice")
        seen.add(option)

    while not cursor.done():
        if cursor.accept("ENGINE"):
            once("ENGINE")
            cursor.punct("=")
            if not cursor.accept("INNODB"):
                raise Red(f"CREATE TABLE ENGINE {cursor.take().value} is not admitted; only InnoDB")
            continue
        default = cursor.accept("DEFAULT")
        if cursor.accept("CHARSET") or cursor.accept("CHARACTER", "SET"):
            once("CHARSET")
        elif cursor.accept("COLLATE"):
            once("COLLATE")
        elif not default and cursor.accept("COMMENT"):
            once("COMMENT")
            cursor.punct("=")
            if cursor.take().kind != "string":
                raise Red("CREATE TABLE COMMENT without a string")
            continue
        else:
            token = cursor.take()
            raise Red(f"CREATE TABLE option {token.value} is not admitted (ADR-1099: ENGINE=InnoDB, CHARSET, COLLATE, COMMENT)")
        cursor.punct("=")
        cursor.name("character set or collation")


# The PostgreSQL access methods class B admits (yaadgaar 1164): core btree, hash, gin and gist, ParadeDB/pg_textsearch
# bm25 and pgvector hnsw. Any other method is red: a method is extension code the index build runs.
INDEX_METHODS = ("BTREE", "HASH", "GIN", "GIST", "BM25", "HNSW")


# PostgreSQL 17's reserved key words, both categories (`kwlist.h`: RESERVED_KEYWORD and TYPE_FUNC_NAME_KEYWORD).
# Unquoted, none is a name to PostgreSQL: `CREATE INDEX CONCURRENTLY ON t USING btree (a)` reads CONCURRENTLY as the
# option, and `USING btree (current_user)` is an expression, the SQL-value function, never a column. A double-quoted
# name is an identifier. The check covers the PostgreSQL `USING` form, and the MariaDB form without USING on a
# `POSTGRES_MODULES` module (yaadgaar 1527); on a MariaDB module the MariaDB form is not checked.
PG_RESERVED = frozenset(
    "ALL ANALYSE ANALYZE AND ANY ARRAY AS ASC ASYMMETRIC BOTH CASE CAST CHECK COLLATE COLUMN CONSTRAINT CREATE "
    "CURRENT_CATALOG CURRENT_DATE CURRENT_ROLE CURRENT_TIME CURRENT_TIMESTAMP CURRENT_USER DEFAULT DEFERRABLE DESC "
    "DISTINCT DO ELSE END EXCEPT FALSE FETCH FOR FOREIGN FROM GRANT GROUP HAVING IN INITIALLY INTERSECT INTO LATERAL "
    "LEADING LIMIT LOCALTIME LOCALTIMESTAMP NOT NULL OFFSET ON ONLY OR ORDER PLACING PRIMARY REFERENCES RETURNING "
    "SELECT SESSION_USER SOME SYMMETRIC SYSTEM_USER TABLE THEN TO TRAILING TRUE UNION UNIQUE USER USING VARIADIC WHEN "
    "WHERE WINDOW WITH "
    "AUTHORIZATION BINARY COLLATION CONCURRENTLY CROSS CURRENT_SCHEMA FREEZE FULL ILIKE INNER IS ISNULL JOIN LEFT "
    "LIKE NATURAL NOTNULL OUTER OVERLAPS RIGHT SIMILAR TABLESAMPLE VERBOSE".split()
)


# yaadgaar 1527 (review of argocd#425): why COLLATE is red on a PostgreSQL module, in classes A and C.
COLLATE_WHY = (
    "E4 does not read a collation name against the server's catalog: a MariaDB name such as utf8mb4_bin fails at "
    "apply, and C folds to c unquoted"
)


def _not_reserved(token: Token | None, what: str, form: str = "PostgreSQL form") -> None:
    """Red when `token` is an unquoted PostgreSQL reserved word used as a `what` name."""
    if token is not None and token.kind == "word" and token.value in PG_RESERVED:
        where = "in the PostgreSQL form" if form == "PostgreSQL form" else "on a PostgreSQL module"
        raise Red(f"{token.value} is a PostgreSQL reserved word, not usable as the {what} name {where}")


def _create_index(cursor: Cursor, module: str) -> str:
    cursor.accept("IF", "NOT", "EXISTS")
    index = cursor.peek()
    cursor.name("index")
    cursor.expect("ON", why="unparseable: CREATE INDEX without ON")
    table = cursor.peek()
    cursor.name("table")
    if cursor.accept("USING"):
        if module not in POSTGRES_MODULES:
            raise Red(
                f"the PostgreSQL index form (ON t USING <method> (…)) is not admitted for {module}, which is not on "
                f"PostgreSQL (POSTGRES_MODULES: {', '.join(sorted(POSTGRES_MODULES))})"
            )
        _not_reserved(index, "index")
        _not_reserved(table, "table")
        return _postgres_index(cursor)
    postgres = module in POSTGRES_MODULES
    if postgres:
        # yaadgaar 1527: PostgreSQL reads this form too (btree by default), so hold its names to PostgreSQL's words.
        _not_reserved(index, "index", form="index")
        _not_reserved(table, "table", form="index")
    for part in _split_commas(cursor.group()):
        column = Cursor(part)
        if postgres:
            _not_reserved(column.peek(), "column", form="index")
        column.name("column")
        if column.peek() == Token("punct", "("):
            if postgres:
                raise Red("a column prefix key part is not admitted on a PostgreSQL module (MariaDB only; PostgreSQL reads an expression)")
            prefix = column.group()
            if len(prefix) != 1 or prefix[0].kind != "number":
                raise Red("an index key part other than a column or a column prefix is not admitted")
        column.accept("ASC") or column.accept("DESC")
        if not column.done():
            raise Red("an index key part other than a column or a column prefix is not admitted")
    if postgres and not cursor.done():
        option = cursor.peek()
        shown_option = f"USING {cursor.peek(1).value}" if option.is_word("USING") and cursor.peek(1) is not None else option.value
        raise Red(f"index option {shown_option} after the key parts is not admitted on a PostgreSQL module (MariaDB only)")
    while not cursor.done():
        if cursor.accept("USING"):
            if not (cursor.accept("BTREE") or cursor.accept("HASH")):
                raise Red("unparseable: USING without BTREE or HASH")
        elif cursor.accept("COMMENT"):
            if not _single_quoted(cursor.take()):
                raise Red("unparseable: COMMENT without a single-quoted string (a double-quoted one is an identifier under ANSI_QUOTES)")
        else:
            raise Red(f"index option {cursor.take().value} is not admitted")
    return "B"


# The operator classes the hnsw form admits (yaadgaar 1172): pgvector's cosine opclass for `vector`, the one ADR-1832
# builds. l2, ip and the halfvec / bit / sparsevec variants stay red until a plan needs one.
HNSW_OPCLASSES = ("VECTOR_COSINE_OPS",)
# pgvector `src/hnsw.h`: HNSW_MIN_M / HNSW_MAX_M and HNSW_MIN_EF_CONSTRUCTION / HNSW_MAX_EF_CONSTRUCTION.
HNSW_PARAMETERS = {"m": (2, 100), "ef_construction": (4, 1000)}
# pgvector `src/hnsw.h` HNSW_DEFAULT_M / HNSW_DEFAULT_EF_CONSTRUCTION. `src/hnswbuild.c` refuses a build whose
# ef_construction is under 2 * m, each side its default when the WITH clause leaves it out (review of argocd#424).
HNSW_DEFAULTS = {"m": 16, "ef_construction": 64}

# The modules whose store is PostgreSQL (CloudNativePG `Cluster`, ADR-1638): only these may use the PostgreSQL index
# form (yaadgaar 1356). Every other -db module runs MariaDB, which refuses `ON t USING <method> (…)` at apply. A new
# PostgreSQL module needs an entry here, in its own hook-surface PR, before its first such migration auto-pins.
POSTGRES_MODULES = frozenset({"memory-db", "wiki-db"})

# yaadgaar 1356: each access method's storage parameters, each once, each value typed and bounded. `BOOLEAN` is an
# unquoted ON, OFF, TRUE or FALSE; a `(low, high)` pair an unsigned integer in range (at most 9 digits,
# `_unsigned_integer`); `TEXT_CONFIG` a single-quoted unqualified configuration name. Any other key is red.
BOOLEAN, TEXT_CONFIG = "boolean", "text_config"
TEXT_CONFIG_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}", re.ASCII)
# yaadgaar 1527: PostgreSQL 17's built-in text search configurations (`pg_ts_config` after initdb), lowercase as
# stored. Any other name, a custom or a mis-cased one included, fails at apply or depends on objects E4 cannot see.
TEXT_CONFIGS = frozenset(
    "arabic armenian basque catalan danish dutch english finnish french german greek hindi hungarian indonesian "
    "irish italian lithuanian nepali norwegian portuguese romanian russian serbian simple spanish swedish tamil "
    "turkish yiddish".split()
)
INDEX_PARAMETERS: dict[str, dict[str, object]] = {
    # PostgreSQL 17 `reloptions.c`: fillfactor 10..100 for btree, hash and gist; deduplicate_items and fastupdate are
    # booleans; gin_pending_list_limit is 64 kB up (the 9-digit cap bounds it far below MAX_KILOBYTES).
    "BTREE": {"fillfactor": (10, 100), "deduplicate_items": BOOLEAN},
    "HASH": {"fillfactor": (10, 100)},
    "GIST": {"fillfactor": (10, 100)},
    "GIN": {"fastupdate": BOOLEAN, "gin_pending_list_limit": (64, 2147483647)},
    "HNSW": dict(HNSW_PARAMETERS),
    # pg_textsearch: `text_config` only, the one key memory-db uses (migration 3). Its other tuning keys stay red.
    "BM25": {"text_config": TEXT_CONFIG},
}


def _storage_parameters(cursor: Cursor, method: Token) -> None:
    """`WITH (name = value, …)` after the key parts, held to `INDEX_PARAMETERS[method]` (yaadgaar 1356)."""
    if not cursor.accept("WITH"):
        return
    label, allowed = method.value.lower(), INDEX_PARAMETERS[method.value]
    seen: set[str] = set()
    values: dict[str, int] = {}
    for part in _split_commas(cursor.group()):
        parameter = Cursor(part)
        key = parameter.peek()
        if key is None or key.kind != "word" or key.value.lower() not in allowed:
            shown_key = "none" if key is None else key.raw or key.value
            raise Red(f"{label} storage parameter {shown_key} is not admitted (only {', '.join(allowed)})")
        name = parameter.name("storage parameter").lower()
        if name in seen:
            raise Red(f"{label} storage parameter {name} given twice")
        seen.add(name)
        if not parameter.punct("="):
            raise Red(f"{label} storage parameter {name} without = <value>")
        rule, value = allowed[name], parameter.peek()
        if rule == BOOLEAN:
            if value is None or not value.is_word("ON", "OFF", "TRUE", "FALSE"):
                raise Red(f"{label} storage parameter {name} takes an unquoted on, off, true or false")
        elif rule == TEXT_CONFIG:
            if not _single_quoted(value) or not TEXT_CONFIG_NAME.fullmatch(value.value):
                raise Red(f"{label} storage parameter {name} takes a single-quoted unqualified configuration name")
            if value.value not in TEXT_CONFIGS:
                raise Red(f"{label} storage parameter {name} {shown(value.value)} is not a PostgreSQL built-in configuration (TEXT_CONFIGS)")
        else:
            low, high = rule
            number = _unsigned_integer(value)
            if number is None or not low <= number <= high:
                raise Red(f"{label} storage parameter {name} takes an unsigned integer from {low} to {high}")
            values[name] = number
        parameter.take()
        if not parameter.done():
            raise Red(f"{label} storage parameter {name} takes one value")
    if method.is_word("HNSW"):
        m, ef = ({**HNSW_DEFAULTS, **values}[key] for key in ("m", "ef_construction"))
        if ef < 2 * m:
            raise Red(f"hnsw storage parameter ef_construction {ef} is under 2 * m ({m}); pgvector refuses the build")


def _unsigned_integer(token: Token | None) -> int | None:
    """The value of a bare digit-only number token (no sign, no decimal point) of at most 9 digits; else None. The
    cap keeps int() under Python's 4300-digit limit, whose ValueError is no Red (argocd#384 review, F1); every bound
    read here is far below 10**9, so a longer token, leading zeros included, is red."""
    if token is None or token.kind != "number" or not token.value.isdigit() or len(token.value) > 9:
        return None
    return int(token.value)


def _has_opclass(part: list[Token]) -> bool:
    """A key part `column <word>` whose second token is a word that is not ASC or DESC: an operator class to read."""
    return (
        len(part) >= 2
        and part[0].kind in ("word", "ident")
        and part[1].kind in ("word", "ident", "string")
        and not part[1].is_word("ASC", "DESC")
    )


def _hnsw_opclass_index(cursor: Cursor, key_parts: list[list[Token]], method: Token) -> str:
    """`USING hnsw (column <opclass>) [WITH (m = <int>, ef_construction = <int>)]` (yaadgaar 1172): one key part, an
    allowlisted unquoted opclass, the WITH keys only m and ef_construction, unsigned integers inside pgvector's
    bounds."""
    if not method.is_word("HNSW"):
        raise Red(f"an operator class is admitted only with USING hnsw, not {method.value.lower()}")
    if len(key_parts) != 1:
        raise Red("an hnsw index with an operator class takes one key part")
    column = Cursor(key_parts[0])
    _not_reserved(column.peek(), "column")
    column.name("column")
    opclass = column.take()
    if opclass.kind != "word" or opclass.value not in HNSW_OPCLASSES:
        shown_opclass = opclass.raw or opclass.value
        raise Red(f"operator class {shown_opclass} is not admitted (only an unquoted {', '.join(o.lower() for o in HNSW_OPCLASSES)})")
    if not column.done():
        raise Red("an operator class takes nothing after it in the PostgreSQL form (no qualifier, parameters, ASC or DESC)")
    cursor.extensions.add("vector")
    _storage_parameters(cursor, method)
    if not cursor.done():
        raise Red(f"index option {cursor.take().value} is not admitted in the PostgreSQL form (only WITH (name = value, …))")
    return "B"


def _postgres_index(cursor: Cursor) -> str:
    """The PostgreSQL form after `ON t USING`: `<method> (column [ASC|DESC], …) [WITH (name = literal, …)]` and
    nothing else. No expression, operator class, prefix, INCLUDE, WHERE or TABLESPACE (yaadgaar 1164)."""
    method = cursor.peek()
    if method is None or method.kind != "word" or method.value not in INDEX_METHODS:
        shown_method = "none" if method is None or method.kind == "punct" else method.value
        raise Red(f"index access method {shown_method} is not admitted (ADR-1099 class B: {', '.join(m.lower() for m in INDEX_METHODS)})")
    cursor.take()
    key_parts = _split_commas(cursor.group())
    if any(_has_opclass(part) for part in key_parts):
        return _hnsw_opclass_index(cursor, key_parts, method)
    if method.is_word("HNSW"):
        # Review of argocd#424: pgvector defines no default hnsw operator class, so this fails at apply.
        raise Red("an hnsw index needs an operator class (pgvector has no default one for hnsw)")
    for part in key_parts:
        column = Cursor(part)
        _not_reserved(column.peek(), "column")
        column.name("column")
        column.accept("ASC") or column.accept("DESC")
        if not column.done():
            raise Red("an index key part other than a column is not admitted in the PostgreSQL form (no expression or operator class)")
    _storage_parameters(cursor, method)
    if not cursor.done():
        raise Red(f"index option {cursor.take().value} is not admitted in the PostgreSQL form (only WITH (name = value, …))")
    return "B"


COLUMN_ATTRIBUTES = ("UNSIGNED", "SIGNED", "ZEROFILL")
# yaadgaar 1527: the COLUMN_TYPES PostgreSQL 17 also reads as the same type. The rest (TINYINT, MEDIUMINT, DOUBLE
# without PRECISION, BINARY, VARBINARY, the TEXT and BLOB sizes, DATETIME, YEAR, ENUM, SET) fail at apply there.
POSTGRES_COLUMN_TYPES = frozenset(
    "SMALLINT INT INTEGER BIGINT DECIMAL DEC NUMERIC FLOAT REAL BIT BOOL BOOLEAN CHAR VARCHAR TEXT JSON DATE TIMESTAMP TIME".split()
)
# yaadgaar 1527: words a PostgreSQL CREATE TABLE column list never needs, each MariaDB-only as a type or attribute.
# Unquoted anywhere in the list on a POSTGRES_MODULES module, each is red (a column so named is red too: fail closed).
MARIADB_ONLY_WORDS = frozenset(
    "AUTO_INCREMENT UNSIGNED ZEROFILL TINYINT MEDIUMINT TINYTEXT MEDIUMTEXT LONGTEXT TINYBLOB MEDIUMBLOB LONGBLOB "
    "DATETIME SIGNED".split()
)
# Review of argocd#425: the type arguments PostgreSQL 17 takes, per type, as (low, high) per argument; a type not
# listed takes none (MariaDB's display width INT(11), TEXT(100), BOOLEAN(1) are syntax errors there).
POSTGRES_TYPE_ARGUMENTS: dict[str, tuple[tuple[int, int], ...]] = {
    "CHAR": ((1, 10485760),),
    "VARCHAR": ((1, 10485760),),
    "BIT": ((1, 83886080),),
    "FLOAT": ((1, 53),),
    "DECIMAL": ((1, 1000), (0, 1000)),
    "DEC": ((1, 1000), (0, 1000)),
    "NUMERIC": ((1, 1000), (0, 1000)),
    "TIME": ((0, 6),),
    "TIMESTAMP": ((0, 6),),
}


def _postgres_type_arguments(kind: str, arguments: list[list[Token]], label: str) -> None:
    """Red unless each of `kind`'s type arguments is one unsigned integer inside `POSTGRES_TYPE_ARGUMENTS[kind]`."""
    bounds = POSTGRES_TYPE_ARGUMENTS.get(kind, ())
    values = [_unsigned_integer(argument[0]) if len(argument) == 1 else None for argument in arguments]
    if not 1 <= len(values) <= len(bounds) or any(v is None or not lo <= v <= hi for v, (lo, hi) in zip(values, bounds)):
        raise Red(f"{label}: a type argument PostgreSQL refuses for {kind} is not admitted on a PostgreSQL module")
# A positive list: an alias such as SERIAL (BIGINT UNSIGNED NOT NULL AUTO_INCREMENT UNIQUE) is not a plain type.
COLUMN_TYPES = frozenset(
    "TINYINT SMALLINT MEDIUMINT INT INTEGER BIGINT DECIMAL DEC NUMERIC FLOAT DOUBLE REAL BIT BOOL BOOLEAN "
    "CHAR VARCHAR BINARY VARBINARY TINYTEXT TEXT MEDIUMTEXT LONGTEXT TINYBLOB BLOB MEDIUMBLOB LONGBLOB JSON "
    "DATE DATETIME TIMESTAMP TIME YEAR ENUM SET".split()
)


# pgvector's HNSW limit for `vector` (`src/hnsw.h` HNSW_MAX_DIM): a wider column could never take the hnsw index class B
# admits. ADR-1875 fixes memory-db's width at 384 (yaadgaar 1172).
VECTOR_MAX_DIMENSIONS = 2000


def _vector_dimensions(cursor: Cursor, column: str) -> None:
    """`VECTOR(n)`: exactly one unsigned integer n, 1 ≤ n ≤ VECTOR_MAX_DIMENSIONS. A bare VECTOR is red."""
    why = f"column {column}: VECTOR needs one dimension, an unsigned integer from 1 to {VECTOR_MAX_DIMENSIONS}"
    if cursor.peek() != Token("punct", "("):
        raise Red(why)
    argument = cursor.group()
    value = _unsigned_integer(argument[0]) if len(argument) == 1 else None
    if value is None or not 1 <= value <= VECTOR_MAX_DIMENSIONS:
        raise Red(why)


def _add_column(spec: list[Token], extensions: set[str], module: str) -> None:
    cursor = Cursor(spec)
    if not cursor.accept("ADD", "COLUMN"):
        head = " ".join(t.value for t in spec[: 2 if spec and spec[0].is_word("ADD") else 1]) or "an empty clause"
        raise Red(f"ALTER TABLE clause {head} is not ADD COLUMN")
    cursor.accept("IF", "NOT", "EXISTS")
    if cursor.peek() == Token("punct", "("):
        raise Red("ADD COLUMN (…) is not admitted; one column per ADD COLUMN")
    postgres = module in POSTGRES_MODULES
    if postgres:
        _not_reserved(cursor.peek(), "column", form="module")
    column = cursor.name("column")
    kind = cursor.take()
    if postgres and kind.kind == "word" and kind.value in COLUMN_TYPES - POSTGRES_COLUMN_TYPES:
        raise Red(f"column {column}: type {kind.value} is not admitted on a PostgreSQL module (MariaDB only; PostgreSQL refuses it)")
    if kind.is_word("VECTOR"):
        _vector_dimensions(cursor, column)
        extensions.add("vector")
    elif kind.kind != "word" or kind.value not in COLUMN_TYPES:
        raise Red(f"column {column}: type {kind.value} is not an admitted column type")
    elif cursor.peek() == Token("punct", "("):
        arguments = _split_commas(cursor.group())
        for argument in arguments:
            if len(argument) != 1 or argument[0].kind not in ("number", "string"):
                raise Red(f"column {column}: a type argument that is not a literal is not admitted")
        if postgres:
            _postgres_type_arguments(kind.value, arguments, f"column {column}")
    not_null = explicit_null = has_default = False
    seen: set[str] = set()

    def once(attribute: str) -> None:
        if attribute in seen:
            raise Red(f"column {column}: {attribute} given twice")
        seen.add(attribute)

    while not cursor.done():
        mariadb_only = _mariadb_only_attribute(cursor) if postgres else None
        # A VECTOR column's CHARACTER SET and COLLATE keep their own reasons below (yaadgaar 1356); red either way.
        if mariadb_only and not (mariadb_only in ("CHARACTER SET", "COLLATE") and kind.is_word("VECTOR")):
            why = COLLATE_WHY if mariadb_only == "COLLATE" else "MariaDB only; PostgreSQL refuses it"
            raise Red(f"column {column}: {mariadb_only} is not admitted on a PostgreSQL module ({why})")
        if cursor.accept("NOT", "NULL"):
            once("NULL / NOT NULL")
            not_null = True
        elif cursor.accept("NULL"):
            once("NULL / NOT NULL")
            explicit_null = True
        elif cursor.accept("DEFAULT"):
            once("DEFAULT")
            if cursor.peek() is not None and cursor.peek().is_word("NULL"):
                cursor.at += 1
            elif kind.is_word("VECTOR"):
                # yaadgaar 1356: PostgreSQL refuses a non-vector literal default on a vector column at apply.
                raise Red(f"column {column}: a VECTOR column takes no DEFAULT but DEFAULT NULL")
            elif _literal(cursor):
                has_default = True
            else:
                raise Red(f"column {column}: NOT NULL needs DEFAULT <literal>; a non-literal DEFAULT is not admitted")
        elif cursor.accept("CHARACTER", "SET") or cursor.accept("CHARSET"):
            once("CHARACTER SET")
            if kind.is_word("VECTOR"):
                raise Red(f"column {column}: CHARACTER SET is not admitted on a VECTOR column (not a text type)")
            cursor.name("character set")
        elif cursor.accept("COLLATE"):
            once("COLLATE")
            if kind.is_word("VECTOR"):
                raise Red(f"column {column}: COLLATE is not admitted on a VECTOR column (not a collatable type)")
            cursor.name("collation")
        elif cursor.accept("COMMENT"):
            once("COMMENT")
            if not _single_quoted(cursor.take()):
                raise Red(f"column {column}: COMMENT without a single-quoted string (a double-quoted one is an identifier under ANSI_QUOTES)")
        elif cursor.accept("AFTER"):
            once("AFTER / FIRST")
            cursor.name("column")
        elif cursor.accept("FIRST"):
            once("AFTER / FIRST")
        elif word := next((w for w in COLUMN_ATTRIBUTES if cursor.accept(w)), None):
            once(word)
        else:
            raise Red(f"column {column}: {cursor.take().value} is not admitted in ADD COLUMN")
    if not_null and not has_default:
        raise Red(f"column {column}: NOT NULL without DEFAULT <literal> is not admitted")
    # Without explicit_defaults_for_timestamp a bare TIMESTAMP becomes NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE
    # CURRENT_TIMESTAMP, which rewrites every existing row; say NULL or give a literal DEFAULT.
    if kind.value == "TIMESTAMP" and not (explicit_null or has_default):
        raise Red(f"column {column}: TIMESTAMP needs an explicit NULL or a literal DEFAULT")


def _mariadb_only_attribute(cursor: Cursor) -> str | None:
    """The ADD COLUMN attribute at the cursor that only MariaDB reads (yaadgaar 1527), consuming nothing; else None."""
    token, nxt = cursor.peek(), cursor.peek(1)
    if token is not None and token.is_word("CHARACTER") and nxt is not None and nxt.is_word("SET"):
        return "CHARACTER SET"
    if token is not None and token.is_word("CHARSET"):
        return "CHARACTER SET"
    if token is not None and token.is_word("COMMENT", "AFTER", "FIRST", *COLUMN_ATTRIBUTES):
        return token.value
    if token is not None and token.is_word("COLLATE"):
        # COLLATE_WHY: the name is not checked against the server, and a double-quoted one is no name here.
        return "COLLATE"
    return None


def _alter_table(cursor: Cursor, module: str) -> str:
    if module in POSTGRES_MODULES:
        _not_reserved(cursor.peek(), "table", form="module")
    cursor.name("table")
    for spec in _split_commas(cursor.items[cursor.at :]):
        _add_column(spec, cursor.extensions, module)
    cursor.at = len(cursor.items)
    return "C"


def _insert_value(cursor: Cursor) -> bool:
    """One class D value: a number, a SINGLE-quoted ASCII string, NULL, TRUE or FALSE. A double-quoted text is an
    identifier under ANSI_QUOTES, so it is no literal here; non-ASCII inside a string is red too (ADR-1099: ASCII)."""
    token = cursor.peek()
    if token is not None and token.kind == "string" and not token.value.isascii():
        return False
    return _literal(cursor)


def _insert(cursor: Cursor, module: str, allowlist: Sequence[SeedEntry], allowlist_problem: str | None) -> SeedEntry:
    """Class D: `INSERT [IGNORE] INTO t (cols) VALUES (literals)[, (literals)…]`, its table on the allowlist for
    `module` (exact name: MariaDB table names are case-sensitive on Linux) with the INSERT's columns EXACTLY the
    entry's, no fewer and no more (ADR-1102; column names compare case-insensitively, as MariaDB's do). Returns the
    first matching entry."""
    if cursor.accept("IGNORE") and module in POSTGRES_MODULES:
        raise Red("INSERT IGNORE is not admitted on a PostgreSQL module (MariaDB only; PostgreSQL refuses it)")
    cursor.expect("INTO", why="unparseable: INSERT without INTO")
    token = cursor.peek()
    if module in POSTGRES_MODULES:
        _not_reserved(token, "table", form="module")
    cursor.name("table")
    table = token.raw if token.kind == "word" else token.value
    columns: list[str] = []
    for part in _split_commas(cursor.group()):
        if len(part) != 1 or part[0].kind not in ("word", "ident"):
            raise Red("an INSERT column list that is not plain column names is not admitted")
        if module in POSTGRES_MODULES:
            _not_reserved(part[0], "column", form="module")
        # BEFORE any case fold: Python lowercases U+212A KELVIN SIGN to ASCII `k` (argocd#216 security review).
        if not part[0].value.isascii():
            raise Red(f"INSERT column {part[0].value} is not an ASCII name")
        column = part[0].value.lower()
        if column in columns:
            raise Red(f"INSERT column {column} given twice")
        columns.append(column)
    cursor.expect("VALUES", why="an INSERT that is not VALUES (literals) is not admitted (INSERT … SELECT, SET)")
    while True:
        row = _split_commas(cursor.group())
        for value in row:
            item = Cursor(value)
            if not _insert_value(item) or not item.done():
                raise Red("an INSERT value that is not a literal (a single-quoted ASCII string, a number, NULL, TRUE, FALSE) is not admitted")
            if len(value) == 0:
                raise Red("unparseable: an empty INSERT value")
        if len(row) != len(columns):
            raise Red(f"an INSERT row of {len(row)} values for {len(columns)} columns is not admitted")
        if not cursor.punct(","):
            break
    if not cursor.done():
        raise Red(f"INSERT … {cursor.take().value} is not admitted (ON DUPLICATE KEY, RETURNING)")
    if allowlist_problem is not None:
        raise Red(f"seed INSERT into {table} ({', '.join(columns)}) is not admitted: the seed allowlist is unusable ({allowlist_problem})")
    listed = [entry for entry in allowlist if entry.module == module and entry.table == table]
    for entry in listed:
        if set(columns) == {c.lower() for c in entry.columns}:
            return entry
    reason = f"seed INSERT into {table} ({', '.join(columns)}) is not on the seed allowlist for {module}"
    if listed:
        # ADR-1102: an entry admits only its exact column set; name what differs from the first entry for the table.
        wanted = [c.lower() for c in listed[0].columns]
        missing, extra = [c for c in wanted if c not in columns], [c for c in columns if c not in wanted]
        differs = "; ".join(
            part for part in (missing and f"missing {', '.join(missing)}", extra and f"extra {', '.join(extra)}") if part
        )
        reason += f": the {module} entry for {table} lists exactly ({', '.join(listed[0].columns)}); {differs} (ADR-1102)"
    raise Red(reason)


def classify_statement(
    items: list[Token], *, module: str, allowlist: Sequence[SeedEntry], allowlist_problem: str | None = None
) -> str:
    """The class of one statement; raises `Red` with the reason otherwise."""
    return _classify_statement(items, module=module, allowlist=allowlist, allowlist_problem=allowlist_problem)[0]


def _classify_statement(
    items: list[Token], *, module: str, allowlist: Sequence[SeedEntry], allowlist_problem: str | None
) -> tuple[str, SeedEntry | None, tuple[str, ...]]:
    """`(class, the admitting seed entry for class D else None, the extensions it needs)`; raises `Red` otherwise."""
    entry = None
    if not items:
        raise Red("unparseable: an empty statement")
    if not _balanced(items):
        raise Red("unparseable: unbalanced parentheses")
    if module in POSTGRES_MODULES and any(token.kind == "ident" and token.raw.startswith("`") for token in items):
        # yaadgaar 1527: every class. MariaDB quotes a name in backticks; PostgreSQL refuses the character.
        raise Red("a backtick-quoted identifier is not admitted on a PostgreSQL module (MariaDB quoting; PostgreSQL refuses it)")
    cursor = Cursor(items)
    if cursor.accept("CREATE", "TABLE"):
        found = _create_table(cursor, module)
    elif cursor.accept("CREATE", "INDEX"):
        found = _create_index(cursor, module)
    elif cursor.accept("ALTER", "TABLE"):
        found = _alter_table(cursor, module)
    elif cursor.accept("INSERT"):
        entry = _insert(cursor, module, allowlist, allowlist_problem)
        found = "D"
    else:
        raise Red(f"{items[0].value} is not an admitted statement (ADR-1099 classes A-D)")
    if not cursor.done():
        raise Red(f"unparseable: unexpected {cursor.take().value}")
    return found, entry, tuple(sorted(cursor.extensions))


def shown(text: str) -> str:
    """`text` fit for a reason, the PR body and stderr (yaadgaar 511): control characters and line breaks become
    spaces, backticks are escaped, and `::` is broken so no `::error::` workflow command can form. A quoted name or
    literal in a statement is upstream text."""
    return re.sub(r":(?=:)", ": ", re.sub(r"[\x00-\x1f\x7f\u0085\u2028\u2029]", " ", text).replace("`", "\\`"))


def _text(items: list[Token]) -> str:
    return shown(" ".join(t.value for t in items))


def classify(
    expression: str, *, module: str, allowlist: Sequence[SeedEntry], allowlist_problem: str | None = None
) -> MigrationVerdict:
    """The verdict on one added migration, from its Rust `sql:` expression. `allowlist_problem` says why the seed
    allowlist could not be used (malformed); every class D INSERT is then red with that reason, the DDL classes not."""
    sql = rust_literal(expression)
    if sql is None:
        return MigrationVerdict(sql=None, checksum=None, statements=(), statement_class=None, reason=NON_LITERAL)
    checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()

    def red(reason: str, found: tuple[StatementVerdict, ...] = (), *, already_shown: bool = False) -> MigrationVerdict:
        return MigrationVerdict(
            sql=sql, checksum=checksum, statements=found, statement_class=None, reason=reason if already_shown else shown(reason)
        )

    try:
        pieces = statements(sql)
    except Red as error:
        return red(str(error))
    if len(pieces) == 1 and not pieces[0]:
        return red("unparseable: no statement")
    judged, entries, needs = [], [], []
    for piece in pieces:
        try:
            c, entry, needed = _classify_statement(piece, module=module, allowlist=allowlist, allowlist_problem=allowlist_problem)
            judged.append(StatementVerdict(text=_text(piece), statement_class=c, reason=CLASSES[c]))
            entries.append(entry)
            needs.append(needed)
        except Red as error:
            judged.append(StatementVerdict(text=_text(piece), statement_class=None, reason=shown(str(error))))
    found = tuple(judged)
    if len(found) > 1:
        return red(MULTI_STATEMENT, found)
    only = found[0]
    if only.statement_class is None:  # `only.reason` is `shown(str(error))` above: shown once (yaadgaar 512 item 2)
        return red(only.reason, found, already_shown=True)
    return MigrationVerdict(
        sql=sql,
        checksum=checksum,
        statements=found,
        statement_class=only.statement_class,
        reason=None,
        seed_entry=entries[0],
        extensions=needs[0],
    )
