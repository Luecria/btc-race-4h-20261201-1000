"""Deterministic cbBTC minute-bar strategy for agent-fun/bars-replay/v1."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars


USDC = 1_000_000
MIN_BARS_BEFORE_TRADING = 61
CORE_WEIGHT_BPS = 8_000
CORE_TAKE_PROFIT_BPS = 10_200
CORE_STOP_BPS = 9_920
CORE_TRAIL_BPS = 9_900
SCALP_SLICE = 60 * USDC
SCALP_TAKE_PROFIT_BPS = 10_030
SCALP_STOP_BPS = 9_985
SCALP_MAX_AGE = 10
SCALP_LOSS_LIMIT = 6 * USDC
MAX_SLIPPAGE_BPS = 200


class Strategy:
    def __init__(self):
        self.symbol = None
        self.closes = []
        self.previous_close = None
        self.seed_changes = []
        self.avg_gain_num = 0
        self.avg_loss_num = 0
        self.rsi_den = 1
        self.rsi_ready = False

        self.core_qty = 0
        self.core_cost = 0
        self.core_high = 0
        self.core_entry_seq = -1
        self.scalp_qty = 0
        self.scalp_cost = 0
        self.scalp_entry_seq = -1
        self.realized_scalp_loss = 0
        self.pending = {}

    def _record_close(self, close):
        if self.previous_close is not None:
            delta = close - self.previous_close
            gain = max(delta, 0)
            loss = max(-delta, 0)
            if not self.rsi_ready:
                self.seed_changes.append((gain, loss))
                if len(self.seed_changes) == 14:
                    self.avg_gain_num = sum(g for g, _ in self.seed_changes)
                    self.avg_loss_num = sum(l for _, l in self.seed_changes)
                    self.rsi_den = 14
                    self.rsi_ready = True
                    self.seed_changes.clear()
            else:
                self.avg_gain_num = 13 * self.avg_gain_num + gain * self.rsi_den
                self.avg_loss_num = 13 * self.avg_loss_num + loss * self.rsi_den
                self.rsi_den *= 14

        self.previous_close = close
        self.closes.append(close)
        if len(self.closes) > 61:
            del self.closes[0]

    def _rsi_at_most_50(self):
        if not self.rsi_ready:
            return False
        total = self.avg_gain_num + self.avg_loss_num
        # Treat a fully flat RSI window as 50, the neutral reading.
        return total == 0 or self.avg_gain_num <= self.avg_loss_num

    def _price_reaches_cost_multiple(self, state, close, qty, cost, multiple_bps):
        symbol_info = state.symbols[self.symbol]
        quote_scale = state.hello["capital"]["quote_scale"]
        amount_scale = 10 ** (symbol_info["qty_scale"] + symbol_info["price_scale"] - quote_scale)
        return close * qty * 10_000 >= cost * amount_scale * multiple_bps

    def _buy_order(self, state, batch, notional, leg):
        cid = f"{leg}-buy-{batch['seq']}"
        self.pending[cid] = {"kind": "buy", "leg": leg}
        return {
            "side": "buy",
            "client_id": cid,
            "symbol": self.symbol,
            "notional_quote_units": notional,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def _process_fills(self, state, batch, close):
        for fill in batch["fills"]:
            action = self.pending.pop(fill.get("client_id"), None)
            if action is None or fill.get("status") != "filled":
                continue

            fee = int(fill.get("fee_quote_units", "0"))
            gross = int(fill.get("notional_quote_units", "0"))
            filled_qty = int(fill.get("qty", "0"))

            if action["kind"] == "buy":
                cost = gross + fee
                if action["leg"] == "core":
                    self.core_qty += filled_qty
                    self.core_cost += cost
                    self.core_high = close
                    self.core_entry_seq = state.seq
                else:
                    self.scalp_qty += filled_qty
                    self.scalp_cost += cost
                    self.scalp_entry_seq = state.seq
                continue

            net = max(0, gross - fee)
            planned_qty = action["qty"]
            sold_qty = min(filled_qty, planned_qty)
            if planned_qty <= 0:
                continue

            for leg in ("core", "scalp"):
                part = action["legs"].get(leg)
                if part is None:
                    continue
                leg_qty = part["qty"]
                leg_cost = part["cost"]
                allocated_cost = leg_cost * sold_qty // planned_qty
                allocated_proceeds = net * leg_qty // planned_qty
                # Full-leg exits are used, so the common case removes the exact saved basis.
                if sold_qty >= planned_qty:
                    allocated_cost = leg_cost
                    allocated_proceeds = net * leg_qty // planned_qty
                if leg == "core":
                    self.core_qty = max(0, self.core_qty - min(leg_qty, sold_qty))
                    self.core_cost = max(0, self.core_cost - allocated_cost)
                    if self.core_qty == 0:
                        self.core_cost = 0
                        self.core_high = 0
                        self.core_entry_seq = -1
                else:
                    self.scalp_qty = max(0, self.scalp_qty - min(leg_qty, sold_qty))
                    self.scalp_cost = max(0, self.scalp_cost - allocated_cost)
                    self.realized_scalp_loss += max(0, allocated_cost - allocated_proceeds)
                    if self.scalp_qty == 0:
                        self.scalp_cost = 0
                        self.scalp_entry_seq = -1

    def on_batch(self, state, batch):
        if self.symbol is None:
            self.symbol = state.hello["symbols"][0]["symbol"]

        bar = next((item for item in batch["bars"] if item["symbol"] == self.symbol), None)
        close = int(bar["c"]) if bar is not None else None
        if close is not None:
            self._record_close(close)
        last_close = state.close(self.symbol)
        self._process_fills(state, batch, close if close is not None else (last_close or 0))

        if close is None:
            return []
        if self.core_qty:
            self.core_high = max(self.core_high, close)

        # The first 61 observed bars are reserved for the 60-bar return and RSI history.
        if state.seq < MIN_BARS_BEFORE_TRADING or state.warming_up:
            return []

        minimum = int(state.hello["fees"]["min_notional_quote_units"])
        position = state.positions.get(self.symbol)
        total_qty = position.qty if position else 0
        core_pending = any(p["kind"] == "buy" and p["leg"] == "core" for p in self.pending.values())
        scalp_pending = any(p["kind"] == "buy" and p["leg"] == "scalp" for p in self.pending.values())

        core_exit = self.core_qty > 0 and (
            self._price_reaches_cost_multiple(state, close, self.core_qty, self.core_cost, CORE_TAKE_PROFIT_BPS)
            or close * self.core_qty * 10_000 <= self.core_cost * 10 ** (
                state.symbols[self.symbol]["qty_scale"]
                + state.symbols[self.symbol]["price_scale"]
                - state.hello["capital"]["quote_scale"]
            ) * CORE_STOP_BPS
            or close * 10_000 <= self.core_high * CORE_TRAIL_BPS
        )
        scalp_age = state.seq - self.scalp_entry_seq if self.scalp_entry_seq >= 0 else 0
        scalp_exit = self.scalp_qty > 0 and (
            self._price_reaches_cost_multiple(state, close, self.scalp_qty, self.scalp_cost, SCALP_TAKE_PROFIT_BPS)
            or close * self.scalp_qty * 10_000 <= self.scalp_cost * 10 ** (
                state.symbols[self.symbol]["qty_scale"]
                + state.symbols[self.symbol]["price_scale"]
                - state.hello["capital"]["quote_scale"]
            ) * SCALP_STOP_BPS
            or scalp_age >= SCALP_MAX_AGE
        )

        if core_exit or scalp_exit:
            if any(action["kind"] == "sell" for action in self.pending.values()):
                return []
            legs = {}
            quantity = 0
            if core_exit:
                legs["core"] = {"qty": self.core_qty, "cost": self.core_cost}
                quantity += self.core_qty
            if scalp_exit:
                legs["scalp"] = {"qty": self.scalp_qty, "cost": self.scalp_cost}
                quantity += self.scalp_qty
            empties_position = quantity >= total_qty
            if quantity and (empties_position or state.value(self.symbol, quantity, close) >= minimum):
                cid = f"sell-{state.seq}"
                self.pending[cid] = {"kind": "sell", "legs": legs, "qty": quantity}
                return [{
                    "side": "sell",
                    "client_id": cid,
                    "symbol": self.symbol,
                    "qty": quantity,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }]
            return []

        core_value = state.value(self.symbol, self.core_qty, close)
        if not self.core_qty and not core_pending and len(self.closes) == 61:
            old_close = self.closes[0]
            momentum_ok = close * 10_000 >= old_close * 10_090
            if momentum_ok:
                target = state.equity * CORE_WEIGHT_BPS // 10_000
                desired = max(0, target - core_value)
                max_weight_room = state.weight_room(self.symbol)
                fee_bps = int(state.hello["fees"].get("fee_bps", 4))
                cash_room = state.cash * 10_000 // (10_000 + fee_bps)
                notional = min(desired, max_weight_room, cash_room)
                if notional >= minimum:
                    # Core takes priority over any scalp entry in this reply.
                    return [self._buy_order(state, batch, notional, "core")]

        # The requested $60 scalp slice cannot be sent: every buy must be at least $100.
        # Keep the guard explicit so the bot never produces a knowingly rejected dust buy.
        if (
            SCALP_SLICE >= minimum
            and self._rsi_at_most_50()
            and not self.scalp_qty
            and not scalp_pending
            and self.realized_scalp_loss < SCALP_LOSS_LIMIT
        ):
            notional = min(SCALP_SLICE, state.cash)
            if notional >= minimum:
                return [self._buy_order(state, batch, notional, "scalp")]

        return []


strategy = Strategy()


def on_batch(state, batch):
    return strategy.on_batch(state, batch)


if __name__ == "__main__":
    makefun_bars.run(on_batch)
