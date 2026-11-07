"""Playlists: smart (a rule set evaluated fresh on every view) and manual
(an explicit, ordered list of tracks materialized in `playlist_items`).

Smart-playlist rules are stored as JSON (`playlists.rules_json`) rather
than a rules table: the shape is small, entirely owned by this app, and
evaluated fresh against the library on every view rather than
materialized, so there is nothing relational about it that would benefit
from its own table.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from orvchestra.db import repository as repo
from orvchestra.webapp.api import make_track_json_fn


class SmartPlaylistRules(BaseModel):
    genre: str | None = None
    year_min: int | None = None
    year_max: int | None = None
    min_rating: int | None = Field(default=None, ge=1, le=5)
    min_play_count: int | None = Field(default=None, ge=0)
    last_played_before_days: int | None = Field(default=None, ge=0)
    last_played_after_days: int | None = Field(default=None, ge=0)
    sort: str = "title"
    limit: int = Field(default=200, ge=1, le=1000)


class CreateSmartPlaylistRequest(BaseModel):
    name: str
    description: str | None = None
    rules: SmartPlaylistRules


class CreateManualPlaylistRequest(BaseModel):
    name: str
    description: str | None = None


class AddPlaylistItemsRequest(BaseModel):
    track_ids: list[int]


def _playlist_json(row: sqlite3.Row) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "is_smart": bool(row["is_smart"]),
    }
    if row["is_smart"] and row["rules_json"]:
        result["rules"] = json.loads(row["rules_json"])
    return result


def build_playlists_router(conn: sqlite3.Connection, media_base_url: str) -> APIRouter:
    router = APIRouter(prefix="/api/playlists")
    track_json = make_track_json_fn(media_base_url)

    @router.get("")
    async def list_playlists() -> list[dict[str, Any]]:
        return [_playlist_json(row) for row in repo.list_playlists(conn)]

    @router.post("")
    async def create_playlist(body: CreateSmartPlaylistRequest) -> dict[str, Any]:
        rules = body.rules.model_dump(exclude_none=True)
        playlist_id = repo.create_smart_playlist(conn, body.name, body.description, rules)
        return _playlist_json(repo.get_playlist(conn, playlist_id))

    @router.post("/manual")
    async def create_manual_playlist(body: CreateManualPlaylistRequest) -> dict[str, Any]:
        playlist_id = repo.create_manual_playlist(conn, body.name, body.description)
        return _playlist_json(repo.get_playlist(conn, playlist_id))

    @router.get("/{playlist_id}")
    async def get_playlist(playlist_id: int) -> dict[str, Any]:
        row = repo.get_playlist(conn, playlist_id)
        if row is None:
            raise HTTPException(404, "No such playlist")
        result = _playlist_json(row)
        if row["is_smart"]:
            rules = json.loads(row["rules_json"]) if row["rules_json"] else {}
            result["tracks"] = [track_json(t) for t in repo.evaluate_smart_playlist(conn, rules)]
        else:
            result["tracks"] = [
                {**track_json(t), "item_id": t["item_id"]}
                for t in repo.get_manual_playlist_tracks(conn, playlist_id)
            ]
        return result

    @router.delete("/{playlist_id}")
    async def delete_playlist(playlist_id: int) -> dict[str, bool]:
        deleted = repo.delete_playlist(conn, playlist_id)
        if not deleted:
            raise HTTPException(404, "No such playlist")
        return {"deleted": True}

    @router.post("/{playlist_id}/items")
    async def add_playlist_items(playlist_id: int, body: AddPlaylistItemsRequest) -> dict[str, Any]:
        row = repo.get_playlist(conn, playlist_id)
        if row is None:
            raise HTTPException(404, "No such playlist")
        if row["is_smart"]:
            raise HTTPException(400, "Can't add tracks directly to a smart playlist")
        if body.track_ids:
            repo.add_tracks_to_playlist(conn, playlist_id, body.track_ids)
        return await get_playlist(playlist_id)

    @router.delete("/{playlist_id}/items/{item_id}")
    async def remove_playlist_item(playlist_id: int, item_id: int) -> dict[str, bool]:
        removed = repo.remove_playlist_item(conn, playlist_id, item_id)
        if not removed:
            raise HTTPException(404, "No such playlist item")
        return {"deleted": True}

    return router
