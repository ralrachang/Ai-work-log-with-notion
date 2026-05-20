"""Notion Database upsert (new API: data_sources).

DB 스키마는 type 으로 자동 매칭. 이름·공백·언어에 의존하지 않음.
필수 type: title, date, number, multi_select, select, rich_text — 각 1개씩.

본문 정책:
- 신규 생성 시에만 본문 작성 (Sessions / Commits / Notes)
- 업데이트 시에는 properties 만 갱신 — 사용자가 📝 Notes 에 적은 내용 보호.
"""

from __future__ import annotations

import logging
import os
from datetime import date

from .aggregator import DailyReport, ProjectStat
from .formatting import hm as _hm, weekday_kr

logger = logging.getLogger("ai_log")

_MAX_RT = 2000  # Notion rich_text 한 블록 최대 길이


class NotionConfigError(RuntimeError):
    pass


class NotionSchemaError(RuntimeError):
    pass


def _require_env(key: str) -> str:
    val = (os.environ.get(key) or "").strip()
    if not val:
        raise NotionConfigError(f".env에 {key} 가 비어있습니다.")
    return val


def _page_title(d: date) -> str:
    return f"AI 작업 일지 — {d.isoformat()} ({weekday_kr(d)})"


def _rt(text: str) -> list[dict]:
    return [{"type": "text", "text": {"content": text[:_MAX_RT]}}]


def _build_quick_summary(report: DailyReport) -> str:
    active = [p for p in report.projects if p.sessions or p.commits]
    if not active:
        return "조용한 하루 — 기록된 활동 없음."
    for p in active:
        if p.summary:
            return p.summary[:_MAX_RT]
    bits = []
    for p in active[:3]:
        if p.active_minutes:
            bits.append(f"{p.project} {_hm(p.active_minutes)}")
        elif p.commits:
            bits.append(f"{p.project} 커밋 {len(p.commits)}개")
    extra = "" if len(active) <= 3 else f" 외 {len(active) - 3}개"
    return ", ".join(bits) + extra


def _projects_multiselect(report: DailyReport) -> list[dict]:
    names = []
    seen: set[str] = set()
    for p in report.projects:
        if not (p.sessions or p.commits):
            continue
        name = p.project.replace(",", " ")[:100]
        if name and name not in seen:
            seen.add(name)
            names.append({"name": name})
    return names


# ---- 스키마 자동 발견 ----

_schema_cache: dict[str, tuple[str, dict[str, str]]] = {}


def _resolve_schema(client, db_id: str) -> tuple[str, dict[str, str]]:
    """Database → data_source_id + {type: property_name} 매핑.

    필수 타입이 빠지면 NotionSchemaError. db_id 기준으로 프로세스 내 캐싱.
    """
    if db_id in _schema_cache:
        return _schema_cache[db_id]
    db = client.databases.retrieve(database_id=db_id)
    sources = db.get("data_sources") or []
    if not sources:
        raise NotionSchemaError(f"DB {db_id} 에 data_source 가 없음")
    ds_id = sources[0]["id"]

    ds = client.data_sources.retrieve(data_source_id=ds_id)
    props = ds.get("properties") or {}

    # 같은 type 이 여러 개면 첫 번째를 씀 (DB 는 단순 1개씩이라 OK)
    type_to_name: dict[str, str] = {}
    for name, prop in props.items():
        t = prop.get("type")
        if t and t not in type_to_name:
            type_to_name[t] = name

    required = {"title", "date", "number", "multi_select", "select", "rich_text"}
    missing = required - type_to_name.keys()
    if missing:
        raise NotionSchemaError(
            f"DB 에 필요한 property type 누락: {sorted(missing)}. "
            f"발견된 properties: {list(props.keys())}"
        )

    _schema_cache[db_id] = (ds_id, type_to_name)
    return ds_id, type_to_name


def _build_properties(report: DailyReport, prop_names: dict[str, str]) -> dict:
    return {
        prop_names["title"]:        {"title":        _rt(_page_title(report.target_date))},
        prop_names["date"]:         {"date":         {"start": report.target_date.isoformat()}},
        prop_names["number"]:       {"number":       int(report.total_active_minutes)},
        prop_names["multi_select"]: {"multi_select": _projects_multiselect(report)},
        prop_names["select"]:       {"select":       {"name": report.status}},
        prop_names["rich_text"]:    {"rich_text":    _rt(_build_quick_summary(report))},
    }


# ---- body blocks ----

def _h2(text: str) -> dict:
    return {"object": "block", "type": "heading_2",
            "heading_2": {"rich_text": _rt(text)}}


def _h3(text: str) -> dict:
    return {"object": "block", "type": "heading_3",
            "heading_3": {"rich_text": _rt(text)}}


def _para(text: str) -> dict:
    return {"object": "block", "type": "paragraph",
            "paragraph": {"rich_text": _rt(text) if text else []}}


def _bullet(text: str) -> dict:
    return {"object": "block", "type": "bulleted_list_item",
            "bulleted_list_item": {"rich_text": _rt(text)}}


def _callout(text: str, emoji: str = "📝") -> dict:
    return {"object": "block", "type": "callout",
            "callout": {
                "rich_text": _rt(text),
                "icon": {"type": "emoji", "emoji": emoji},
                "color": "gray_background",
            }}


def _project_blocks(p: ProjectStat) -> list[dict]:
    if not (p.sessions or p.commits):
        return []
    blocks: list[dict] = []

    if p.sessions:
        first = min(p.sessions, key=lambda s: s.started_at)
        last = max(p.sessions, key=lambda s: s.ended_at)
        span = (
            f"{_hm(p.active_minutes)} · "
            f"{first.started_at.strftime('%H:%M')}–{last.ended_at.strftime('%H:%M')}"
        )
    else:
        span = f"커밋 {len(p.commits)}개"
    blocks.append(_h3(f"{p.project} — {span}"))

    if p.summary:
        blocks.append(_callout(p.summary, emoji="✨"))

    for ts, text in p.top_highlights(5):
        blocks.append(_bullet(f"[{ts.strftime('%H:%M')}] {text}"))

    if p.files_touched:
        files = ", ".join(p.files_touched[:8])
        more = len(p.files_touched) - 8
        tail = f" 외 {more}개" if more > 0 else ""
        blocks.append(_para(f"📄 {files}{tail}"))

    if p.key_commands:
        for c in p.key_commands[:5]:
            blocks.append(_para(f"$ {c}"))

    for c in p.commits:
        blocks.append(_bullet(f"{c.ts.strftime('%H:%M')}  {c.sha}  {c.subject}"))

    return blocks


def _build_body(report: DailyReport) -> list[dict]:
    blocks: list[dict] = []

    if report.is_quiet:
        blocks.append(_callout("오늘은 기록된 활동이 없어요 (Quiet day).", emoji="🌙"))
        blocks.append(_h2("📝 Notes"))
        blocks.append(_para(""))
        return blocks

    blocks.append(_h2("🏗️ Today's Sessions"))
    for p in report.projects:
        if not p.sessions:
            continue
        blocks.extend(_project_blocks(p))

    commit_only = [p for p in report.projects if p.commits and not p.sessions]
    if commit_only:
        blocks.append(_h2("📦 Code Changes"))
        for p in commit_only:
            blocks.extend(_project_blocks(p))

    blocks.append(_h2("📝 Notes"))
    blocks.append(_para(""))
    return blocks


# ---- Notion API ----

def _client():
    try:
        from notion_client import Client
    except ImportError as e:
        raise NotionConfigError("notion-client 미설치 — `pip install notion-client`") from e
    return Client(auth=_require_env("NOTION_TOKEN"))


def _find_existing_page(client, ds_id: str, date_prop: str, target_date: date) -> str | None:
    try:
        resp = client.data_sources.query(
            data_source_id=ds_id,
            filter={"property": date_prop, "date": {"equals": target_date.isoformat()}},
            page_size=1,
        )
    except Exception as e:
        logger.warning("Notion 기존 페이지 조회 실패: %s", e)
        return None
    results = resp.get("results") or []
    return results[0]["id"] if results else None


def upsert(report: DailyReport) -> tuple[str, str] | None:
    """Notion DB upsert. (page_id, page_url) 또는 None."""
    try:
        client = _client()
        db_id = _require_env("NOTION_DB_ID")
    except NotionConfigError as e:
        logger.warning("Notion skip — %s", e)
        return None

    try:
        ds_id, prop_names = _resolve_schema(client, db_id)
    except NotionSchemaError as e:
        logger.error("Notion 스키마 문제 — %s", e)
        return None
    except Exception as e:
        logger.exception("Notion 스키마 조회 실패: %s", e)
        return None

    props = _build_properties(report, prop_names)
    existing_id = _find_existing_page(client, ds_id, prop_names["date"], report.target_date)

    try:
        if existing_id:
            page = client.pages.update(page_id=existing_id, properties=props)
            logger.info("Notion 페이지 업데이트: %s", report.target_date)
        else:
            page = client.pages.create(
                parent={"type": "data_source_id", "data_source_id": ds_id},
                properties=props,
                children=_build_body(report),
            )
            logger.info("Notion 페이지 생성: %s", report.target_date)
    except Exception as e:
        logger.exception("Notion upsert 실패: %s", e)
        return None

    return page["id"], page.get("url", "")
