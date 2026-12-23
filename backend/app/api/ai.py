"""
AI intelligence layer API: Claude-powered briefs, trade setups, earnings
playbooks, portfolio risk analysis, sector rotation, and interactive chat.
All routes require a valid JWT bearer token and a configured ANTHROPIC_API_KEY.
"""
import json
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text

from ai.base import (
    AI_API_ERRORS,
    AI_AUTH_ERRORS,
    AnalystProtocol,
    ai_enabled,
    ai_error_detail,
    get_analyst,
    response_language,
)
from ai.context import build_market_context, build_symbol_context
from ai.prompts import PROMPT_VERSION
from app.core import ai_generations
from app.core.auth import get_current_user
from app.core.database import sync_engine
from app.core.rate_limiter import consume_daily_limit, consume_rate_limit
from app.schemas.ai import (
    ChatRequest,
    PortfolioRiskRequest,
    SymbolRequest,
)


def enforce_ai_rate_limit(user: Annotated[str, Depends(get_current_user)]):
    """Per-user request cap on /ai routes that can reach the provider (plus
    chat history and portfolio risk). The once-per-day "latest" reads that
    every page load makes are exempt. The daily cap bounds provider spend
    per user (LLM audit 2026-12-03, LLM10)."""
    from app.core.config import settings
    from app.core.system_settings import get_effective_int
    limit = get_effective_int("AI_RATE_LIMIT_PER_MINUTE")
    bucket = f"ai:{user}"
    if not consume_rate_limit(bucket, limit):
        raise HTTPException(
            status_code=429,
            detail=f"AI rate limit exceeded ({limit}/min) — retry in a minute",
        )
    daily = settings.AI_DAILY_LIMIT_PER_USER
    if not consume_daily_limit(bucket, daily):
        raise HTTPException(
            status_code=429,
            detail=f"AI daily limit exceeded ({daily}/day) — resets at 00:00 UTC",
        )


# Rate-limited per route: only requests that can reach the provider (or that
# were limited before) count; the page-load "latest" reads are free.
router = APIRouter(prefix="/ai", tags=["ai"])
_limited = [Depends(enforce_ai_rate_limit)]

_CHAT_HISTORY_LIMIT = 200   # persisted turns kept per user
_CHAT_CONTEXT_MESSAGES = 39  # persisted turns sent to the model with each new message
_CHAT_CONTEXT_CHARS = 32000  # and their combined size cap


def _get_analyst(user_email: str | None = None) -> AnalystProtocol:
    if not ai_enabled():
        raise HTTPException(status_code=503, detail="AI layer disabled: ANTHROPIC_API_KEY not configured")
    return get_analyst(user_email=user_email, source="http")


def _call(fn, *args, **kwargs):
    """Invoke an analyst method, mapping AI provider API failures to clean HTTP errors."""
    try:
        return fn(*args, **kwargs)
    except AI_AUTH_ERRORS:
        raise HTTPException(status_code=503, detail="Anthropic authentication failed: check ANTHROPIC_API_KEY")
    except AI_API_ERRORS as exc:
        raise HTTPException(status_code=502, detail=f"Claude API error: {ai_error_detail(exc)}")


def _latest(kind: ai_generations.Kind, symbol: str, field: str, user: str | None) -> dict:
    """Page-load read: the most recent stored row of any day. Never generates."""
    day = ai_generations.et_today()  # the day this request started
    row = ai_generations.get_latest(kind, symbol, response_language(user), day=day)
    return row or {field: None, "generated_today": False}


def _once_per_day(kind: ai_generations.Kind, symbol: str, user: str | None, generate) -> dict:
    """Return today's stored row, or run `generate()` (-> payload dict) once
    under a lock, save it and return it. A concurrent request for the same
    item gets 409 instead of a second paid provider call."""
    language = response_language(user)
    day = ai_generations.et_today()  # fixed for the whole request (midnight ET mid-call)
    row = ai_generations.get_today(kind, symbol, language, day=day)
    if row:
        return row
    try:
        with ai_generations.generation_lock(kind, symbol, language, day=day):
            row = ai_generations.get_today(kind, symbol, language, day=day)
            if row:
                return row
            payload = generate()
            return ai_generations.save(kind, symbol, language, payload, "http", user, day=day)
    except ai_generations.GenerationInProgress:
        raise HTTPException(status_code=409, detail="Already generating — try again shortly")


# ─── Request models ──────────────────────────────────────────────────────────


# ─── Endpoints ───────────────────────────────────────────────────────────────

@router.post("/trade-setup", dependencies=_limited)
def trade_setup(
    req: SymbolRequest,
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Return today's trade setup for a symbol, generating it if none exists yet
    (at most once per ET day). POST /ai/trade-setup {"symbol": "NVDA"}
    """
    symbol = req.symbol.upper()

    def generate() -> dict:
        analyst = _get_analyst(_user)
        context = build_symbol_context(symbol)
        if context["price"] is None:
            raise HTTPException(status_code=404, detail=f"No price data for {symbol}")
        setup = _call(analyst.get_trade_setup, symbol, context)
        return {"setup": setup, "context": context, "prompt_version": PROMPT_VERSION}

    return {"symbol": symbol, **_once_per_day("trade_setup", symbol, _user, generate)}


@router.get("/trade-setup/{symbol}")
def latest_trade_setup(symbol: str, _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Most recent stored trade setup for a symbol (any day). Never generates."""
    symbol = symbol.upper()
    return {"symbol": symbol, **_latest("trade_setup", symbol, "setup", _user)}


@router.get("/daily-brief")
def daily_brief(
    refresh: bool = Query(default=False),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    GET /ai/daily-brief — latest stored brief (never generates).
    ?refresh=true — today's brief, generated if none exists yet (once per ET day).
    """
    if not refresh:
        return _latest("daily_brief", "", "brief", _user)
    assert _user is not None  # get_current_user always returns a str
    enforce_ai_rate_limit(_user)

    def generate() -> dict:
        analyst = _get_analyst(_user)
        brief = _call(analyst.generate_daily_brief, build_market_context())
        return {"brief": brief, "prompt_version": PROMPT_VERSION}

    return _once_per_day("daily_brief", "", _user, generate)


@router.post("/earnings-playbook", dependencies=_limited)
def earnings_playbook(
    req: SymbolRequest,
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Return today's earnings playbook for a symbol, generating it if none
    exists yet (at most once per ET day). POST /ai/earnings-playbook {"symbol": "AAPL"}
    """
    symbol = req.symbol.upper()

    def generate() -> dict:
        analyst = _get_analyst(_user)
        context = build_symbol_context(symbol)
        event = {"symbol": symbol, "report_date": None,
                 "eps_estimate": (context.get("fundamentals") or {}).get("eps_estimate")}
        playbook = _call(analyst.generate_earnings_playbook, symbol, context, event)
        return {"playbook": playbook, "prompt_version": PROMPT_VERSION}

    return {"symbol": symbol, **_once_per_day("earnings_playbook", symbol, _user, generate)}


@router.get("/earnings-playbook/{symbol}")
def latest_earnings_playbook(symbol: str, _user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Most recent stored earnings playbook for a symbol (any day). Never generates."""
    symbol = symbol.upper()
    return {"symbol": symbol, **_latest("earnings_playbook", symbol, "playbook", _user)}


@router.post("/portfolio-risk", dependencies=_limited)
def portfolio_risk(
    req: PortfolioRiskRequest,
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    On-demand portfolio risk analysis. Positions come from the request until
    the Phase 5 execution engine owns broker state.
    POST /ai/portfolio-risk {"positions": [{"symbol": "AAPL", "quantity": 100}]}
    """
    analyst = _get_analyst(_user)
    enriched = []
    for pos in req.positions:
        ctx = build_symbol_context(pos.symbol)
        enriched.append({
            "symbol": pos.symbol.upper(),
            "quantity": pos.quantity,
            "cost_basis": pos.cost_basis,
            "last_close": (ctx.get("price") or {}).get("last_close"),
            "composite_score": ctx.get("composite_score"),
        })
    market_context = build_market_context()
    analysis = _call(analyst.analyze_portfolio_risk, enriched, market_context)
    return {"analysis": analysis, "positions": enriched, "prompt_version": PROMPT_VERSION}


def _save_chat_turn(user: str, role: str, content: str) -> None:
    with sync_engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO chat_messages (user_email, role, content)
            VALUES (:u, :r, :c)
        """), {"u": user, "r": role, "c": content})


def _load_chat_context(user: str) -> list[dict]:
    """Prior turns for the model, read from the server's own copy rather than
    the client's so a caller cannot forge earlier assistant replies (LLM
    audit 2026-12-03, LLM04). Newest turns win, bounded by count and size."""
    with sync_engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT role, content FROM chat_messages
            WHERE user_email = :u ORDER BY id DESC LIMIT :n
        """), {"u": user, "n": _CHAT_CONTEXT_MESSAGES}).fetchall()
    turns: list[dict] = []
    used = 0
    for role, content in rows:
        used += len(content)
        if used > _CHAT_CONTEXT_CHARS:
            break
        turns.append({"role": role, "content": content})
    turns.reverse()
    while turns and turns[0]["role"] != "user":
        turns.pop(0)  # the conversation must open with a user turn
    return turns


@router.post("/chat", dependencies=_limited)
def chat(
    req: ChatRequest,
    user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    Interactive AI trade chat. Simple queries route to Haiku; analytical
    queries route to Sonnet. Live market context is injected into the latest
    user turn. Both the user's message and the reply are persisted server-side
    (GET /ai/chat/history) so history survives a cleared browser or a new
    device — the client no longer has to be the only copy of the conversation.
    Only the last client message is used; earlier context comes from the
    persisted history (_load_chat_context), never from the request.
    POST /ai/chat {"messages": [{"role": "user", "content": "Setup on NVDA?"}]}
    """
    if req.messages[-1].role != "user":
        raise HTTPException(status_code=400, detail="Last message must have role 'user'")

    analyst = _get_analyst(user)
    assert user is not None  # get_current_user always returns a str; the None default is unused by FastAPI's DI
    market_context = build_market_context()
    messages = _load_chat_context(user) + [{
        "role": "user",
        "content": req.messages[-1].content
        + f"\n\n[Live market context: {json.dumps(market_context, default=str)}]",
    }]
    reply = _call(analyst.chat, messages)
    _save_chat_turn(user, "user", req.messages[-1].content)
    _save_chat_turn(user, "assistant", reply)
    return {"reply": reply, "prompt_version": PROMPT_VERSION}


@router.get("/chat/history", dependencies=_limited)
def chat_history(
    limit: int = Query(default=_CHAT_HISTORY_LIMIT, ge=1, le=_CHAT_HISTORY_LIMIT),
    user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """The caller's persisted chat turns, oldest first. GET /ai/chat/history"""
    with sync_engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT role, content, created_at FROM (
                SELECT role, content, created_at FROM chat_messages
                WHERE user_email = :u ORDER BY id DESC LIMIT :limit
            ) recent ORDER BY created_at ASC
        """), {"u": user, "limit": limit}).fetchall()
    return {"count": len(rows), "messages": [
        {"role": r[0], "content": r[1], "created_at": str(r[2])} for r in rows
    ]}


@router.delete("/chat/history", dependencies=_limited)
def clear_chat_history(user: Annotated[Optional[str], Depends(get_current_user)] = None):
    """Delete the caller's persisted chat history. DELETE /ai/chat/history"""
    with sync_engine.begin() as conn:
        result = conn.execute(text(
            "DELETE FROM chat_messages WHERE user_email = :u"), {"u": user})
        if user:
            # Scrub the duplicate copy of this user's prompts/responses in the
            # append-only audit log (payloads + email only; the metadata row stays).
            conn.execute(text("SELECT erase_ai_call_log_user(:u)"), {"u": user})
    return {"deleted": result.rowcount}


@router.get("/sector-rotation")
def sector_rotation(
    refresh: bool = Query(default=False),
    _user: Annotated[Optional[str], Depends(get_current_user)] = None,
):
    """
    GET /ai/sector-rotation — latest stored report (never generates).
    ?refresh=true — today's report, generated if none exists yet (once per ET day).
    """
    if not refresh:
        return _latest("sector_rotation", "", "report", _user)
    assert _user is not None  # get_current_user always returns a str
    enforce_ai_rate_limit(_user)

    def generate() -> dict:
        analyst = _get_analyst(_user)
        report = _call(analyst.generate_sector_rotation, build_market_context())
        return {"report": report, "prompt_version": PROMPT_VERSION}

    return _once_per_day("sector_rotation", "", _user, generate)
