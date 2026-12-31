"""Tests for Stock Ratings & Consensus endpoints (100% isolated from Alpaca network calls)."""
import market_data
from tests.helpers import client, register_and_login


def _make_rating(headers, symbol="NVDA", company_name="NVIDIA Corp.", sector="AI & Semis",
                 recommendation="BUY", horizon="Long-term", comment="Strong AI datacenter demand."):
    return client.post(
        "/ratings",
        json={
            "symbol": symbol,
            "company_name": company_name,
            "sector": sector,
            "recommendation": recommendation,
            "horizon": horizon,
            "comment": comment,
        },
        headers=headers,
    )


# ---------- 1. CRUD, Upsert, Ownership & Validation ----------

def test_create_upsert_update_and_delete_rating():
    alice = register_and_login("alice")

    # Create (201)
    r1 = _make_rating(alice, symbol="nvda", comment="Initial thesis on AI compute.")
    assert r1.status_code == 201
    body1 = r1.json()
    assert body1["action"] == "created"
    assert body1["rating"]["symbol"] == "NVDA"
    assert body1["rating"]["analyst_name"] == "alice"
    assert body1["rating"]["is_own_rating"] is True
    rating_id = body1["rating"]["id"]

    # Upsert same ticker by same user (200, enforces 1 rating per user per ticker)
    r2 = _make_rating(alice, symbol="NVDA", recommendation="HOLD", comment="Updated thesis after rally.")
    assert r2.status_code == 200
    body2 = r2.json()
    assert body2["action"] == "updated"
    assert body2["rating"]["id"] == rating_id
    assert body2["rating"]["recommendation"] == "HOLD"

    # PATCH own rating
    p1 = client.patch(
        f"/ratings/{rating_id}",
        json={"comment": "Refined medium-term outlook.", "horizon": "Medium-term"},
        headers=alice,
    )
    assert p1.status_code == 200
    assert p1.json()["comment"] == "Refined medium-term outlook."
    assert p1.json()["horizon"] == "Medium-term"

    # DELETE own rating
    d1 = client.delete(f"/ratings/{rating_id}", headers=alice)
    assert d1.status_code == 204

    listing = client.get("/ratings", headers=alice).json()
    assert listing["summary"]["total_ratings"] == 0
    assert listing["stocks"] == []


def test_ownership_enforcement_and_404():
    alice = register_and_login("alice")
    bob = register_and_login("bob")

    rating_id = _make_rating(alice).json()["rating"]["id"]

    assert client.patch(f"/ratings/{rating_id}", json={"comment": "Bob hijack"}, headers=bob).status_code == 403
    assert client.delete(f"/ratings/{rating_id}", headers=bob).status_code == 403
    assert client.patch("/ratings/99999", json={"comment": "Missing"}, headers=alice).status_code == 404
    assert client.delete("/ratings/99999", headers=alice).status_code == 404


def test_validation_rejects_invalid_inputs():
    alice = register_and_login("alice")

    # Invalid recommendation
    assert _make_rating(alice, recommendation="STRONG_BUY").status_code == 422
    # Empty / too-short comment
    assert _make_rating(alice, comment="   ").status_code == 422
    assert _make_rating(alice, comment="ok").status_code == 422
    # Comment > 280 chars
    assert _make_rating(alice, comment="x" * 281).status_code == 422
    # Invalid symbol
    assert _make_rating(alice, symbol="INVALID SYMBOL!").status_code == 422


def test_flipping_recommendation_resets_votes():
    alice = register_and_login("alice")
    bob = register_and_login("bob")

    rating_id = _make_rating(alice, recommendation="BUY").json()["rating"]["id"]
    v = client.post(f"/ratings/{rating_id}/vote", json={"value": 1}, headers=bob)
    assert v.status_code == 200
    assert v.json()["net_score"] == 1

    # Flipping recommendation resets votes
    client.patch(f"/ratings/{rating_id}", json={"recommendation": "SELL"}, headers=alice)
    listing = client.get("/ratings", headers=bob).json()
    item = listing["all_ratings"][0]
    assert item["upvotes"] == 0
    assert item["net_score"] == 0


# ---------- 2. Voting & Anti-Self-Vote ----------

def test_voting_toggle_flip_and_anti_self_vote():
    alice = register_and_login("alice")
    bob = register_and_login("bob")

    rating_id = _make_rating(alice).json()["rating"]["id"]

    # Self-vote rejected with 400
    self_v = client.post(f"/ratings/{rating_id}/vote", json={"value": 1}, headers=alice)
    assert self_v.status_code == 400

    # Bob upvotes (+1)
    v1 = client.post(f"/ratings/{rating_id}/vote", json={"value": 1}, headers=bob)
    assert v1.status_code == 200
    assert v1.json() == {"rating_id": rating_id, "upvotes": 1, "downvotes": 0, "net_score": 1, "user_vote": 1}

    # Bob toggles off (0)
    v0 = client.post(f"/ratings/{rating_id}/vote", json={"value": 0}, headers=bob)
    assert v0.status_code == 200
    assert v0.json() == {"rating_id": rating_id, "upvotes": 0, "downvotes": 0, "net_score": 0, "user_vote": 0}

    # Bob flips to downvote (-1)
    v_neg = client.post(f"/ratings/{rating_id}/vote", json={"value": -1}, headers=bob)
    assert v_neg.status_code == 200
    assert v_neg.json() == {"rating_id": rating_id, "upvotes": 0, "downvotes": 1, "net_score": -1, "user_vote": -1}


# ---------- 3. Exact Ranking Verification ----------

def test_exact_stock_and_analyst_ranking():
    u1 = register_and_login("u1")
    u2 = register_and_login("u2")
    u3 = register_and_login("u3")
    voter1 = register_and_login("voter1")
    voter2 = register_and_login("voter2")

    # Create 1 rating on MSFT first, then 3 ratings on NVDA
    _make_rating(u1, symbol="MSFT", company_name="Microsoft Corp.", sector="Cloud & Tech", comment="Cloud moat.")
    r_nvda_1 = _make_rating(u1, symbol="NVDA", comment="Rating 1 on NVDA.").json()["rating"]["id"]
    r_nvda_2 = _make_rating(u2, symbol="NVDA", comment="Rating 2 on NVDA.").json()["rating"]["id"]
    r_nvda_3 = _make_rating(u3, symbol="NVDA", comment="Rating 3 on NVDA.").json()["rating"]["id"]

    # Give Rating #2 2 upvotes, Rating #1 0 votes, Rating #3 1 downvote
    client.post(f"/ratings/{r_nvda_2}/vote", json={"value": 1}, headers=voter1)
    client.post(f"/ratings/{r_nvda_2}/vote", json={"value": 1}, headers=voter2)
    client.post(f"/ratings/{r_nvda_3}/vote", json={"value": -1}, headers=voter1)

    listing = client.get("/ratings", headers=u1).json()

    # Stocks ordered by rating_count DESC: NVDA (3) above MSFT (1)
    assert [s["symbol"] for s in listing["stocks"]] == ["NVDA", "MSFT"]

    # Inside NVDA.ratings: strictly [Rating #2 (+2), Rating #1 (0), Rating #3 (-1)]
    nvda_group = listing["stocks"][0]
    assert [r["id"] for r in nvda_group["ratings"]] == [r_nvda_2, r_nvda_1, r_nvda_3]
    assert [r["net_score"] for r in nvda_group["ratings"]] == [2, 0, -1]

    # Global all_ratings: Rating #2 (+2) first, Rating #3 (-1) last
    assert listing["all_ratings"][0]["id"] == r_nvda_2
    assert listing["all_ratings"][-1]["id"] == r_nvda_3


# ---------- 4. Consensus & Summary Math ----------

def test_consensus_and_summary_math():
    u1 = register_and_login("c1")
    u2 = register_and_login("c2")
    u3 = register_and_login("c3")
    u4 = register_and_login("c4")

    # 1 Buy + 3 Hold on NVDA -> mean = 0.25 -> HOLD
    _make_rating(u1, symbol="NVDA", recommendation="BUY", comment="NVDA buy thesis.")
    _make_rating(u2, symbol="NVDA", recommendation="HOLD", comment="NVDA hold thesis 1.")
    _make_rating(u3, symbol="NVDA", recommendation="HOLD", comment="NVDA hold thesis 2.")
    _make_rating(u4, symbol="NVDA", recommendation="HOLD", comment="NVDA hold thesis 3.")

    # 2 Buy on MSFT -> mean = 1.0 -> BUY
    _make_rating(u1, symbol="MSFT", company_name="Microsoft Corp.", sector="Cloud & Tech",
                 recommendation="BUY", comment="MSFT buy thesis 1.")
    _make_rating(u2, symbol="MSFT", company_name="Microsoft Corp.", sector="Cloud & Tech",
                 recommendation="BUY", comment="MSFT buy thesis 2.")

    # 1 Sell on INTC -> mean = -1.0 -> SELL
    _make_rating(u1, symbol="INTC", company_name="Intel Corp.", sector="AI & Semis",
                 recommendation="SELL", comment="INTC sell thesis.")

    listing = client.get("/ratings", headers=u1).json()
    by_sym = {s["symbol"]: s for s in listing["stocks"]}

    assert by_sym["NVDA"]["consensus"] == "HOLD"
    assert by_sym["NVDA"]["buy_count"] == 1
    assert by_sym["NVDA"]["hold_count"] == 3
    assert by_sym["MSFT"]["consensus"] == "BUY"
    assert by_sym["INTC"]["consensus"] == "SELL"

    # Total = 7: 3 BUY (42.9%), 3 HOLD (42.9%), 1 SELL (14.3%)
    summary = listing["summary"]
    assert summary["total_ratings"] == 7
    assert summary["total_stocks"] == 3
    assert summary["buy_count"] == 3
    assert summary["hold_count"] == 3
    assert summary["sell_count"] == 1
    assert summary["buy_pct"] == 42.9
    assert summary["hold_pct"] == 42.9
    assert summary["sell_pct"] == 14.3


# ---------- 5. Filters & Zero-Alpaca-Call Cache ----------

def test_filters_and_ram_only_us_listed_check():
    alice = register_and_login("alice")
    bob = register_and_login("bob")

    # Populate RAM cache directly without calling Alpaca
    with market_data._us_symbols_lock:
        market_data._us_symbols_cache["us"] = frozenset({"NVDA"})

    _make_rating(alice, symbol="NVDA", company_name="NVIDIA Corp.", sector="AI & Semis",
                 recommendation="BUY", comment="AI leader.")
    _make_rating(bob, symbol="SAP.DE", company_name="SAP SE", sector="Cloud & Tech",
                 recommendation="HOLD", comment="European enterprise software.")

    # Cold/filtered queries never trigger Alpaca (block_real_alpaca would fail if they did)
    all_data = client.get("/ratings", headers=alice).json()
    by_sym = {s["symbol"]: s for s in all_data["stocks"]}
    assert by_sym["NVDA"]["is_us_listed"] is True
    assert by_sym["SAP.DE"]["is_us_listed"] is False

    # Search by analyst name
    by_bob = client.get("/ratings?search=bob", headers=alice).json()
    assert by_bob["summary"]["total_ratings"] == 1
    assert by_bob["all_ratings"][0]["symbol"] == "SAP.DE"

    # Filter by recommendation
    buys_only = client.get("/ratings?recommendation=BUY", headers=alice).json()
    assert buys_only["summary"]["total_ratings"] == 1
    assert buys_only["stocks"][0]["symbol"] == "NVDA"

    # Filter by sector
    cloud_only = client.get("/ratings?sector=Cloud%20%26%20Tech", headers=alice).json()
    assert cloud_only["summary"]["total_ratings"] == 1
    assert cloud_only["stocks"][0]["symbol"] == "SAP.DE"
