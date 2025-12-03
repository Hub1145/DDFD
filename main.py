import json
import time
import logging
try:
    from py_clob_client.client import ClobClient
except ImportError:
    print("py_clob_client is not installed. Please install it with 'pip install py_clob_client'")
    exit()
from py_clob_client.clob_types import ApiCreds
from market_scanner import scan_and_filter_markets
from execution import buy_no_token, exit_position, emergency_market_sell

import os

class EmojiFormatter(logging.Formatter):
    """A custom logging formatter that adds emojis based on the log level."""
    LOG_LEVEL_EMOJIS = {
        logging.DEBUG: "🐛 ",
        logging.INFO: "ℹ️ ",
        logging.WARNING: "⚠️ ",
        logging.ERROR: "❌ ",
        logging.CRITICAL: "🔥 ",
    }

    def format(self, record):
        emoji = self.LOG_LEVEL_EMOJIS.get(record.levelno, "")
        record.msg = f"{emoji} {record.msg}" if emoji else record.msg
        return super().format(record)

def setup_logging(config: dict):
    """Sets up logging for the bot, including console and file output."""
    log_level = config.get("logging", {}).get("level", "INFO").upper()
    logger = logging.getLogger()
    logger.setLevel(log_level)

    # Prevent adding handlers multiple times
    if logger.hasHandlers():
        logger.handlers.clear()

    # Console Handler
    console_handler = logging.StreamHandler()
    console_formatter = EmojiFormatter('%(asctime)s - %(levelname)s - %(message)s')
    console_handler.setFormatter(console_formatter)
    logger.addHandler(console_handler)

    # File Handler for log.txt
    file_handler = logging.FileHandler('log.txt', mode='a') # Append mode
    file_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s') # No emojis in file
    file_handler.setFormatter(file_formatter)
    logger.addHandler(file_handler)

def main():
    """The main entry point for the trading bot."""
    # Set console to UTF-8 on Windows
    if os.name == 'nt':
        os.system('chcp 65001')

    with open('config.json', 'r') as f:
        config = json.load(f)

    setup_logging(config)
    
    try:
        # Trading client with API credentials
        creds = ApiCreds(
            api_key=config["api"]["api_key"],
            api_secret=config["api"]["api_secret"],
            api_passphrase=config["api"]["api_passphrase"],
        )
        client = ClobClient(
            host=config["api"]["host"],
            chain_id=config["api"]["chain_id"],
            creds=creds
        )
        logging.info("Successfully initialized ClobClient.")
    except Exception as e:
        logging.critical(f"Failed to initialize ClobClient: {e}")
        return

    tracked_market = None
    active_positions = {} # { condition_id: { ...details from enter_position... } }
    open_exit_orders = {} # { order_id: { ...details from exit_position... } }

    logging.info("🚀 Starting main trading loop...")
    while True:
        try:
            # -- Step 1: Find a new market if we aren't tracking one --
            if not tracked_market:
                tracked_market = scan_and_filter_markets(client, config)
                if tracked_market:
                    if tracked_market["condition_id"] in active_positions:
                        logging.info(f"Market '{tracked_market['question']}' already has an active position. Scanning for another.")
                        tracked_market = None
                else:
                    logging.info("No suitable market found. Will check positions and then sleep.")

            # -- Step 2: Execute strategy based on config --
            if tracked_market:
                strategy = config["strategy"]["strategy_name"]
                condition_id = tracked_market["condition_id"]

                if strategy == "degen":
                    logging.info(f"Executing Degen strategy for: {tracked_market['question']}")
                    entry_details = buy_no_token(client, tracked_market, config)
                    if entry_details:
                        active_positions[condition_id] = entry_details
                    tracked_market = None

                elif strategy == "fade_the_pop":
                    try:
                        order_book = client.get_order_book(tracked_market["yes_token_id"])
                        if order_book and order_book.bids and order_book.asks:
                            current_yes_price = (float(order_book.bids[0].price) + float(order_book.asks[0].price)) / 2
                            baseline_price = tracked_market["baseline_price"]
                            diff = current_yes_price - baseline_price
                            logging.info(f"Monitoring '{tracked_market['question'][:40]}...' | Diff: {diff:.2f}")

                            if diff >= config["strategy"]["spike_threshold_absolute"]:
                                logging.info(f"Spike detected for: {tracked_market['question']}")
                                entry_details = buy_no_token(client, tracked_market, config)
                                if entry_details:
                                    active_positions[condition_id] = entry_details
                                tracked_market = None
                    except Exception as e:
                        logging.error(f"Error processing market {tracked_market.get('question', 'N/A')}: {e}")
                        tracked_market = None

            # -- Step 3: Manage active positions (check for fills) --
            filled_positions_to_exit = []
            for cid, pos in list(active_positions.items()):
                try:
                    order_status = client.get_order(pos["order_id"])
                    if order_status.is_filled:
                        logging.info(f"🎉 Entry order {pos['order_id']} for '{pos['question']}' is FILLED!")
                        exit_details = exit_position(client, pos, config)
                        if exit_details:
                            open_exit_orders[exit_details["order_id"]] = exit_details
                        filled_positions_to_exit.append(cid)
                except Exception as e:
                    logging.error(f"Could not check status of entry order {pos['order_id']}: {e}")

            for cid in filled_positions_to_exit:
                del active_positions[cid]

            # -- Step 4: Check for profit target --
            for cid, pos in list(active_positions.items()):
                try:
                    order_book = client.get_order_book(pos["token_id"])
                    if order_book and order_book.asks:
                        current_price = float(order_book.asks[0].price)
                        if current_price >= pos["entry_price"] * (1 + config["strategy"]["profit_target_percent"]):
                            logging.info(f"Profit target reached for {pos['question']}. Exiting position.")
                            exit_details = exit_position(client, pos, config)
                            if exit_details:
                                open_exit_orders[exit_details["order_id"]] = exit_details
                            del active_positions[cid]
                except Exception as e:
                    logging.error(f"Could not check profit target for position {pos['order_id']}: {e}")

            # -- Step 5: Fallback for stuck Limit Sells --
            stale_exits_to_cancel = []
            for oid, exit_details in list(open_exit_orders.items()):
                if time.time() - exit_details["placed_at"] > 300: # 5 minutes
                    logging.warning(f"Exit order {oid} has been open for > 5 mins. Cancelling and market selling.")
                    try:
                        client.cancel(oid)
                        emergency_market_sell(client, exit_details, config)
                        stale_exits_to_cancel.append(oid)
                    except Exception as e:
                        logging.error(f"Failed to cancel/market-sell for stale order {oid}: {e}")
            
            for oid in stale_exits_to_cancel:
                del open_exit_orders[oid]

        except Exception as e:
            logging.critical(f"An unexpected error occurred in the main loop: {e}", exc_info=True)

        poll_interval = config["strategy"]["poll_interval_seconds"]
        logging.info(f"⏳ Waiting for {poll_interval} seconds before next cycle...")
        time.sleep(poll_interval)


if __name__ == '__main__':
    main()
