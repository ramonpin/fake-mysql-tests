# fake-mysql-tests

A Python 3.14 Proof of Concept (PoC) demonstrating how to run integration tests
with `pytest` against an **in-memory simulated MySQL server**—without Docker or
external database binaries—using
[`mysql-mimic`](https://github.com/kelsin/mysql-mimic),
[`sqlglot`](https://github.com/tobymao/sqlglot), and
[`PyMySQL`](https://github.com/PyMySQL/PyMySQL).

## Why?

Spinning up real MySQL containers in CI or local development can be slow and
heavy. By combining `mysql-mimic` (MySQL wire protocol server in pure Python)
with `sqlglot.executor` (in-memory SQL query engine), you can test real SQL
queries through a standard MySQL driver in milliseconds.

## Requirements

- Python 3.14+
- [`uv`](https://docs.astral.sh/uv/)

## Installation

```bash
uv sync
```

## Running the tests

```bash
uv run pytest
```

You can also use the included `justfile` to run all checks (linting and
formatting with `ruff`, type checking with `ty`, and tests with `pytest`):

```bash
just check
```

## Project structure

- `src/app/repository.py`: Example board game inventory and play-session
  repository executing real SQL queries (`CREATE TABLE`, `INSERT`, `SELECT` with
  `WHERE` filters, `INNER JOIN`, `GROUP BY`, `HAVING`, aliases, `UPDATE`, and
  `DELETE`) over `PyMySQL`.
- `tests/mock_mysql.py`: `InMemoryMySQLSession(Session)` backed by an in-memory
  table store and `sqlglot.executor.execute`, supporting DDL/DML,
  `AUTO_INCREMENT`, empty-table `SELECT *`, and standard driver commands (`SET`,
  `SHOW`, `COMMIT`, `ROLLBACK`, `USE`).
- `tests/conftest.py`: Async `mysql_server` pytest fixture that starts
  `MysqlServer` on a random free port (`127.0.0.1:0`) with isolated state per
  test and shuts it down cleanly.
- `tests/test_repository.py`: `pytest-asyncio` integration test suite invoking
  synchronous `PyMySQL` calls via `asyncio.to_thread`.
