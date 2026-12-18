import os
import time
import httpx
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from ib_insync import IB, Stock, Index

app = FastAPI(title="STRATEX Bridge")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)

IB_HOST = os.getenv("IB_HOST", "127.0.0.1")
IB_PORT = int(os.getenv("IB_PORT", "7497"))
IB_CLIENT_ID = int(os.getenv("IB_CLIENT_ID", "10"))
ENABLE_IBKR = os.getenv("ENABLE_IBKR", "false").lower() == "true"

MARKET_DATA_PROVIDER = os.getenv("MARKET_DATA_PROVIDER", "finnhub").lower().strip()
MARKET_DATA_API_KEY = os.getenv("MARKET_DATA_API_KEY", "").strip()

quote_cache = {}
CACHE_TTL = 2.0


def build_contract(symbol: str):
    sym = symbol.upper().strip()
    if sym == "SPX":
        return Index("SPX", "CBOE", "USD")
    return Stock(sym, "SMART", "USD")


def try_ibkr_price(symbol: str):
    if not ENABLE_IBKR:
        return None
    ib = IB()
    try:
        ib.connect(IB_HOST, IB_PORT, clientId=IB_CLIENT_ID, timeout=3)
        contract = build_contract(symbol)
        ib.qualifyContracts(contract)
        ticker = ib.reqMktData(contract, "", False, False)
        ib.sleep(0.7)
        price = ticker.marketPrice()
        if price != price or price <= 0:
            price = ticker.last or ticker.close
        ib.cancelMktData(contract)
        if price and price > 0:
            return round(float(price), 2)
    except Exception:
        return None
    finally:
        if ib.isConnected():
            ib.disconnect()
    return None


def try_cloud_provider_price(symbol: str):
    if not MARKET_DATA_API_KEY:
        return None
    sym = symbol.upper().strip()
    try:
        with httpx.Client(timeout=4.0) as client:
            if MARKET_DATA_PROVIDER == "polygon":
                url = f"https://api.polygon.io/v2/last/trade/{sym}?apiKey={MARKET_DATA_API_KEY}"
                res = client.get(url)
                if res.status_code == 200:
                    data = res.json()
                    price = (data.get("results") or {}).get("p")
                    if price and float(price) > 0:
                        return round(float(price), 2), "POLYGON_CLOUD"
            else:
                fh_sym = "^GSPC" if sym == "SPX" else sym
                url = f"https://finnhub.io/api/v1/quote?symbol={fh_sym}&token={MARKET_DATA_API_KEY}"
                res = client.get(url)
                if res.status_code == 200:
                    data = res.json()
                    price = data.get("c")
                    if price and float(price) > 0:
                        return round(float(price), 2), "FINNHUB_CLOUD"
    except Exception:
        return None
    return None


@app.get("/api/quote")
def get_quote(symbol: str = Query(...)):
    sym = symbol.upper().strip()
    now = time.time()

    if sym in quote_cache and (now - quote_cache[sym]["ts"]) < CACHE_TTL:
        return quote_cache[sym]["data"]

    ib_price = try_ibkr_price(sym)
    if ib_price is not None:
        payload = {
            "symbol": sym,
            "price": ib_price,
            "timestamp": int(now),
            "source": "IBKR_BRIDGE",
            "delayed": False,
        }
    else:
        cloud_result = try_cloud_provider_price(sym)
        if cloud_result is not None:
            cloud_price, provider_name = cloud_result
            payload = {
                "symbol": sym,
                "price": cloud_price,
                "timestamp": int(now),
                "source": provider_name,
                "delayed": False,
            }
        else:
            payload = {
                "symbol": sym,
                "price": None,
                "timestamp": int(now),
                "source": "BRIDGE_FALLBACK",
                "delayed": True,
            }

    quote_cache[sym] = {"ts": now, "data": payload}
    return payload
