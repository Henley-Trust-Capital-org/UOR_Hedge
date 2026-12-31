from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import case, func
from sqlalchemy.orm import Session

import market_data
import models
import schemas
from database import get_db
from dependencies import get_current_user

router = APIRouter(prefix="/ratings", tags=["ratings"])

_REC_SCORE = {"BUY": 1, "HOLD": 0, "SELL": -1}


def _to_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _vote_agg_subquery(db: Session, current_user_id: str):
    """Single grouped subquery over stock_rating_votes for upvotes, downvotes, net_score, and user_vote."""
    return (
        db.query(
            models.StockRatingVote.rating_id.label("rating_id"),
            func.coalesce(
                func.sum(case((models.StockRatingVote.value == 1, 1), else_=0)),
                0,
            ).label("upvotes"),
            func.coalesce(
                func.sum(case((models.StockRatingVote.value == -1, 1), else_=0)),
                0,
            ).label("downvotes"),
            func.coalesce(func.sum(models.StockRatingVote.value), 0).label("net_score"),
            func.coalesce(
                func.max(
                    case(
                        (models.StockRatingVote.user_id == current_user_id, models.StockRatingVote.value),
                        else_=0,
                    )
                ),
                0,
            ).label("user_vote"),
        )
        .group_by(models.StockRatingVote.rating_id)
        .subquery()
    )


def _build_rating_item(
    rating: models.StockRating,
    analyst_name: str,
    upvotes: int,
    downvotes: int,
    net_score: int,
    user_vote: int,
    current_user_id: str,
    us_listed: frozenset[str],
) -> tuple[schemas.StockRatingItem, datetime]:
    created_utc = _to_utc(rating.created_at)
    updated_utc = _to_utc(rating.updated_at)
    item = schemas.StockRatingItem(
        id=rating.id,
        symbol=rating.symbol,
        company_name=rating.company_name,
        sector=rating.sector,
        is_us_listed=rating.symbol in us_listed,
        analyst_id=rating.user_id,
        analyst_name=analyst_name,
        is_own_rating=rating.user_id == current_user_id,
        recommendation=rating.recommendation,
        horizon=rating.horizon,
        comment=rating.comment,
        upvotes=int(upvotes),
        downvotes=int(downvotes),
        net_score=int(net_score),
        user_vote=int(user_vote) if user_vote in (-1, 0, 1) else 0,
        created_at=created_utc.isoformat(),
        updated_at=updated_utc.isoformat(),
    )
    return item, created_utc


def _fetch_single_rating_item(db: Session, rating_id: int, current_user_id: str) -> schemas.StockRatingItem:
    votes_subq = _vote_agg_subquery(db, current_user_id)
    row = (
        db.query(
            models.StockRating,
            models.User.username,
            func.coalesce(votes_subq.c.upvotes, 0),
            func.coalesce(votes_subq.c.downvotes, 0),
            func.coalesce(votes_subq.c.net_score, 0),
            func.coalesce(votes_subq.c.user_vote, 0),
        )
        .join(models.User, models.User.id == models.StockRating.user_id)
        .outerjoin(votes_subq, votes_subq.c.rating_id == models.StockRating.id)
        .filter(models.StockRating.id == rating_id)
        .first()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rating not found.")
    rating, analyst_name, upvotes, downvotes, net_score, user_vote = row
    us_listed = market_data.get_cached_us_listed_symbols()
    item, _ = _build_rating_item(
        rating,
        analyst_name,
        upvotes,
        downvotes,
        net_score,
        user_vote,
        current_user_id,
        us_listed,
    )
    return item


def _compute_consensus(buy_count: int, hold_count: int, sell_count: int) -> schemas.RatingRecommendation:
    total = buy_count + hold_count + sell_count
    if total == 0:
        return "HOLD"
    mean = (buy_count - sell_count) / total
    if mean >= 0.35:
        return "BUY"
    if mean <= -0.35:
        return "SELL"
    return "HOLD"


def _matches_period(created_utc: datetime, period: str | None, now_utc: datetime) -> bool:
    if not period or period.lower() == "all":
        return True
    p = period.strip().lower()
    if p == "30d":
        return created_utc >= now_utc - timedelta(days=30)
    if p == "90d":
        return created_utc >= now_utc - timedelta(days=90)
    return created_utc.strftime("%Y-%m") == period.strip()


@router.get("", response_model=schemas.RatingsListResponse)
def list_ratings(
    search: str | None = None,
    recommendation: Literal["ALL", "BUY", "HOLD", "SELL"] = "ALL",
    sector: str | None = None,
    period: str | None = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Return consensus stock groups, flat ranked ratings, and summary KPIs with zero Alpaca HTTP calls."""
    votes_subq = _vote_agg_subquery(db, current_user.id)
    rows = (
        db.query(
            models.StockRating,
            models.User.username,
            func.coalesce(votes_subq.c.upvotes, 0),
            func.coalesce(votes_subq.c.downvotes, 0),
            func.coalesce(votes_subq.c.net_score, 0),
            func.coalesce(votes_subq.c.user_vote, 0),
        )
        .join(models.User, models.User.id == models.StockRating.user_id)
        .outerjoin(votes_subq, votes_subq.c.rating_id == models.StockRating.id)
        .all()
    )

    us_listed = market_data.get_cached_us_listed_symbols()
    now_utc = datetime.now(timezone.utc)

    sectors_set: set[str] = set()
    periods_set: set[str] = set()
    search_q = search.strip().lower() if search and search.strip() else None
    sector_q = sector.strip() if sector and sector.strip() and sector.strip().upper() != "ALL" else None

    filtered_entries: list[tuple[schemas.StockRatingItem, datetime]] = []

    for rating, analyst_name, upvotes, downvotes, net_score, user_vote in rows:
        sectors_set.add(rating.sector)
        created_utc = _to_utc(rating.created_at)
        periods_set.add(created_utc.strftime("%Y-%m"))

        if recommendation != "ALL" and rating.recommendation != recommendation:
            continue
        if sector_q and rating.sector != sector_q:
            continue
        if not _matches_period(created_utc, period, now_utc):
            continue
        if search_q:
            haystack = (
                rating.symbol.lower(),
                rating.company_name.lower(),
                analyst_name.lower(),
            )
            if not any(search_q in part for part in haystack):
                continue

        item, item_created = _build_rating_item(
            rating,
            analyst_name,
            upvotes,
            downvotes,
            net_score,
            user_vote,
            current_user.id,
            us_listed,
        )
        filtered_entries.append((item, item_created))

    # Sort individual analyst ratings: highest net_score, then upvotes, then newest
    filtered_entries.sort(
        key=lambda entry: (-entry[0].net_score, -entry[0].upvotes, -entry[1].timestamp(), -entry[0].id)
    )
    all_ratings = [entry[0] for entry in filtered_entries]

    # Group by symbol
    grouped: dict[str, list[tuple[schemas.StockRatingItem, datetime]]] = {}
    for entry in filtered_entries:
        grouped.setdefault(entry[0].symbol, []).append(entry)

    stock_groups_with_sort: list[tuple[tuple, schemas.StockConsensusGroup]] = []
    for symbol, entries in grouped.items():
        # Entries are already sorted by net_score DESC, upvotes DESC, created_at DESC, id DESC
        ratings_list = [e[0] for e in entries]
        latest_entry = max(entries, key=lambda e: (e[1].timestamp(), e[0].id))
        latest_item, latest_dt = latest_entry

        buy_count = sum(1 for r in ratings_list if r.recommendation == "BUY")
        hold_count = sum(1 for r in ratings_list if r.recommendation == "HOLD")
        sell_count = sum(1 for r in ratings_list if r.recommendation == "SELL")
        rating_count = len(ratings_list)
        total_upvotes = sum(r.upvotes for r in ratings_list)
        total_net_score = sum(r.net_score for r in ratings_list)

        group = schemas.StockConsensusGroup(
            symbol=symbol,
            company_name=latest_item.company_name,
            sector=latest_item.sector,
            is_us_listed=symbol in us_listed,
            rating_count=rating_count,
            buy_count=buy_count,
            hold_count=hold_count,
            sell_count=sell_count,
            consensus=_compute_consensus(buy_count, hold_count, sell_count),
            total_upvotes=total_upvotes,
            total_net_score=total_net_score,
            latest_rating_at=latest_dt.isoformat(),
            ratings=ratings_list,
        )
        sort_key = (-rating_count, -total_upvotes, -total_net_score, -latest_dt.timestamp(), symbol)
        stock_groups_with_sort.append((sort_key, group))

    stock_groups_with_sort.sort(key=lambda pair: pair[0])
    stocks = [pair[1] for pair in stock_groups_with_sort]

    total_ratings = len(all_ratings)
    total_buy = sum(1 for r in all_ratings if r.recommendation == "BUY")
    total_hold = sum(1 for r in all_ratings if r.recommendation == "HOLD")
    total_sell = sum(1 for r in all_ratings if r.recommendation == "SELL")

    def pct(count: int) -> float:
        return round((count / total_ratings) * 100, 1) if total_ratings > 0 else 0.0

    summary = schemas.RatingsSummary(
        total_ratings=total_ratings,
        total_stocks=len(stocks),
        buy_count=total_buy,
        hold_count=total_hold,
        sell_count=total_sell,
        buy_pct=pct(total_buy),
        hold_pct=pct(total_hold),
        sell_pct=pct(total_sell),
    )

    return schemas.RatingsListResponse(
        summary=summary,
        available_sectors=sorted(sectors_set),
        available_periods=sorted(periods_set, reverse=True),
        stocks=stocks,
        all_ratings=all_ratings,
    )


@router.post("", response_model=schemas.StockRatingWriteResponse, status_code=status.HTTP_201_CREATED)
def upsert_rating(
    payload: schemas.StockRatingCreate,
    response: Response,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Create a new rating or update the logged-in analyst's existing rating for that ticker."""
    existing = (
        db.query(models.StockRating)
        .filter(
            models.StockRating.user_id == current_user.id,
            models.StockRating.symbol == payload.symbol,
        )
        .first()
    )

    if existing is None:
        rating = models.StockRating(
            user_id=current_user.id,
            symbol=payload.symbol,
            company_name=payload.company_name,
            sector=payload.sector,
            recommendation=payload.recommendation,
            horizon=payload.horizon,
            comment=payload.comment,
        )
        db.add(rating)
        db.commit()
        db.refresh(rating)
        response.status_code = status.HTTP_201_CREATED
        action: Literal["created", "updated"] = "created"
    else:
        rec_changed = existing.recommendation != payload.recommendation
        existing.company_name = payload.company_name
        existing.sector = payload.sector
        existing.recommendation = payload.recommendation
        existing.horizon = payload.horizon
        existing.comment = payload.comment
        existing.updated_at = datetime.now(timezone.utc)
        if rec_changed:
            db.query(models.StockRatingVote).filter(
                models.StockRatingVote.rating_id == existing.id
            ).delete(synchronize_session=False)
        db.commit()
        rating = existing
        response.status_code = status.HTTP_200_OK
        action = "updated"

    return schemas.StockRatingWriteResponse(
        action=action,
        rating=_fetch_single_rating_item(db, rating.id, current_user.id),
    )


@router.patch("/{rating_id}", response_model=schemas.StockRatingItem)
def update_rating(
    rating_id: int,
    payload: schemas.StockRatingUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Update an existing rating owned by the logged-in analyst."""
    rating = db.query(models.StockRating).filter(models.StockRating.id == rating_id).first()
    if rating is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rating not found.")
    if rating.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can only edit your own ratings.")

    rec_changed = payload.recommendation is not None and payload.recommendation != rating.recommendation
    if payload.company_name is not None:
        rating.company_name = payload.company_name
    if payload.sector is not None:
        rating.sector = payload.sector
    if payload.recommendation is not None:
        rating.recommendation = payload.recommendation
    if payload.horizon is not None:
        rating.horizon = payload.horizon
    if payload.comment is not None:
        rating.comment = payload.comment
    rating.updated_at = datetime.now(timezone.utc)

    if rec_changed:
        db.query(models.StockRatingVote).filter(
            models.StockRatingVote.rating_id == rating.id
        ).delete(synchronize_session=False)

    db.commit()
    return _fetch_single_rating_item(db, rating.id, current_user.id)


@router.delete("/{rating_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rating(
    rating_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Delete an existing rating owned by the logged-in analyst."""
    rating = db.query(models.StockRating).filter(models.StockRating.id == rating_id).first()
    if rating is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rating not found.")
    if rating.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can only delete your own ratings.")

    db.delete(rating)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{rating_id}/vote", response_model=schemas.RatingVoteResponse)
def vote_on_rating(
    rating_id: int,
    payload: schemas.RatingVoteRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Upvote (+1), downvote (-1), or clear vote (0) on another analyst's rating."""
    rating = db.query(models.StockRating).filter(models.StockRating.id == rating_id).first()
    if rating is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rating not found.")
    if rating.user_id == current_user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot vote on your own rating.")

    existing_vote = (
        db.query(models.StockRatingVote)
        .filter(
            models.StockRatingVote.rating_id == rating_id,
            models.StockRatingVote.user_id == current_user.id,
        )
        .first()
    )

    if payload.value == 0:
        if existing_vote is not None:
            db.delete(existing_vote)
    elif existing_vote is None:
        db.add(
            models.StockRatingVote(
                rating_id=rating_id,
                user_id=current_user.id,
                value=payload.value,
            )
        )
    else:
        existing_vote.value = payload.value
        existing_vote.updated_at = datetime.now(timezone.utc)

    db.commit()

    agg = (
        db.query(
            func.coalesce(func.sum(case((models.StockRatingVote.value == 1, 1), else_=0)), 0),
            func.coalesce(func.sum(case((models.StockRatingVote.value == -1, 1), else_=0)), 0),
            func.coalesce(func.sum(models.StockRatingVote.value), 0),
        )
        .filter(models.StockRatingVote.rating_id == rating_id)
        .one()
    )
    upvotes, downvotes, net_score = int(agg[0]), int(agg[1]), int(agg[2])

    return schemas.RatingVoteResponse(
        rating_id=rating_id,
        upvotes=upvotes,
        downvotes=downvotes,
        net_score=net_score,
        user_vote=payload.value,
    )
