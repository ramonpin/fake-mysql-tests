"""In-memory MySQL mock server backed by mysql-mimic and sqlglot."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mysql_mimic import Session
from mysql_mimic.errors import ErrorCode, MysqlError
from mysql_mimic.results import AllowedResult
from sqlglot import expressions as exp
from sqlglot.executor import execute

DEFAULT_DATABASE = "test_db"
_ROW_INDEX_COL = "__row_idx__"


@dataclass
class TableState:
    """In-memory state for a single table: schema, rows, and AUTO_INCREMENT sequence."""

    name: str
    columns: dict[str, str]
    rows: list[dict[str, Any]] = field(default_factory=list)
    auto_increment_col: str | None = None
    next_auto_increment: int = 1


class InMemoryDatabaseStore:
    """In-memory store shared across client sessions within the same MysqlServer instance."""

    def __init__(self, initial_database: str = DEFAULT_DATABASE) -> None:
        self._databases: dict[str, dict[str, TableState]] = {
            initial_database.lower(): {},
        }

    def ensure_database(self, database: str) -> dict[str, TableState]:
        """Return the table mapping for a database, creating it if needed."""
        key = database.lower()
        return self._databases.setdefault(key, {})

    def get_table(self, database: str, table_name: str) -> TableState:
        """Return the requested table or raise a MySQL error if it does not exist."""
        db_tables = self.ensure_database(database)
        table = db_tables.get(table_name.lower())
        if table is None:
            raise MysqlError(
                f"Table '{database}.{table_name}' doesn't exist",
                code=ErrorCode.UNKNOWN_ERROR,
            )
        return table

    def create_table(
        self,
        database: str,
        table_name: str,
        columns: dict[str, str],
        *,
        auto_increment_col: str | None = None,
        if_not_exists: bool = False,
    ) -> None:
        """Register a new table in memory."""
        db_tables = self.ensure_database(database)
        key = table_name.lower()
        if key in db_tables:
            if if_not_exists:
                return
            raise MysqlError(
                f"Table '{table_name}' already exists",
                code=ErrorCode.UNKNOWN_ERROR,
            )
        db_tables[key] = TableState(
            name=key,
            columns=columns,
            auto_increment_col=auto_increment_col,
        )

    def drop_table(self, database: str, table_name: str, *, if_exists: bool = False) -> None:
        """Drop a table from memory."""
        db_tables = self.ensure_database(database)
        key = table_name.lower()
        if key not in db_tables:
            if if_exists:
                return
            raise MysqlError(
                f"Unknown table '{database}.{table_name}'",
                code=ErrorCode.UNKNOWN_ERROR,
            )
        del db_tables[key]

    def drop_database(self, database: str, *, if_exists: bool = False) -> None:
        """Drop a database from memory."""
        key = database.lower()
        if key not in self._databases:
            if if_exists:
                return
            raise MysqlError(
                f"Can't drop database '{database}'; database doesn't exist",
                code=ErrorCode.UNKNOWN_ERROR,
            )
        del self._databases[key]

    def info_schema(self) -> dict[str, dict[str, dict[str, str]]]:
        """Return the full per-database schema used by SHOW and INFORMATION_SCHEMA."""
        return {
            db_name: {table.name: dict(table.columns) for table in tables.values()}
            for db_name, tables in self._databases.items()
        }

    def tables_for_database(self, database: str) -> dict[str, list[dict[str, Any]]]:
        """Return table rows in the format expected by sqlglot.executor."""
        db_tables = self.ensure_database(database)
        return {table.name: list(table.rows) for table in db_tables.values()}

    def schema_for_database(self, database: str) -> dict[str, dict[str, str]]:
        """Return table column schemas for the active database for sqlglot."""
        db_tables = self.ensure_database(database)
        return {table.name: dict(table.columns) for table in db_tables.values()}


class InMemoryMySQLSession(Session):
    """mysql-mimic Session backed by in-memory tables and sqlglot.executor."""

    def __init__(
        self,
        store: InMemoryDatabaseStore | None = None,
        default_database: str = DEFAULT_DATABASE,
    ) -> None:
        super().__init__()
        self._store = store or InMemoryDatabaseStore(initial_database=default_database)
        self._default_database = default_database.lower()
        self.database = self._default_database

    @property
    def active_database(self) -> str:
        """Name of the currently selected database for this session."""
        return (self.database or self._default_database).lower()

    async def use(self, database: str) -> None:
        """Switch the active database and ensure it exists in the store."""
        self._store.ensure_database(database)
        await super().use(database.lower())

    async def schema(self) -> dict[str, dict[str, dict[str, str]]]:
        """Expose the in-memory schema for SHOW commands and INFORMATION_SCHEMA queries."""
        return self._store.info_schema()

    async def query(
        self,
        expression: exp.Expression,
        sql: str,
        attrs: dict[str, str],
    ) -> AllowedResult:
        """Intercept DDL/DML statements and delegate SELECT queries to sqlglot.executor."""
        if isinstance(expression, exp.Create):
            self._handle_create(expression)
            return [], []
        if isinstance(expression, exp.Drop):
            self._handle_drop(expression)
            return [], []
        if isinstance(expression, exp.Insert):
            self._handle_insert(expression)
            return [], []
        if isinstance(expression, exp.Update):
            self._handle_update(expression)
            return [], []
        if isinstance(expression, exp.Delete):
            self._handle_delete(expression)
            return [], []
        if isinstance(expression, exp.Query):
            return self._handle_select(expression)

        raise MysqlError(
            f"Unsupported SQL statement: {sql}",
            code=ErrorCode.NOT_SUPPORTED_YET,
        )

    def _resolve_db_and_table(self, table_expr: exp.Table) -> tuple[str, str]:
        db_name = (table_expr.db or self.active_database).lower()
        table_name = table_expr.name.lower()
        return db_name, table_name

    def _handle_create(self, expression: exp.Create) -> None:
        kind = (expression.args.get("kind") or "").upper()
        if_not_exists = bool(expression.args.get("exists"))

        if kind in {"DATABASE", "SCHEMA"}:
            target = expression.this
            db_name = target.name if isinstance(target, exp.Expression) else str(target)
            self._store.ensure_database(db_name)
            return

        if kind != "TABLE":
            raise MysqlError(
                f"Unsupported CREATE kind: {kind}",
                code=ErrorCode.NOT_SUPPORTED_YET,
            )

        schema_expr = expression.this
        if not isinstance(schema_expr, exp.Schema) or not isinstance(schema_expr.this, exp.Table):
            raise MysqlError("Invalid CREATE TABLE definition", code=ErrorCode.PARSE_ERROR)

        db_name, table_name = self._resolve_db_and_table(schema_expr.this)
        columns, auto_increment_col = self._parse_column_definitions(schema_expr)

        self._store.create_table(
            db_name,
            table_name,
            columns,
            auto_increment_col=auto_increment_col,
            if_not_exists=if_not_exists,
        )

    def _parse_column_definitions(
        self,
        schema_expr: exp.Schema,
    ) -> tuple[dict[str, str], str | None]:
        columns: dict[str, str] = {}
        auto_increment_col: str | None = None

        for col_def in schema_expr.expressions:
            if not isinstance(col_def, exp.ColumnDef):
                continue
            col_name = col_def.name.lower()
            columns[col_name] = self._normalize_column_type(col_def.kind)

            for constraint in col_def.constraints:
                if isinstance(constraint.kind, exp.AutoIncrementColumnConstraint):
                    auto_increment_col = col_name

        return columns, auto_increment_col

    def _handle_drop(self, expression: exp.Drop) -> None:
        kind = (expression.args.get("kind") or "").upper()
        if_exists = bool(expression.args.get("exists"))
        target = expression.this

        if kind in {"DATABASE", "SCHEMA"} and isinstance(target, exp.Expression):
            self._store.drop_database(target.name, if_exists=if_exists)
            return
        if kind == "TABLE" and isinstance(target, exp.Table):
            db_name, table_name = self._resolve_db_and_table(target)
            self._store.drop_table(db_name, table_name, if_exists=if_exists)
            return

        raise MysqlError(
            f"Unsupported DROP kind: {kind}",
            code=ErrorCode.NOT_SUPPORTED_YET,
        )

    def _handle_insert(self, expression: exp.Insert) -> None:
        target = expression.this
        if isinstance(target, exp.Schema) and isinstance(target.this, exp.Table):
            db_name, table_name = self._resolve_db_and_table(target.this)
            explicit_cols = [col.name.lower() for col in target.expressions]
        elif isinstance(target, exp.Table):
            db_name, table_name = self._resolve_db_and_table(target)
            explicit_cols = None
        else:
            raise MysqlError("Invalid INSERT target", code=ErrorCode.PARSE_ERROR)

        table = self._store.get_table(db_name, table_name)
        target_cols = explicit_cols if explicit_cols is not None else list(table.columns.keys())

        values_expr = expression.expression
        if not isinstance(values_expr, exp.Values):
            raise MysqlError(
                "Only INSERT ... VALUES is supported",
                code=ErrorCode.NOT_SUPPORTED_YET,
            )

        for value_tuple in values_expr.expressions:
            row = self._build_insert_row(table, target_cols, value_tuple)
            self._apply_auto_increment(table, row)
            table.rows.append(row)

    def _build_insert_row(
        self,
        table: TableState,
        target_cols: list[str],
        value_tuple: exp.Expression,
    ) -> dict[str, Any]:
        if not isinstance(value_tuple, exp.Tuple):
            raise MysqlError("Invalid VALUES tuple", code=ErrorCode.PARSE_ERROR)
        if len(value_tuple.expressions) != len(target_cols):
            raise MysqlError(
                "Column count doesn't match value count",
                code=ErrorCode.PARSE_ERROR,
            )

        row: dict[str, Any] = {col: None for col in table.columns}
        for col_name, val_expr in zip(target_cols, value_tuple.expressions, strict=True):
            if col_name not in table.columns:
                raise MysqlError(
                    f"Unknown column '{col_name}' in 'field list'",
                    code=ErrorCode.UNKNOWN_ERROR,
                )
            row[col_name] = self._eval_literal(val_expr)
        return row

    @staticmethod
    def _apply_auto_increment(table: TableState, row: dict[str, Any]) -> None:
        auto_col = table.auto_increment_col
        if auto_col is None:
            return
        if row[auto_col] is None:
            row[auto_col] = table.next_auto_increment
            table.next_auto_increment += 1
            return
        assigned = int(row[auto_col])
        row[auto_col] = assigned
        table.next_auto_increment = max(table.next_auto_increment, assigned + 1)

    def _handle_update(self, expression: exp.Update) -> None:
        table_expr = expression.this
        if not isinstance(table_expr, exp.Table):
            raise MysqlError("Invalid UPDATE target", code=ErrorCode.PARSE_ERROR)

        db_name, table_name = self._resolve_db_and_table(table_expr)
        table = self._store.get_table(db_name, table_name)
        matching_indices = self._find_matching_row_indices(
            table=table,
            where=expression.args.get("where"),
            table_alias=table_expr.alias or None,
        )

        assignments = self._parse_update_assignments(expression, table)

        for idx in matching_indices:
            row = table.rows[idx]
            for col_name, value_expr in assignments:
                row[col_name] = self._eval_row_expression(value_expr, row)

    @staticmethod
    def _parse_update_assignments(
        expression: exp.Update,
        table: TableState,
    ) -> list[tuple[str, exp.Expression]]:
        assignments: list[tuple[str, exp.Expression]] = []
        for assignment in expression.expressions:
            if not isinstance(assignment, exp.EQ) or not isinstance(assignment.this, exp.Column):
                raise MysqlError("Invalid SET assignment in UPDATE", code=ErrorCode.PARSE_ERROR)
            col_name = assignment.this.name.lower()
            if col_name not in table.columns:
                raise MysqlError(
                    f"Unknown column '{col_name}' in 'field list'",
                    code=ErrorCode.UNKNOWN_ERROR,
                )
            assignments.append((col_name, assignment.expression))
        return assignments

    def _handle_delete(self, expression: exp.Delete) -> None:
        table_expr = expression.this
        if not isinstance(table_expr, exp.Table):
            raise MysqlError("Invalid DELETE target", code=ErrorCode.PARSE_ERROR)

        db_name, table_name = self._resolve_db_and_table(table_expr)
        table = self._store.get_table(db_name, table_name)
        where = expression.args.get("where")
        if where is None:
            table.rows.clear()
            return

        matching_indices = self._find_matching_row_indices(
            table=table,
            where=where,
            table_alias=table_expr.alias or None,
        )
        table.rows = [row for idx, row in enumerate(table.rows) if idx not in matching_indices]

    def _handle_select(self, expression: exp.Query) -> AllowedResult:
        db_name = self.active_database
        tables = self._store.tables_for_database(db_name)
        schema = self._store.schema_for_database(db_name)
        result = execute(
            expression,
            schema=schema,
            dialect="mysql",
            tables=tables,
        )
        return result.rows, result.columns

    def _find_matching_row_indices(
        self,
        *,
        table: TableState,
        where: exp.Where | None,
        table_alias: str | None,
    ) -> set[int]:
        if not table.rows:
            return set()
        if where is None:
            return set(range(len(table.rows)))

        indexed_rows = [{**row, _ROW_INDEX_COL: idx} for idx, row in enumerate(table.rows)]
        indexed_schema = {
            table.name: {
                **table.columns,
                _ROW_INDEX_COL: "INT",
            }
        }
        table_ref = exp.table_(table.name, alias=table_alias)
        select_expr = exp.select(exp.column(_ROW_INDEX_COL)).from_(table_ref).where(where.this)
        result = execute(
            select_expr,
            schema=indexed_schema,
            dialect="mysql",
            tables={table.name: indexed_rows},
        )
        return {int(row[0]) for row in result.rows}

    @staticmethod
    def _normalize_column_type(kind: exp.DataType | None) -> str:
        if kind is None:
            return "VARCHAR"
        type_name = kind.this.name.upper()
        type_map = {
            "TINYINT": "INT",
            "SMALLINT": "INT",
            "MEDIUMINT": "INT",
            "INT": "INT",
            "BIGINT": "BIGINT",
            "FLOAT": "FLOAT",
            "DOUBLE": "DOUBLE",
            "DECIMAL": "DOUBLE",
            "VARCHAR": "VARCHAR",
            "CHAR": "VARCHAR",
            "TEXT": "VARCHAR",
            "BOOLEAN": "BOOLEAN",
            "DATE": "DATE",
            "DATETIME": "DATETIME",
            "TIMESTAMP": "TIMESTAMP",
        }
        return type_map.get(type_name, "VARCHAR")

    @classmethod
    def _eval_literal(cls, expr: exp.Expression) -> Any:
        if isinstance(expr, exp.Null):
            return None
        if isinstance(expr, exp.Boolean):
            return bool(expr.this)
        if isinstance(expr, exp.Neg):
            inner = cls._eval_literal(expr.this)
            return -inner
        if isinstance(expr, exp.Literal):
            if expr.is_string:
                return expr.this
            raw = expr.this
            return float(raw) if "." in raw else int(raw)
        raise MysqlError(
            f"Unsupported value expression: {expr.sql(dialect='mysql')}",
            code=ErrorCode.NOT_SUPPORTED_YET,
        )

    @classmethod
    def _eval_row_expression(cls, expr: exp.Expression, row: dict[str, Any]) -> Any:
        if isinstance(expr, exp.Column):
            return row.get(expr.name.lower())
        return cls._eval_literal(expr)
