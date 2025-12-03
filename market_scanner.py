import json
import requests
from py_clob_client.client import ClobClient
from datetime import datetime
import logging
import time

GAMMA_URL = "https://gamma-api.polymarket.com"

def get_market_details(condition_id: str):
    """Fetches full details for a single market from the Gamma API."""
    try:
        response = requests.get(f"{GAMMA_URL}/markets/{condition_id}")
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as e:
        logging.error(f"Error fetching market details for {condition_id}: {e}")
        return None

def fetch_active_events_from_gamma(limit=20):
    """Fetches active, non-closed events from the Gamma API."""
    params = {
        "closed": "false",
        "order": "volume",
        "ascending": "false",
        "limit": limit
    }
    try:
        response = requests.get(f"{GAMMA_URL}/events", params=params)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as e:
        logging.error(f"Error fetching events from Gamma API: {e}")
        return []

def fetch_active_markets_from_gamma(limit=100):
    """Fetches active, non-closed markets from the Gamma API."""
    params = {
        "closed": "false",
        "order": "volume_24hr",
        "ascending": "false",
        "limit": limit
    }
    try:
        response = requests.get(f"{GAMMA_URL}/markets", params=params)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as e:
        logging.error(f"Error fetching markets from Gamma API: {e}")
        return []

def scan_fade_the_pop(client: ClobClient, config: dict):
    """Finds a market for the 'Fade the Pop' strategy."""
    markets = fetch_active_markets_from_gamma()
    if not markets:
        logging.warning("No active markets found from Gamma API.")
        return None

    logging.info(f"Found {len(markets)} active markets from Gamma API.")

    for market_summary in markets:
        try:
            if len(market_summary.get("clobTokenIds", [])) != 2:
                continue
            if float(market_summary.get("volume", 0)) < config["strategy"]["min_volume_usd"]:
                continue
            if any(tag in config["strategy"]["blacklisted_tags"] for tag in market_summary.get("tags", [])):
                continue

            full_market = get_market_details(market_summary["condition_id"])
            if not full_market or len(full_market.get("outcomes", [])) != 2:
                continue

            yes_outcome = next((o for o in full_market["outcomes"] if o["name"] == "Yes"), None)
            no_outcome = next((o for o in full_market["outcomes"] if o["name"] == "No"), None)

            if not yes_outcome or not no_outcome:
                continue

            yes_token_id = yes_outcome["clobTokenId"]
            no_token_id = no_outcome["clobTokenId"]

            order_book = client.get_order_book(yes_token_id)
            if not order_book or not order_book.bids or not order_book.asks:
                continue
            
            yes_price = (float(order_book.bids[0].price) + float(order_book.asks[0].price)) / 2
            
            if not (0.01 < yes_price < 0.80):
                continue

            logging.info(f"👀 Found new market to track: {market_summary['question']}")
            logging.info(f"   Baseline YES price: {yes_price:.2f}")
            return {
                "condition_id": market_summary["condition_id"],
                "question": market_summary["question"],
                "yes_token_id": yes_token_id,
                "no_token_id": no_token_id,
                "baseline_price": yes_price
            }
        except Exception as e:
            continue
    return None

def scan_degen_strategy(client: ClobClient, config: dict):
    """Finds a market for the 'Just Bet No' strategy."""
    events = fetch_active_events_from_gamma()
    if not events:
        logging.warning("No active events found from Gamma API.")
        return None

    logging.info(f"Found {len(events)} active events from Gamma API.")

    for event in events:
        for market in event.get("markets", []):
            try:
                # Liquidity Filter
                if float(event.get("volume", 0)) < config["strategy"]["min_volume_usd"]:
                    continue

                # Category Filter
                if not any(cat in event.get("categories", []) for cat in config["strategy"]["degen_categories"]):
                    continue

                raw_prices = market.get('outcomePrices')

                if isinstance(raw_prices, str):
                    prices = json.loads(raw_prices)
                else:
                    prices = raw_prices

                if not prices or len(prices) < 2:
                    continue

                yes_price = float(prices[0])

                # Price Filter (Degen Zone)
                degen_min, degen_max = config["strategy"]["degen_price_range"]
                if not (degen_min < yes_price < degen_max):
                    continue

                # Spread Check
                order_book = client.get_order_book(market["clobTokenIds"][0])
                if not order_book or not order_book.bids or not order_book.asks:
                    continue
                spread = float(order_book.asks[0].price) - float(order_book.bids[0].price)
                if spread > 0.02:
                    continue

                logging.info(f"🚨 OPPORTUNITY FOUND: {event.get('title', 'No Title')}")

                full_market = get_market_details(market["condition_id"])
                if not full_market or len(full_market.get("outcomes", [])) != 2:
                    continue

                yes_outcome = next((o for o in full_market["outcomes"] if o["name"] == "Yes"), None)
                no_outcome = next((o for o in full_market["outcomes"] if o["name"] == "No"), None)

                if not yes_outcome or not no_outcome:
                    continue

                yes_token_id = yes_outcome["clobTokenId"]
                no_token_id = no_outcome["clobTokenId"]

                return {
                    "condition_id": market["condition_id"],
                    "question": event.get('title', 'No Title'),
                    "yes_token_id": yes_token_id,
                    "no_token_id": no_token_id,
                    "baseline_price": yes_price
                }
            except Exception as e:
                continue
    return None

def scan_and_filter_markets(client: ClobClient, config: dict):
    strategy = config["strategy"]["strategy_name"]
    logging.info(f"Scanning for markets with strategy: {strategy}")
    if strategy == "fade_the_pop":
        return scan_fade_the_pop(client, config)
    elif strategy == "degen":
        return scan_degen_strategy(client, config)
    else:
        logging.error(f"Unknown strategy: {strategy}")
        return None

if __name__ == '__main__':
    # Example usage for testing
    with open('config.json', 'r') as f:
        config = json.load(f)
    
    # This is a read-only client for scanning, no private key needed for this part
    scanner_client = ClobClient(config["api"]["host"], chain_id=config["api"]["chain_id"]) 
    
    eligible_market = scan_and_filter_markets(scanner_client, config)
    if eligible_market:
        print("Eligible Market Found:")
        print(json.dumps(eligible_market, indent=2))
    else:
        print("No eligible markets found.")
