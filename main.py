"""cbBTC 4-hour scalp bot (agent-fun/bars-replay/v1).

The race is 240 one-minute bars and the bar for a prize is at least 20
filled trades, so the bot is built around the cheapest possible way to
buy those 20 trades, plus one sized swing per 240-bar stretch for the
upside. Nothing here tries to predict the next minute: at this scale
every 1-minute signal we measured has a flat or negative forward drift,
so the design spends as little as possible on the forced trades and
keeps the one big trade small enough to survive a wrong call.

Two legs, both long-only, at most one open position:

1. SCALP (the 20-trade tax). Small $105 lots, bought only on a tiny
   3-bar up-tick (between +0.03% and +0.20% -- never chasing a spike
   that already ran), at most 3 open at once and at least 3 bars apart.
   Each lot leaves at +0.25%, at -0.15%, or after 12 bars, whichever
   comes first. Scalp buying stops once 20 orders have filled: the
   leg exists to clear the guardrail, not to trade all day.
2. RIDE (the upside). Once per 240 bars, when the trailing 60-bar
   return tops +1.20% and the 10-bar EMA sits above the 60-bar EMA,
   buy 85% of cash. The lot leaves at +1.50%, at -0.50%, or after 240
   bars. One ride per 240 bars caps what a wrong call can cost.

Pace guard: past bar 200, if fewer than 18 orders have filled, scalp
lots may also be bought on any flat-or-up bar (3-bar return >= 0),
up to bar 220, so the count reaches 20 with room for the lots to exit.

Cover: if no order has ever filled by bar 300 (only reachable on the
24-hour dev window, never inside a 240-bar race), buy a fixed $25 and
leave at +/-0.40% or after 30 bars, so a flat day still clears the
>=1-trade condition instead of scoring exactly zero.

Standard library only, no network, no clock, no environment reads: the
bot is a pure function of the bars it has been sent, so two runs on
the same data send the same orders. All bar arithmetic uses the batch
sequence number; fill timestamps are never used as bar indices.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

ASSET = "CBBTC"
MAX_SLIP_BPS = 10_000

# Scalp leg (all sizes in quote units; $1 = 1_000_000).
SCALP_SIZE = 105_000_000
SCALP_LO = 0.0003
SCALP_HI = 0.002
SCALP_TP = 0.0025
SCALP_SL = 0.0015
SCALP_HOLD = 12
SCALP_GAP = 3
SCALP_MAX_OPEN = 3
SCALP_TRADE_CAP = 20

# Pace guard (eligibility backstop).
PACE_FROM = 200
PACE_NEED = 18
PACE_UNTIL = 220

# Ride leg.
RIDE_R60 = 0.012
RIDE_FRAC_NUM = 85
RIDE_FRAC_DEN = 100
RIDE_TP = 0.015
RIDE_SL = 0.005
RIDE_HOLD = 240
RIDE_COOL = 30
RIDE_BLOCK = 240

# Cover leg (dev-window safety net only).
COVER_SIZE = 25_000_000
COVER_FROM = 300
COVER_TP = 0.004
COVER_SL = 0.004
COVER_HOLD = 30


class ScalpRace:
    def __init__(self):
        self.closes = []
        self.ema_fast = None
        self.ema_slow = None
        self.lots = []  # {"qty","entry","kind","born"} in fill order
        self.awaiting = {}  # client_id -> kind, for buys sent last batch
        self.selling = {}  # client_id -> lot, for sells sent last batch
        self.filled = 0  # filled orders seen (buys + sells)
        self.last_ride_block = -1
        self.last_ride_exit = -10 ** 9
        self.last_scalp_bar = -10 ** 9
        self.ever_bought = False

    def _ema(self, prev, price, n):
        k = 2.0 / (n + 1)
        return price if prev is None else prev + k * (price - prev)

    def _fold_fills(self, state, batch):
        """Apply this batch's fills to the lot book before deciding."""
        for fill in batch.get("fills", []):
            cid = fill.get("client_id")
            if fill.get("status") != "filled":
                self.awaiting.pop(cid, None)
                self.selling.pop(cid, None)
                continue
            self.filled += 1
            if fill.get("side") == "buy":
                kind = self.awaiting.pop(cid, None)
                if kind is None:
                    continue
                qty = int(fill["qty"])
                price = int(fill["price"]) / float(
                    10 ** state.symbols[ASSET]["price_scale"])
                if qty > 0:
                    self.lots.append({"qty": qty, "entry": price,
                                      "kind": kind, "born": state.seq})
                    self.ever_bought = True
            else:
                lot = self.selling.pop(cid, None)
                if lot is None:
                    continue
                qty = int(fill["qty"])
                lot["qty"] -= qty
                if lot["qty"] <= 0:
                    self.lots = [x for x in self.lots if x is not lot]
                if lot["kind"] == "ride" and ASSET not in state.positions:
                    self.last_ride_exit = state.seq

    def _ret(self, k):
        i = len(self.closes) - 1
        if i < k:
            return None
        return self.closes[i] / self.closes[i - k] - 1.0

    def _oldest(self, kind):
        for lot in self.lots:
            if lot["kind"] == kind:
                return lot
        return None

    def _sellable(self, state, lot):
        """True if selling this lot now clears the $100 minimum or
        empties the whole position."""
        holding = state.positions.get(ASSET)
        if holding is None or holding.qty <= 0:
            return False
        qty = min(lot["qty"], holding.qty)
        if qty >= holding.qty:
            return True
        return state.value(ASSET, qty) >= 100_000_000

    def _sell(self, state, lot):
        holding = state.positions.get(ASSET)
        if holding is None or holding.qty <= 0:
            return None
        qty = min(lot["qty"], holding.qty)
        cid = state.client_id()
        self.selling[cid] = lot
        return {"side": "sell", "symbol": ASSET, "qty": qty,
                "max_slippage_bps": MAX_SLIP_BPS, "client_id": cid}

    def _buy(self, state, amount, kind):
        room = state.weight_room(ASSET)
        if room < amount:
            amount = room
        if amount < int(state.hello["fees"]["min_notional_quote_units"]):
            return None
        cid = state.client_id()
        self.awaiting[cid] = kind
        return {"side": "buy", "symbol": ASSET,
                "notional_quote_units": amount,
                "max_slippage_bps": MAX_SLIP_BPS, "client_id": cid}

    def on_batch(self, state, batch):
        self._fold_fills(state, batch)
        close = state.close(ASSET)
        if close is None:
            return []
        price = close / float(10 ** state.symbols[ASSET]["price_scale"])
        self.closes.append(price)
        self.ema_fast = self._ema(self.ema_fast, price, 10)
        self.ema_slow = self._ema(self.ema_slow, price, 60)
        if state.warming_up:
            return []

        seq = state.seq
        age = lambda lot: seq - lot["born"]  # noqa: E731

        # --- exits: oldest lot of each kind first ---
        ride = self._oldest("ride")
        if ride is not None and (
                price >= ride["entry"] * (1.0 + RIDE_TP)
                or price <= ride["entry"] * (1.0 - RIDE_SL)
                or age(ride) >= RIDE_HOLD):
            if self._sellable(state, ride):
                return [self._sell(state, ride)]
        cover = self._oldest("cover")
        if cover is not None and (
                price >= cover["entry"] * (1.0 + COVER_TP)
                or price <= cover["entry"] * (1.0 - COVER_SL)
                or age(cover) >= COVER_HOLD):
            if self._sellable(state, cover):
                return [self._sell(state, cover)]
        scalp = self._oldest("scalp")
        if scalp is not None and (
                price >= scalp["entry"] * (1.0 + SCALP_TP)
                or price <= scalp["entry"] * (1.0 - SCALP_SL)
                or age(scalp) >= SCALP_HOLD):
            if self._sellable(state, scalp):
                return [self._sell(state, scalp)]

        # --- entries ---
        r60 = self._ret(60)
        if (ride is None and r60 is not None and r60 > RIDE_R60
                and self.ema_fast > self.ema_slow
                and seq - self.last_ride_exit >= RIDE_COOL
                and seq // RIDE_BLOCK != self.last_ride_block
                and state.cash >= 100_000_000):
            amount = state.cash * RIDE_FRAC_NUM // RIDE_FRAC_DEN
            order = self._buy(state, amount, "ride")
            if order is not None:
                self.last_ride_block = seq // RIDE_BLOCK
                return [order]
        if not self.ever_bought and len(self.closes) >= COVER_FROM:
            order = self._buy(state, COVER_SIZE, "cover")
            if order is not None:
                return [order]
        n_scalp = sum(1 for x in self.lots if x["kind"] == "scalp")
        if (n_scalp < SCALP_MAX_OPEN and state.cash >= SCALP_SIZE
                and seq - self.last_scalp_bar >= SCALP_GAP
                and self.filled < SCALP_TRADE_CAP):
            r3 = self._ret(3)
            pacing = (PACE_FROM <= seq <= PACE_UNTIL
                      and self.filled < PACE_NEED)
            if pacing:
                if r3 is not None and r3 >= 0.0:
                    order = self._buy(state, SCALP_SIZE, "scalp")
                    if order is not None:
                        self.last_scalp_bar = seq
                        return [order]
            elif (r3 is not None and SCALP_LO < r3 < SCALP_HI):
                order = self._buy(state, SCALP_SIZE, "scalp")
                if order is not None:
                    self.last_scalp_bar = seq
                    return [order]
        return []


makefun_bars.run(ScalpRace().on_batch)
