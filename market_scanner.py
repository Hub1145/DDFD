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

def scan_and_filter_markets(client: ClobClient, config: dict):
    """
    Finds the first eligible market to track using the Gamma API for discovery.
    """
    logging.info("🔎 Indexing for a new market to track...")
    
    markets = fetch_active_markets_from_gamma()
    if not markets:
        logging.warning("No active markets found from Gamma API.")
        return None

    logging.info(f"Found {len(markets)} active markets from Gamma API.")

    for market_summary in markets:
        try:
            logging.debug(f"Processing market: {json.dumps(market_summary, indent=2)}")
            # Basic filters on summary data
            if len(market_summary.get("clobTokenIds", [])) != 2:
                continue
            if float(market_summary.get("volume", 0)) < config["strategy"]["min_volume_usd"]:
                continue
            if any(tag in config["strategy"]["blacklisted_tags"] for tag in market_summary.get("tags", [])):
                continue

            # Get full market details to reliably identify YES/NO tokens
            full_market = get_market_details(market_summary["condition_id"])
            if not full_market or len(full_market.get("outcomes", [])) != 2:
                continue

            yes_outcome = next((o for o in full_market["outcomes"] if o["name"] == "Yes"), None)
            no_outcome = next((o for o in full_market["outcomes"] if o["name"] == "No"), None)

            if not yes_outcome or not no_outcome:
                continue

            yes_token_id = yes_outcome["clobTokenId"]
            no_token_id = no_outcome["clobTokenId"]

            # Fetch full order book to get the most accurate current price
            order_book = client.get_order_book(yes_token_id)
            if not order_book or not order_book.bids or not order_book.asks:
                continue
            
            # Use midpoint for baseline price
            yes_price = (float(order_book.bids[0].price) + float(order_book.asks[0].price)) / 2
            
            # Final price range filter
            if not (0.01 < yes_price < 0.80):
                continue

            # Found a market, return it immediately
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
            logging.debug(f" -> Skipping market {market_summary.get('question', 'N/A')} due to error: {e}")
            continue

    logging.warning("No eligible CLOB markets found in this scan.")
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
