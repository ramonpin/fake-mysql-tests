"""Integration tests against the in-memory simulated MySQL server."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pymysql
import pytest

from app.repository import BoardGameRepository, GamePlaySummary, WinnerPlayRecord
from tests.conftest import MySQLConnectionParams


def _run_with_repo[T](
    params: MySQLConnectionParams,
    fn: Callable[[BoardGameRepository], T],
) -> T:
    """Open a synchronous PyMySQL connection, run `fn(repo)`, and close it cleanly."""
    conn = pymysql.connect(
        host=params.host,
        port=params.port,
        user=params.user,
        password=params.password,
        database=params.database,
    )
    try:
        repo = BoardGameRepository(conn)
        return fn(repo)
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_empty_table_and_driver_init_commands(
    mysql_server: MySQLConnectionParams,
) -> None:
    """Verify CREATE TABLE, SELECT * on an empty table, and SHOW/SET/COMMIT/ROLLBACK commands."""

    def scenario() -> tuple[list[object], list[str]]:
        conn = pymysql.connect(
            host=mysql_server.host,
            port=mysql_server.port,
            user=mysql_server.user,
            password=mysql_server.password,
            database=mysql_server.database,
        )
        try:
            repo = BoardGameRepository(conn)
            repo.create_schema()

            empty_games = repo.list_games()

            with conn.cursor() as cursor:
                cursor.execute("SET SESSION time_zone = '+00:00'")
                cursor.execute("SHOW TABLES")
                tables = sorted(str(row[0]) for row in cursor.fetchall())
                cursor.execute("ROLLBACK")
                cursor.execute("COMMIT")

            return list(empty_games), tables
        finally:
            conn.close()

    games, tables = await asyncio.to_thread(scenario)
    assert games == []
    assert tables == ["games", "play_sessions"]


@pytest.mark.asyncio
async def test_insert_auto_increment_and_filters(
    mysql_server: MySQLConnectionParams,
) -> None:
    """Verify AUTO_INCREMENT inserts and SELECT queries with WHERE filters."""

    def scenario(repo: BoardGameRepository) -> tuple[list[int], list[str], list[str], list[str]]:
        repo.create_schema()

        id_brass = repo.add_game(
            title="Brass: Birmingham",
            publisher="Roxley",
            min_players=2,
            max_players=4,
            play_time_minutes=120,
            rating=8.6,
        )
        id_wingspan = repo.add_game(
            title="Wingspan",
            publisher="Stonemaier",
            min_players=1,
            max_players=5,
            play_time_minutes=70,
            rating=8.1,
        )
        id_scythe = repo.add_game(
            title="Scythe",
            publisher="Stonemaier",
            min_players=1,
            max_players=5,
            play_time_minutes=115,
            rating=8.2,
        )

        by_publisher = [g.title for g in repo.list_games(publisher="Stonemaier")]
        by_rating = [g.title for g in repo.list_games(min_rating=8.2)]
        solo_games = [g.title for g in repo.list_games(players=1)]

        return [id_brass, id_wingspan, id_scythe], by_publisher, by_rating, solo_games

    ids, by_publisher, by_rating, solo_games = await asyncio.to_thread(
        _run_with_repo, mysql_server, scenario
    )

    assert ids == [1, 2, 3]
    assert by_publisher == ["Wingspan", "Scythe"]
    assert by_rating == ["Brass: Birmingham", "Scythe"]
    assert solo_games == ["Wingspan", "Scythe"]


@pytest.mark.asyncio
async def test_joins_group_by_and_aliases(
    mysql_server: MySQLConnectionParams,
) -> None:
    """Verify SELECT queries with INNER JOIN, GROUP BY, HAVING, aggregations, and aliases."""

    def scenario(
        repo: BoardGameRepository,
    ) -> tuple[list[GamePlaySummary], list[WinnerPlayRecord]]:
        repo.create_schema()

        catan_id = repo.add_game(
            title="Catan",
            publisher="Kosmos",
            min_players=3,
            max_players=4,
            play_time_minutes=75,
            rating=7.1,
        )
        azul_id = repo.add_game(
            title="Azul",
            publisher="Plan B",
            min_players=2,
            max_players=4,
            play_time_minutes=45,
            rating=7.8,
        )

        repo.add_play_session(
            game_id=azul_id,
            played_on="2026-10-01",
            player_count=3,
            winner="Ana",
            score=72,
        )
        repo.add_play_session(
            game_id=azul_id,
            played_on="2026-10-05",
            player_count=2,
            winner="Luis",
            score=84,
        )
        repo.add_play_session(
            game_id=catan_id,
            played_on="2026-10-10",
            player_count=4,
            winner="Ana",
            score=10,
        )

        summaries = repo.get_play_summaries(min_plays=1)
        ana_wins = repo.get_plays_by_winner("Ana")
        return summaries, ana_wins

    summaries, ana_wins = await asyncio.to_thread(_run_with_repo, mysql_server, scenario)

    assert summaries == [
        GamePlaySummary(
            game_id=2,
            title="Azul",
            publisher="Plan B",
            total_plays=2,
            avg_score=78.0,
            max_score=84,
        ),
        GamePlaySummary(
            game_id=1,
            title="Catan",
            publisher="Kosmos",
            total_plays=1,
            avg_score=10.0,
            max_score=10,
        ),
    ]
    assert ana_wins == [
        WinnerPlayRecord(
            session_id=1,
            game_title="Azul",
            played_on="2026-10-01",
            player_count=3,
            score=72,
        ),
        WinnerPlayRecord(
            session_id=3,
            game_title="Catan",
            played_on="2026-10-10",
            player_count=4,
            score=10,
        ),
    ]


@pytest.mark.asyncio
async def test_update_and_delete(
    mysql_server: MySQLConnectionParams,
) -> None:
    """Verify UPDATE and DELETE statements against in-memory tables."""

    def scenario(repo: BoardGameRepository) -> tuple[float, list[str], list[GamePlaySummary]]:
        repo.create_schema()

        dune_id = repo.add_game(
            title="Dune: Imperium",
            publisher="Dire Wolf",
            min_players=1,
            max_players=4,
            play_time_minutes=120,
            rating=8.4,
        )
        root_id = repo.add_game(
            title="Root",
            publisher="Leder Games",
            min_players=2,
            max_players=4,
            play_time_minutes=90,
            rating=8.1,
        )
        repo.add_play_session(
            game_id=root_id,
            played_on="2026-11-01",
            player_count=4,
            winner="Marta",
            score=30,
        )

        repo.update_game_rating(dune_id, 8.9)
        updated = repo.get_game(dune_id)
        assert updated is not None

        repo.delete_game(root_id)
        remaining_titles = [g.title for g in repo.list_games()]
        remaining_summaries = repo.get_play_summaries(min_plays=1)

        return updated.rating, remaining_titles, remaining_summaries

    updated_rating, remaining_titles, remaining_summaries = await asyncio.to_thread(
        _run_with_repo, mysql_server, scenario
    )

    assert updated_rating == pytest.approx(8.9)
    assert remaining_titles == ["Dune: Imperium"]
    assert remaining_summaries == []


@pytest.mark.asyncio
async def test_shared_state_across_separate_connections(
    mysql_server: MySQLConnectionParams,
) -> None:
    """Verify that separate connections to the same server share in-memory state."""

    def insert_game(repo: BoardGameRepository) -> int:
        repo.create_schema()
        return repo.add_game(
            title="Terraforming Mars",
            publisher="FryxGames",
            min_players=1,
            max_players=5,
            play_time_minutes=120,
            rating=8.4,
        )

    game_id = await asyncio.to_thread(_run_with_repo, mysql_server, insert_game)
    loaded = await asyncio.to_thread(
        _run_with_repo,
        mysql_server,
        lambda repo: repo.get_game(game_id),
    )

    assert loaded is not None
    assert loaded.id == game_id
    assert loaded.title == "Terraforming Mars"
