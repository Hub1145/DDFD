import json
from py_clob_client.client import ClobClient
from datetime import datetime
import logging
import time

def scan_and_filter_markets(client: ClobClient, config: dict):
    """
    Finds the first eligible market to track.

    Args:
        client: An instance of ClobClient.
        config: The configuration dictionary.

    Returns:
        A dictionary representing a single market to track, or None.
    """
    logging.info("Indexing for a new market to track...")
    
    try:
        logging.info("Fetching markets from API...")
        markets = client.get_markets()
        logging.debug(f"Raw API response: {json.dumps(markets, indent=2)}")

        # Filter for active, non-closed, non-expired markets with order book enabled
        now = datetime.utcnow()
        markets["data"] = [
            m for m in markets["data"]
            if m.get("active")
            and not m.get("closed")
            and m.get("enable_order_book")
            and datetime.fromisoformat(m.get("end_date_iso").replace("Z", "")) > now
        ]
        logging.info(f"Found {len(markets['data'])} active CLOB markets.")
    except Exception as e:
        logging.error(f"Failed to fetch markets: {e}")
        return None

    for i, market_summary in enumerate(markets["data"]):
        if i >= 100:
            break
        try:
            logging.debug(f"Processing market: {json.dumps(market_summary, indent=2)}")
            # Basic filters on summary data
            if len(market_summary.get("tokens", [])) != 2:
                continue
            if float(market_summary.get("volume", 0)) < config["strategy"]["min_volume_usd"]:
                continue
            if any(tag in config["strategy"]["blacklisted_tags"] for tag in market_summary.get("tags", [])):
                continue

            # Identify YES and NO tokens from summary
            yes_token_summary = next((t for t in market_summary["tokens"] if t["outcome"] == "Yes"), None)
            no_token_summary = next((t for t in market_summary["tokens"] if t["outcome"] == "No"), None)
            if not yes_token_summary or not no_token_summary:
                continue

            # Fetch full order book to get the most accurate current price
            order_book = client.get_order_book(yes_token_summary["token_id"])
            if not order_book or not order_book.bids or not order_book.asks:
                continue
            
            # Use midpoint for baseline price
            yes_price = (float(order_book.bids[0].price) + float(order_book.asks[0].price)) / 2
            
            # Final price range filter
            if not (0.01 < yes_price < 0.80):
                continue

            # Found a market, return it immediately
            logging.info(f"Found new market to track: {market_summary['question']}")
            logging.info(f"   Baseline YES price: {yes_price:.2f}")
            return {
                "condition_id": market_summary["condition_id"],
                "question": market_summary["question"],
                "yes_token_id": yes_token_summary["token_id"],
                "no_token_id": no_token_summary["token_id"],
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
