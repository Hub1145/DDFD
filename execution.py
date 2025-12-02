import json
from py_clob_client.client import ClobClient
from py_clob_client.clob_types import MarketOrderArgs, OrderArgs
import logging
import time

def get_best_bid(client: ClobClient, token_id: str):
    """Fetches the order book for a given token and returns the best bid price."""
    try:
        orderbook = client.get_orderbook(token_id)
        if orderbook.bids:
            return float(orderbook.bids[0].price)
    except Exception as e:
        logging.error(f"Could not fetch order book for token {token_id}: {e}")
    return None

def enter_position(client: ClobClient, market_info: dict, config: dict):
    """
    Executes the entry logic for a trade by placing a Limit Buy on the 'NO' token.
    Returns a dictionary with order details if successful.
    """
    no_token_id = market_info["no_token_id"]
    logging.info(f"🛒 Executing entry for market: {market_info['question']}")

    best_bid_price = get_best_bid(client, no_token_id)
    if best_bid_price is None or best_bid_price == 0:
        logging.warning(f"No valid bids found for token {no_token_id}. Cannot enter position.")
        return None

    trade_size_usdc = config["strategy"]["trade_size_usdc"]
    size_to_buy = str(int(trade_size_usdc / best_bid_price))

    order_args = OrderArgs(
        price=str(best_bid_price),
        size=size_to_buy,
        side="buy",
        token_id=no_token_id,
    )

    try:
        # Note: Placing orders requires API credentials, which should be set on the client in main.py
        # For this modular function, we assume the client is ready.
        signed_order = client.create_order(order_args)
        resp = client.post_order(signed_order)
        logging.info(f"✅ Successfully placed Limit Buy order for {size_to_buy} 'No' contracts at {best_bid_price:.2f}.")
        
        # Return a dictionary with all necessary info for tracking
        return {
            "order_id": resp.order_id,
            "question": market_info["question"],
            "condition_id": market_info["condition_id"],
            "token_id": no_token_id,
            "entry_price": best_bid_price,
            "size": size_to_buy,
            "placed_at": time.time()
        }
    except Exception as e:
        logging.error(f"❌ Failed to place Limit Buy order: {e}", exc_info=True)
        return None

def exit_position(client: ClobClient, position_details: dict, config: dict):
    """
    Executes the exit logic for a trade by placing a Limit Sell to take profit.
    """
    token_id = position_details["token_id"]
    entry_price = position_details["entry_price"]
    size = position_details["size"]
    
    profit_target = config["strategy"]["profit_target_percent"]
    # Exit price for a 'NO' token is lower than the entry price
    # e.g., buy 'NO' at 0.60, sell 'NO' at 0.50 (equivalent to YES price moving from 0.40 to 0.50)
    # The price of NO = 1 - price of YES. Profit on NO means selling it for *less* than you bought it for,
    # because that means the underlying event is now considered *more* likely.
    # The strategy is to fade a YES spike. Spike: YES=0.30 -> YES=0.50. We buy NO at 0.50.
    # We want to exit when the price returns to baseline. YES=0.30, so NO=0.70.
    # A simple profit target is selling for a higher price.
    exit_price = entry_price * (1 + profit_target)
    exit_price = round(exit_price, 6) # Price must be a multiple of 1e-6

    logging.info(f"💰 Placing Limit Sell for token {token_id} at target price {exit_price:.2f}.")

    order_args = OrderArgs(
        price=str(exit_price),
        size=str(size),
        side="sell",
        token_id=token_id,
    )
    
    try:
        signed_order = client.create_order(order_args)
        resp = client.post_order(signed_order)
        logging.info(f"✅ Successfully placed Limit Sell order {resp.order_id} for {size} contracts at {exit_price:.2f}.")
        return {
            "order_id": resp.order_id,
            "token_id": token_id,
            "size": size,
            "exit_price": exit_price,
            "placed_at": time.time()
        }
    except Exception as e:
        logging.error(f"❌ Failed to place Limit Sell order: {e}", exc_info=True)
        return None

def emergency_market_sell(client: ClobClient, exit_details: dict, config: dict):
    """Places a market sell order to exit a position quickly."""
    token_id = exit_details["token_id"]
    size = exit_details["size"]
    
    logging.warning(f"🆘 Executing emergency Market Sell for {size} contracts of token {token_id}.")
    order_args = MarketOrderArgs(
        size=float(size),
        side="sell",
        token_id=token_id,
    )
    try:
        signed_order = client.create_market_order(order_args)
        resp = client.post_order(signed_order)
        logging.info("✅ Emergency Market Sell order placed successfully.")
        return resp
    except Exception as e:
        logging.error(f"❌ Failed to place emergency Market Sell order: {e}", exc_info=True)
        return None
