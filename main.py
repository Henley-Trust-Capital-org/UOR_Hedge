from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from config import CORS_ORIGINS, ENVIRONMENT
from corporate_actions import catch_up_on_startup
from database import upgrade_database
from routers import (
    analytics,
    auth,
    leaderboard,
    market,
    portfolio,
    ratings,
    trading,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Runs once when the server starts, before it accepts requests."""
    upgrade_database()  # apply any new migrations (creates every table on a brand-new database)
    catch_up_on_startup()  # apply any splits and dividends missed while the server was off
    yield


app = FastAPI(title="Finance Society Broker API", lifespan=lifespan)

LOCAL_DEV_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
]
ALLOWED_CORS_ORIGINS = (
    CORS_ORIGINS
    if ENVIRONMENT == "production"
    else list(dict.fromkeys([*CORS_ORIGINS, *LOCAL_DEV_ORIGINS]))
)

# Let the frontend's website (a different address from this API in production) call it from the browser.
# Login uses a token in the Authorization header, not cookies, so credentials stay switched off.
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_CORS_ORIGINS,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(auth.router)
app.include_router(trading.router)
app.include_router(portfolio.router)
app.include_router(leaderboard.router)
app.include_router(analytics.router)
app.include_router(market.router)
app.include_router(ratings.router)


@app.get("/")
def home():
    return {"status": "Backend, Database, and Trading Engines are operational!"}


@app.get("/health")
def health():
    return {"status": "ok", "timestamp": datetime.now(timezone.utc).isoformat()}
