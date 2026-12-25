"""Unit tests for market.dota2.net & market.csgo.com Telegram bot modules."""

import os
import unittest
from unittest.mock import patch

import gem_alerts
import market_api
import market_scanners
import pnl_manager
import sell_manager
import target_manager
import telegram_dispatcher


class TestCoreAndIsolation(unittest.TestCase):
    def test_usd_unit_conversions(self):
        self.assertEqual(market_api.usd_to_units(10.0), 10000)
        self.assertEqual(market_api.usd_to_units(8.236), 8236)
        self.assertAlmostEqual(market_api.units_to_usd(8236, "USD"), 8.236)
        self.assertAlmostEqual(market_api.units_to_usd(10000, "USD"), 10.0)

    def test_per_user_key_isolation(self):
        env = {
            "CHAT_ID": "111",
            "CHAT_ID_2": "222",
            "MARKET_API_KEY": "scanner_key",
            "MARKET_API_KEY_1": "user1_dota",
            "MARKET_API_KEY_2": "user2_dota",
            "CSGO_MARKET_API_KEY_1": "user1_csgo",
        }
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(market_api.get_trading_key_for_chat("111", market_api.GAME_DOTA), "user1_dota")
            self.assertEqual(market_api.get_trading_key_for_chat("222", market_api.GAME_DOTA), "user2_dota")
            self.assertEqual(market_api.get_trading_key_for_chat("111", market_api.GAME_CSGO), "user1_csgo")
            # Slot 2 must NEVER fall back to slot 1's key
            self.assertEqual(market_api.get_trading_key_for_chat("222", market_api.GAME_CSGO), "")
            self.assertEqual(market_api.get_trading_key_for_chat("999", market_api.GAME_DOTA), "")

    def test_profit_formula(self):
        net, profit, pct = market_scanners._calc_profit(10.0, 12.0)
        self.assertAlmostEqual(net, 11.4)
        self.assertAlmostEqual(profit, 1.4)
        self.assertAlmostEqual(pct, 14.0)

    def test_anti_bait_undercut(self):
        # Normal gap (<6%): undercut #1 ($10.00 -> $9.99)
        offers = [{"price": 10.00}, {"price": 10.30}]
        self.assertAlmostEqual(sell_manager._compute_undercut_price(offers, floor_price=9.0), 9.99)
        # Bait gap (>6%): #1 is $8.00, #2 is $10.00 -> ignore bait, undercut #2 ($9.99)
        bait_offers = [{"price": 8.00}, {"price": 10.00}]
        self.assertAlmostEqual(sell_manager._compute_undercut_price(bait_offers, floor_price=9.0), 9.99)
        # Respect floor
        self.assertAlmostEqual(sell_manager._compute_undercut_price(offers, floor_price=10.5), 10.5)

    def test_target_bid_price(self):
        self.assertAlmostEqual(target_manager._compute_bid_price(8.0, 8.5, 8.20), 8.21)
        self.assertAlmostEqual(target_manager._compute_bid_price(8.0, 8.5, 9.00), 8.50)
        self.assertAlmostEqual(target_manager._compute_bid_price(8.0, 8.5, 7.00), 8.00)

    def test_fifo_pnl(self):
        ops = [
            {"time": 100, "event": "buy", "market_hash_name": "Item A", "paid": "10000", "currency": "USD", "stage": "5"},
            {"time": 200, "event": "sell", "market_hash_name": "Item A", "received": "11400", "currency": "USD", "stage": "5"},
        ]
        stats = pnl_manager._fifo_pnl_from_ops(ops)
        self.assertEqual(stats["matched_trades"], 1)
        self.assertAlmostEqual(stats["realized_profit"], 1.4)
        self.assertAlmostEqual(stats["roi_pct"], 14.0)

    def test_alert_arg_parser(self):
        self.assertEqual(telegram_dispatcher._parse_alert_args(""), ("dashboard", None))
        self.assertEqual(telegram_dispatcher._parse_alert_args("plushy shag 150"), ("set", ("plushy shag", 150.0)))
        self.assertEqual(telegram_dispatcher._parse_alert_args("del rubiline"), ("del", "rubiline"))
        self.assertEqual(telegram_dispatcher._parse_alert_args("max 800"), ("max", 800.0))

    def test_gem_slug_resolution(self):
        self.assertEqual(gem_alerts.resolve_gem_name("plushy_shag"), "plushy shag")
        self.assertEqual(gem_alerts.resolve_gem_name("creatorslight"), "creator's light")


if __name__ == "__main__":
    unittest.main()
