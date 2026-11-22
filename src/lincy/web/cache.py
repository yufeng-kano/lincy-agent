"""In-memory metrics cache with incremental JSONL reading."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from .pricing import ModelPricing, compute_request_cost, get_pricing_metadata
from .session_reader import (
    SessionFiles,
    discover_sessions,
    parse_response_record,
    parse_turn_record,
    read_meta,
    read_new_lines,
)

_READ_CACHE_MEASURABLE_PROVIDERS = frozenset(
    {
        "anthropic",
        "deepseek",
        "heyroute",
        "kano_proxy",
        # The gateway's OpenAI surface fills prompt_tokens_details.cached_tokens
        # (kano-proxy docs/api.md), so audio rows are as measurable as openai.
        "kano_proxy_openai",
        "openai",
        "openrouter",
    }
)
_WRITE_CACHE_MEASURABLE_PROVIDERS = frozenset({"anthropic", "heyroute", "kano_proxy", "openrouter"})


def _compute_read_cache_rate(
    prompt_tokens: int,
    cache_read_tokens: int,
    *,
    measurable: bool,
) -> float | None:
    if not measurable or prompt_tokens <= 0:
        return None
    return cache_read_tokens / prompt_tokens


def _is_read_cache_measurable(provider: str | None) -> bool:
    return provider in _READ_CACHE_MEASURABLE_PROVIDERS


def _is_write_cache_measurable(provider: str | None) -> bool:
    return provider in _WRITE_CACHE_MEASURABLE_PROVIDERS


def _aggregate_write_cache_measurable(rows: list[ResponseMetrics]) -> bool:
    return bool(rows) and all(_is_write_cache_measurable(row.provider) for row in rows)


def _read_cache_rate(rows: list[ResponseMetrics]) -> float | None:
    return _compute_read_cache_rate(
        sum(row.prompt_tokens for row in rows),
        sum(row.cache_read_tokens for row in rows),
        measurable=bool(rows) and all(_is_read_cache_measurable(row.provider) for row in rows),
    )


def _brain_read_cache_rate(rows: list[ResponseMetrics]) -> float | None:
    # Same test as get_live_status: only the literal "brain" label counts.
    return _read_cache_rate([row for row in rows if row.client_label == "brain"])


def _aggregate_pricing_sources(rows: list[ResponseMetrics]) -> list[dict]:
    counts: dict[tuple[str, bool], int] = {}
    for row in rows:
        if row.pricing_source is None:
            continue
        key = (row.pricing_source, row.pricing_stale)
        counts[key] = counts.get(key, 0) + 1
    return [
        {"source": source, "stale": stale, "count": count}
        for (source, stale), count in sorted(counts.items())
    ]


def _serialize_response(row: ResponseMetrics) -> dict:
    index = row.served_candidate_index
    return {
        "round": row.round,
        "model": row.model,
        # Which failover candidate actually answered. served_by_fallback is None
        # when the record does not say (clients without a fallback chain), so
        # the UI can stay silent instead of guessing.
        "served_provider": row.served_provider,
        "served_model": row.served_model,
        "served_by_fallback": None if index is None else index > 0,
        "prompt_tokens": row.prompt_tokens,
        "completion_tokens": row.completion_tokens,
        "read_cache_rate": _compute_read_cache_rate(
            row.prompt_tokens,
            row.cache_read_tokens,
            measurable=_is_read_cache_measurable(row.provider),
        ),
        "cache_read_tokens": row.cache_read_tokens,
        "cache_write_tokens": row.cache_write_tokens,
        "write_cache_measurable": _is_write_cache_measurable(row.provider),
        "latency_ms": row.latency_ms,
        "cost": row.cost,
        "client_label": row.client_label,
        "pricing_source": row.pricing_source,
        "pricing_source_url": row.pricing_source_url,
        "pricing_stale": row.pricing_stale,
    }


@dataclass
class ResponseMetrics:
    ts: datetime
    round: int | None
    provider: str | None
    model: str | None
    prompt_tokens: int
    completion_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    latency_ms: int
    cost: float | None
    turn_id: str | None
    client_label: str | None = None
    served_provider: str | None = None
    served_model: str | None = None
    served_candidate_index: int | None = None
    pricing_model_key: str | None = None
    # Plain chat() rows are sub-agent calls (compactor, recall, ...); they
    # count toward cost and token totals but not toward context peaks.
    call_type: str = "chat_with_tools"
    pricing_source: str | None = None
    pricing_source_url: str | None = None
    pricing_stale: bool = False


@dataclass
class TurnMetrics:
    turn_id: str
    ts_started: datetime
    channel: str
    sender: str | None
    llm_rounds: int
    max_prompt_tokens: int | None
    cache_write_tokens: int
    read_cache_rate: float | None = None
    write_cache_measurable: bool = False
    total_cost: float | None = None
    responses: list[ResponseMetrics] = field(default_factory=list)


@dataclass
class SessionSummary:
    session_id: str
    status: str
    created_at: datetime
    updated_at: datetime
    turn_count: int
    total_cost: float | None
    read_cache_rate: float | None
    total_cache_write: int
    write_cache_measurable: bool
    peak_prompt_tokens: int
    pricing_sources: list[dict]


@dataclass
class DashboardSummary:
    total_cost: float
    total_turns: int
    total_sessions: int
    read_cache_rate: float | None
    total_cache_write: int
    write_cache_measurable: bool
    # Brain-only read rate. Sub-agents run on separate contexts (and, through
    # kano-proxy, often on a different upstream with implicit caching), so the
    # all-clients rate hides what the brain's breakpoints actually achieve.
    brain_read_cache_rate: float | None
    daily_costs: list[dict]  # [date, cost, read_cache_rate, brain_read_cache_rate]
    pricing_sources: list[dict]


class MetricsCache:
    """Central in-memory cache refreshed incrementally from JSONL files."""

    def __init__(self, sessions_dir: Path, pricing: dict[str, ModelPricing]) -> None:
        self._sessions_dir = sessions_dir
        self.pricing = pricing
        self._files: dict[str, SessionFiles] = {}
        self._turns: dict[str, list[TurnMetrics]] = {}
        self._responses: dict[str, list[ResponseMetrics]] = {}

    def refresh_all(self) -> None:
        for sid in discover_sessions(self._sessions_dir):
            self.refresh_session(sid)

    def refresh_session(self, session_id: str) -> bool:
        """Read new data for one session. Returns True if anything changed."""
        session_dir = self._sessions_dir / session_id
        if not session_dir.is_dir():
            return False

        sf = self._files.get(session_id)
        if sf is None:
            sf = SessionFiles(session_dir=session_dir)
            self._files[session_id] = sf

        changed = False

        meta_path = session_dir / "meta.json"
        if meta_path.exists():
            mtime = meta_path.stat().st_mtime
            if mtime != sf.meta_mtime:
                sf.meta = read_meta(session_dir)
                sf.meta_mtime = mtime
                changed = True

        new_turn_lines = read_new_lines(session_dir / "turns.jsonl", sf.turns_state)
        if new_turn_lines:
            changed = True
            turns = self._turns.setdefault(session_id, [])
            for raw in new_turn_lines:
                rec = parse_turn_record(raw)
                if rec is None:
                    continue
                turns.append(
                    TurnMetrics(
                        turn_id=rec.turn_id,
                        ts_started=rec.ts_started,
                        channel=rec.channel,
                        sender=rec.sender,
                        llm_rounds=rec.llm_rounds,
                        max_prompt_tokens=rec.max_prompt_tokens,
                        cache_write_tokens=rec.cache_write_tokens,
                    )
                )

        new_resp_lines = read_new_lines(session_dir / "responses.jsonl", sf.responses_state)
        if new_resp_lines:
            changed = True
            responses = self._responses.setdefault(session_id, [])
            for raw in new_resp_lines:
                rec = parse_response_record(raw)
                if rec is None or rec.response is None:
                    continue
                resp = rec.response
                # Price what actually answered: the failover candidate when the
                # record names one, and a gateway's upstream over both.
                if rec.served_model:
                    price_provider, price_model = rec.served_provider, rec.served_model
                else:
                    price_provider, price_model = rec.provider, rec.model
                pricing_meta = get_pricing_metadata(
                    price_provider,
                    price_model,
                    self.pricing,
                    served_upstream=resp.served_upstream,
                )
                prompt_tokens = resp.prompt_tokens or 0
                completion_tokens = resp.completion_tokens or 0
                cost = None
                if pricing_meta is not None:
                    cost = compute_request_cost(
                        self.pricing[pricing_meta.model_key],
                        prompt_tokens,
                        completion_tokens,
                        resp.cache_read_tokens,
                        resp.cache_write_tokens,
                    )
                responses.append(
                    ResponseMetrics(
                        ts=rec.ts,
                        round=rec.round,
                        provider=rec.provider,
                        model=rec.model,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        cache_read_tokens=resp.cache_read_tokens,
                        cache_write_tokens=resp.cache_write_tokens,
                        latency_ms=rec.latency_ms,
                        cost=cost,
                        turn_id=rec.turn_id,
                        client_label=rec.client_label,
                        call_type=rec.call_type,
                        served_provider=rec.served_provider,
                        served_model=rec.served_model,
                        served_candidate_index=rec.served_candidate_index,
                        pricing_model_key=pricing_meta.model_key if pricing_meta else None,
                        pricing_source=pricing_meta.source if pricing_meta else None,
                        pricing_source_url=pricing_meta.source_url if pricing_meta else None,
                        pricing_stale=pricing_meta.stale if pricing_meta else False,
                    )
                )

        # Link responses to turns and compute turn costs
        if changed and session_id in self._turns:
            resp_by_turn: dict[str, list[ResponseMetrics]] = {}
            for rm in self._responses.get(session_id, []):
                if rm.turn_id:
                    resp_by_turn.setdefault(rm.turn_id, []).append(rm)
            for tm in self._turns[session_id]:
                linked = resp_by_turn.get(tm.turn_id, [])
                tm.responses = linked
                costs = [r.cost for r in linked if r.cost is not None]
                tm.total_cost = sum(costs) if costs else None
                # turns.jsonl cache totals leave out plain-chat sub-agent calls,
                # so every token column of the turn row comes from the same rows.
                if linked:
                    tm.cache_write_tokens = sum(r.cache_write_tokens for r in linked)
                tm.read_cache_rate = _read_cache_rate(linked)
                tm.write_cache_measurable = _aggregate_write_cache_measurable(linked)

        return changed

    def get_session_summary(self, session_id: str) -> SessionSummary | None:
        sf = self._files.get(session_id)
        if sf is None or sf.meta is None:
            return None
        turns = self._turns.get(session_id, [])
        responses = self._responses.get(session_id, [])
        costs = [t.total_cost for t in turns if t.total_cost is not None]
        peak = max(
            [t.max_prompt_tokens or 0 for t in turns]
            + [r.prompt_tokens for r in responses if r.call_type != "chat"],
            default=0,
        )
        return SessionSummary(
            session_id=session_id,
            status=sf.meta.status,
            created_at=sf.meta.created_at,
            updated_at=sf.meta.updated_at,
            turn_count=len(turns),
            total_cost=sum(costs) if costs else None,
            read_cache_rate=_read_cache_rate(responses),
            total_cache_write=sum(r.cache_write_tokens for r in responses),
            write_cache_measurable=_aggregate_write_cache_measurable(responses),
            peak_prompt_tokens=peak,
            pricing_sources=_aggregate_pricing_sources(responses),
        )

    def _session_activity_in_range(self, session_id: str, date_from: date, date_to: date) -> bool:
        """True when the session had turn/response activity (or was created) in range.

        Cross-midnight sessions must still appear on days they are active, not
        only on the create day.
        """
        if any(date_from <= rm.ts.date() <= date_to for rm in self._responses.get(session_id, [])):
            return True
        if any(date_from <= tm.ts_started.date() <= date_to for tm in self._turns.get(session_id, [])):
            return True
        meta = self._files[session_id].meta
        return meta is not None and date_from <= meta.created_at.date() <= date_to

    def get_sessions_in_range(self, date_from: date, date_to: date) -> list[SessionSummary]:
        results: list[SessionSummary] = []
        for sid in self._files:
            if not self._session_activity_in_range(sid, date_from, date_to):
                continue
            summary = self.get_session_summary(sid)
            if summary:
                results.append(summary)
        # Most recently active first so the current multi-day session is on top.
        results.sort(key=lambda s: s.updated_at, reverse=True)
        return results

    def get_dashboard(self, date_from: date, date_to: date) -> DashboardSummary:
        sessions = self.get_sessions_in_range(date_from, date_to)
        all_responses: list[ResponseMetrics] = []
        total_turns = 0
        responses_by_day: dict[date, list[ResponseMetrics]] = {}

        for s in sessions:
            # Count only turns/responses that actually fell inside the window.
            total_turns += sum(
                1
                for tm in self._turns.get(s.session_id, [])
                if date_from <= tm.ts_started.date() <= date_to
            )
            for rm in self._responses.get(s.session_id, []):
                day = rm.ts.date()
                if date_from <= day <= date_to:
                    all_responses.append(rm)
                    responses_by_day.setdefault(day, []).append(rm)

        return DashboardSummary(
            total_cost=sum(rm.cost for rm in all_responses if rm.cost is not None),
            total_turns=total_turns,
            total_sessions=len(sessions),
            read_cache_rate=_read_cache_rate(all_responses),
            total_cache_write=sum(rm.cache_write_tokens for rm in all_responses),
            write_cache_measurable=_aggregate_write_cache_measurable(all_responses),
            brain_read_cache_rate=_brain_read_cache_rate(all_responses),
            daily_costs=[
                {
                    "date": day.isoformat(),
                    "cost": sum(rm.cost for rm in rows if rm.cost is not None),
                    "read_cache_rate": _read_cache_rate(rows),
                    "brain_read_cache_rate": _brain_read_cache_rate(rows),
                }
                for day, rows in sorted(responses_by_day.items())
            ],
            pricing_sources=_aggregate_pricing_sources(all_responses),
        )

    def get_session_detail(self, session_id: str) -> dict | None:
        summary = self.get_session_summary(session_id)
        if summary is None:
            return None
        return {
            "meta": {
                "status": summary.status,
                "created_at": summary.created_at.isoformat(),
            },
            "summary": {
                "total_cost": summary.total_cost,
                "turn_count": summary.turn_count,
                "read_cache_rate": summary.read_cache_rate,
                "peak_prompt_tokens": summary.peak_prompt_tokens,
                "total_cache_write": summary.total_cache_write,
                "write_cache_measurable": summary.write_cache_measurable,
                "pricing_sources": summary.pricing_sources,
            },
            "turns": [
                {
                    "turn_id": t.turn_id,
                    "ts_started": t.ts_started.isoformat(),
                    "channel": t.channel,
                    "sender": t.sender,
                    "llm_rounds": t.llm_rounds,
                    "read_cache_rate": t.read_cache_rate,
                    "cache_write_tokens": t.cache_write_tokens,
                    "write_cache_measurable": t.write_cache_measurable,
                    "total_cost": t.total_cost,
                    "responses": [_serialize_response(r) for r in t.responses],
                }
                for t in self._turns.get(session_id, [])
            ],
        }

    def get_all_requests(self, date_from: date, date_to: date) -> list[dict]:
        """Return response records by response timestamp, newest first.

        Filtering is on each request's own ``ts`` (not session create day), so a
        multi-day session still contributes its recent calls when the UI range
        is "today" or "7d". Newest-first matches the monitor page, which only
        loads the first page.
        """
        results: list[dict] = []
        for sid, sf in self._files.items():
            if sf.meta is None:
                continue
            session_label = sf.meta.created_at.strftime("%m/%d %H:%M")
            for rm in self._responses.get(sid, []):
                if date_from <= rm.ts.date() <= date_to:
                    results.append(
                        {
                            "ts": rm.ts.isoformat(),
                            "session_id": sid,
                            "session_label": session_label,
                            **_serialize_response(rm),
                        }
                    )
        results.sort(key=lambda r: r["ts"], reverse=True)
        return results

    def get_live_status(self, soft_limit: int) -> dict | None:
        """Return brain token position for the most recent active session."""
        active: SessionFiles | None = None
        for sf in self._files.values():
            if sf.meta is None or sf.meta.status != "active":
                continue
            if active is None or sf.meta.updated_at > active.meta.updated_at:
                active = sf
        if active is None or active.meta is None:
            return None

        sid = active.meta.session_id
        responses = self._responses.get(sid, [])
        brain_responses: list[ResponseMetrics] = []
        seen_turn_ids: set[str] = set()
        for response in reversed(responses):
            if response.turn_id is None or response.turn_id in seen_turn_ids:
                continue
            seen_turn_ids.add(response.turn_id)
            brain_responses = [
                candidate
                for candidate in responses
                if candidate.turn_id == response.turn_id
                and candidate.client_label == "brain"
            ]
            if brain_responses:
                break

        last_prompt = max(
            (response.prompt_tokens for response in brain_responses),
            default=0,
        )

        # Worker responses use separate contexts and must not change the brain bar.
        hard_limit = 200_000
        if brain_responses:
            model_key = brain_responses[-1].pricing_model_key
            if model_key is not None:
                model_pricing = self.pricing[model_key]
                if model_pricing.max_input_tokens:
                    hard_limit = model_pricing.max_input_tokens

        return {
            "active": True,
            "session_id": sid,
            "prompt_tokens": last_prompt,
            "soft_limit": soft_limit,
            "hard_limit": hard_limit,
        }

