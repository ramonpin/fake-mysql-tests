"""Example repository for managing a board game inventory and play sessions in MySQL."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pymysql
from pymysql.cursors import DictCursor


@dataclass(frozen=True, slots=True)
class BoardGame:
    """Represents a board game stored in the inventory."""

    id: int
    title: str
    publisher: str
    min_players: int
    max_players: int
    play_time_minutes: int
    rating: float


@dataclass(frozen=True, slots=True)
class PlaySession:
    """Represents a recorded play session for a board game."""

    id: int
    game_id: int
    played_on: str
    player_count: int
    winner: str
    score: int


@dataclass(frozen=True, slots=True)
class GamePlaySummary:
    """Aggregated play statistics per board game."""

    game_id: int
    title: str
    publisher: str
    total_plays: int
    avg_score: float
    max_score: int


@dataclass(frozen=True, slots=True)
class WinnerPlayRecord:
    """Details of a play session won by a specific player."""

    session_id: int
    game_title: str
    played_on: str
    player_count: int
    score: int


class BoardGameRepository:
    """PyMySQL-based repository for board games and play session records."""

    def __init__(self, connection: pymysql.Connection) -> None:
        self._conn = connection

    def create_schema(self) -> None:
        """Create the core tables if they do not already exist."""
        with self._conn.cursor() as cursor:
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS games (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    title VARCHAR(120) NOT NULL,
                    publisher VARCHAR(120) NOT NULL,
                    min_players INT NOT NULL,
                    max_players INT NOT NULL,
                    play_time_minutes INT NOT NULL,
                    rating DOUBLE NOT NULL
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS play_sessions (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    game_id INT NOT NULL,
                    played_on VARCHAR(20) NOT NULL,
                    player_count INT NOT NULL,
                    winner VARCHAR(80) NOT NULL,
                    score INT NOT NULL
                )
                """
            )
        self._conn.commit()

    def add_game(
        self,
        *,
        title: str,
        publisher: str,
        min_players: int,
        max_players: int,
        play_time_minutes: int,
        rating: float,
    ) -> int:
        """Insert a board game and return its generated ID."""
        with self._conn.cursor(DictCursor) as cursor:
            cursor.execute(
                """
                INSERT INTO games (
                    title,
                    publisher,
                    min_players,
                    max_players,
                    play_time_minutes,
                    rating
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (title, publisher, min_players, max_players, play_time_minutes, rating),
            )
            cursor.execute("SELECT MAX(id) AS id FROM games")
            row = cursor.fetchone()
        self._conn.commit()
        assert row is not None and row["id"] is not None
        return int(row["id"])

    def add_play_session(
        self,
        *,
        game_id: int,
        played_on: str,
        player_count: int,
        winner: str,
        score: int,
    ) -> int:
        """Record a play session and return its generated ID."""
        with self._conn.cursor(DictCursor) as cursor:
            cursor.execute(
                """
                INSERT INTO play_sessions (
                    game_id,
                    played_on,
                    player_count,
                    winner,
                    score
                )
                VALUES (%s, %s, %s, %s, %s)
                """,
                (game_id, played_on, player_count, winner, score),
            )
            cursor.execute("SELECT MAX(id) AS id FROM play_sessions")
            row = cursor.fetchone()
        self._conn.commit()
        assert row is not None and row["id"] is not None
        return int(row["id"])

    def get_game(self, game_id: int) -> BoardGame | None:
        """Fetch a board game by its ID."""
        with self._conn.cursor(DictCursor) as cursor:
            cursor.execute("SELECT * FROM games WHERE id = %s", (game_id,))
            row = cursor.fetchone()
        if row is None:
            return None
        return self._row_to_game(row)

    def list_games(
        self,
        *,
        publisher: str | None = None,
        min_rating: float | None = None,
        players: int | None = None,
    ) -> list[BoardGame]:
        """List board games with optional WHERE filters."""
        clauses: list[str] = []
        params: list[Any] = []

        if publisher is not None:
            clauses.append("publisher = %s")
            params.append(publisher)
        if min_rating is not None:
            clauses.append("rating >= %s")
            params.append(min_rating)
        if players is not None:
            clauses.append("min_players <= %s AND max_players >= %s")
            params.extend([players, players])

        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM games{where_sql} ORDER BY id ASC"

        with self._conn.cursor(DictCursor) as cursor:
            cursor.execute(sql, tuple(params))
            rows = cursor.fetchall()
        return [self._row_to_game(row) for row in rows]

    def update_game_rating(self, game_id: int, new_rating: float) -> None:
        """Update the rating of an existing board game."""
        with self._conn.cursor() as cursor:
            cursor.execute(
                "UPDATE games SET rating = %s WHERE id = %s",
                (new_rating, game_id),
            )
        self._conn.commit()

    def delete_game(self, game_id: int) -> None:
        """Delete a board game and its associated play sessions."""
        with self._conn.cursor() as cursor:
            cursor.execute("DELETE FROM play_sessions WHERE game_id = %s", (game_id,))
            cursor.execute("DELETE FROM games WHERE id = %s", (game_id,))
        self._conn.commit()

    def get_play_summaries(self, *, min_plays: int = 1) -> list[GamePlaySummary]:
        """Return aggregated play metrics per game using JOIN and GROUP BY."""
        sql = """
            SELECT
                g.id AS game_id,
                g.title AS title,
                g.publisher AS publisher,
                COUNT(p.id) AS total_plays,
                AVG(p.score) AS avg_score,
                MAX(p.score) AS max_score
            FROM games AS g
            INNER JOIN play_sessions AS p ON g.id = p.game_id
            GROUP BY g.id, g.title, g.publisher
            HAVING COUNT(p.id) >= %s
            ORDER BY total_plays DESC, game_id ASC
        """
        with self._conn.cursor(DictCursor) as cursor:
            cursor.execute(sql, (min_plays,))
            rows = cursor.fetchall()

        return [
            GamePlaySummary(
                game_id=int(row["game_id"]),
                title=str(row["title"]),
                publisher=str(row["publisher"]),
                total_plays=int(row["total_plays"]),
                avg_score=float(row["avg_score"]),
                max_score=int(row["max_score"]),
            )
            for row in rows
        ]

    def get_plays_by_winner(self, winner: str) -> list[WinnerPlayRecord]:
        """List play sessions won by a specific player along with the game title."""
        sql = """
            SELECT
                p.id AS session_id,
                g.title AS game_title,
                p.played_on AS played_on,
                p.player_count AS player_count,
                p.score AS score
            FROM play_sessions AS p
            INNER JOIN games AS g ON p.game_id = g.id
            WHERE p.winner = %s
            ORDER BY session_id ASC
        """
        with self._conn.cursor(DictCursor) as cursor:
            cursor.execute(sql, (winner,))
            rows = cursor.fetchall()

        return [
            WinnerPlayRecord(
                session_id=int(row["session_id"]),
                game_title=str(row["game_title"]),
                played_on=str(row["played_on"]),
                player_count=int(row["player_count"]),
                score=int(row["score"]),
            )
            for row in rows
        ]

    @staticmethod
    def _row_to_game(row: dict[str, Any]) -> BoardGame:
        return BoardGame(
            id=int(row["id"]),
            title=str(row["title"]),
            publisher=str(row["publisher"]),
            min_players=int(row["min_players"]),
            max_players=int(row["max_players"]),
            play_time_minutes=int(row["play_time_minutes"]),
            rating=float(row["rating"]),
        )
