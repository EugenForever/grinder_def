"""Realtime price streamer for OKX Web3 dex-market tokens.

Run with:
    python core/okx_ws.py

Input format:
    - Multiple tokens separated by commas/whitespace
    - Optional alias: `ALIAS=0x...`
    - Optional chain hint: `chainId:0x...` or `ALIAS=chainId:0x...`

Requirements:
    pip install aiohttp
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import defaultdict
import itertools
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Optional, Sequence

import aiohttp


WS_URL = "wss://wsdexpri.okx.com/ws/v5/ipublic"
OKX_WS_ENDPOINTS = [
    "wss://wsdexpri.okx.com/ws/v5/ipublic",
    "wss://wsdexpri.okx.com:8443/ws/v5/ipublic",
    "wss://ws.okx.com/ws/v5/ipublic",
]
DEFAULT_CHAIN_ID = "56"
DEFAULT_TOKEN_ADDRESS = "0x0a8d6c86e1bce73fe4d0bd531e1a567306836ea5"
DEFAULT_LABEL = "COAI"

# Channels observed in DevTools for COAI.
# Channels observed in DevTools for COAI.
CANDLE_CHANNEL = "dex-token-candle1s"
MARKET_CHANNEL = "dex-market-v3"
KLINE_CHANNEL = "dex-market-kline-bs"

# Best-effort list of networks supported by OKX Web3 (strings to match API payloads).
AUTO_CHAIN_IDS = [
    "56",    # BNB Chain
    "1",     # Ethereum
    "137",   # Polygon PoS
    "42161", # Arbitrum One
    "10",    # Optimism
    "8453",  # Base
    "1101",  # Polygon zkEVM
    "43114", # Avalanche C-Chain
    "324",   # zkSync Era
    "250",   # Fantom
    "204",   # opBNB
    "59144", # Linea
    "1284",  # Moonbeam
    "81457", # Blast
    "501",   # Solana mainnet
    "607",   # The Open Network (TON)
]


@dataclass
class TokenSpec:
    token_address: str
    label: str
    token_name: Optional[str] = None


@dataclass
class TokenRequest:
    token_address: str
    label: str
    chain_id: Optional[str] = None


def canonical_token_address(address: str) -> str:
    addr = (address or "").strip()
    if addr.startswith("0x"):
        return addr.lower()
    return addr


def extract_token_address(payload: Dict[str, Any]) -> Optional[str]:
    """Pull `tokenAddress` from a websocket payload, if present."""

    arg = payload.get("arg")
    if isinstance(arg, dict):
        token_address = arg.get("tokenAddress")
        if isinstance(token_address, str):
            return canonical_token_address(token_address)
        extra_params = arg.get("extraParams")
        if isinstance(extra_params, str):
            try:
                parsed = json.loads(extra_params)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                extra_token = parsed.get("tokenAddress")
                if isinstance(extra_token, str):
                    return canonical_token_address(extra_token)

    data_field = payload.get("data")
    if isinstance(data_field, list):
        for item in data_field:
            if isinstance(item, dict):
                extra_token = item.get("tokenAddress")
                if isinstance(extra_token, str):
                    return canonical_token_address(extra_token)
    return None


def build_subscribe_messages(
    chain_id: str,
    token_addresses: Sequence[str],
) -> list[Dict[str, Any]]:
    normalized_tokens = [canonical_token_address(token) for token in token_addresses]

    market_args = [
        {
            "chainId": chain_id,
            "channel": MARKET_CHANNEL,
            "tokenAddress": token,
        }
        for token in normalized_tokens
    ]

    candle_args = [
        {
            "chainId": chain_id,
            "channel": CANDLE_CHANNEL,
            "tokenAddress": token,
        }
        for token in normalized_tokens
    ]

    messages: list[Dict[str, Any]] = []
    if market_args:
        messages.append({"op": "subscribe", "args": market_args})
    if candle_args:
        messages.append({"op": "subscribe", "args": candle_args})

    for token in normalized_tokens:
        extra = json.dumps(
            {
                "chainId": chain_id,
                "tokenAddress": token,
                "fromAddressTags": [],
                "bar": "1s",
            }
        )
        messages.append(
            {
                "op": "subscribe",
                "args": [
                    {
                        "channel": KLINE_CHANNEL,
                        "extraParams": extra,
                    }
                ],
            }
        )

    return messages


class PriceStream:
    """Handles websocket lifecycle and price updates for one chain."""

    def __init__(
        self,
        *,
        chain_id: str,
        tokens: Sequence[TokenSpec],
        on_price: Optional[Callable[[TokenSpec, float, str, str, Optional[float]], None]] = None,
    ) -> None:
        if not tokens:
            raise ValueError("PriceStream requires at least one token")

        self.chain_id = chain_id
        self.tokens = list(tokens)
        self._token_map: Dict[str, TokenSpec] = {
            canonical_token_address(token.token_address): token for token in self.tokens
        }
        self._last_price: Dict[str, float] = {}
        self._on_price = on_price
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._stop_requested = False
        self._current_ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._endpoint_cycle = itertools.cycle(OKX_WS_ENDPOINTS)
        self._current_endpoint = next(self._endpoint_cycle)

    def _rotate_endpoint(self) -> None:
        self._current_endpoint = next(self._endpoint_cycle)

    async def run(self) -> None:
        token_labels = ", ".join(token.label for token in self.tokens)
        logging.debug(
            "Starting stream on chain %s for tokens: %s", self.chain_id, token_labels
        )

        self._loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()

        backoff = 1.0
        while not self._stop_requested:
            try:
                await self._consume_once()
                backoff = 1.0  # reset after a clean exit
            except asyncio.CancelledError:
                raise
            except aiohttp.WSServerHandshakeError as exc:
                logging.warning(
                    "WebSocket handshake failed (%s) on %s", exc, self._current_endpoint
                )
                self._rotate_endpoint()
            except Exception as exc:  # pragma: no cover - debug logging path
                logging.warning("WebSocket error: %s", exc, exc_info=True)
                self._rotate_endpoint()
            if self._stop_requested:
                break
            logging.debug(
                "Reconnecting to chain %s in %.1fs", self.chain_id, backoff
            )
            if self._stop_event:
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)

    async def _consume_once(self) -> None:
        timeout = aiohttp.ClientTimeout(total=None)
        endpoint = self._current_endpoint
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.ws_connect(endpoint, heartbeat=20) as ws:
                self._current_ws = ws
                await self._subscribe(ws)
                async for msg in ws:
                    if self._stop_requested:
                        break
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        await self._handle_message(msg.data)
                    elif msg.type == aiohttp.WSMsgType.ERROR:
                        raise msg.data or RuntimeError("WebSocket error message")
                    elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING):
                        return
        self._current_ws = None

    async def _subscribe(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        for msg in self._subscribe_messages():
            await ws.send_json(msg)
            logging.debug("Sent subscribe: %s", msg)

    async def _handle_message(self, raw: str) -> None:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            logging.debug("Non-JSON payload: %r", raw)
            return

        channel = self._extract_channel(payload)
        if not channel:
            return

        token = self._extract_token(payload)
        if not token:
            return

        data = payload.get("data")
        if not data:
            return

        if channel == CANDLE_CHANNEL:
            self._process_candle_rows(token, data)
        elif channel == MARKET_CHANNEL:
            self._process_market_rows(token, data)
        elif channel == KLINE_CHANNEL:
            self._process_candle_rows(token, data)

    @staticmethod
    def _extract_channel(payload: Dict[str, Any]) -> str | None:
        arg = payload.get("arg")
        if isinstance(arg, dict):
            return arg.get("channel")
        return None

    def _extract_token(self, payload: Dict[str, Any]) -> Optional[TokenSpec]:
        token_address = extract_token_address(payload)
        if not token_address:
            return None
        return self._token_map.get(canonical_token_address(token_address))

    def _process_candle_rows(self, token: TokenSpec, rows: Iterable[Iterable[Any]]) -> None:
        for row in rows:
            try:
                close_str = row[4]
                close_price = float(close_str)
            except (IndexError, TypeError, ValueError):
                logging.debug("Unexpected candle payload: %r", row)
                continue
            self._print_price(token, close_price, source="candle1s")

    def _process_market_rows(self, token: TokenSpec, rows: Iterable[Any]) -> None:
        for row in rows:
            price = self._extract_market_price(row)
            if price is None:
                logging.debug("Unexpected market payload: %r", row)
                continue
            
            liquidity = None
            if isinstance(row, dict):
                liq_val = row.get("liquidity")
                if liq_val is not None:
                    try:
                        liquidity = float(liq_val)
                    except (TypeError, ValueError):
                        pass

            self._print_price(token, price, source="market", liquidity=liquidity)

    def _subscribe_messages(self) -> list[Dict[str, Any]]:
        token_addresses = [token.token_address for token in self.tokens]
        return build_subscribe_messages(self.chain_id, token_addresses)

    @staticmethod
    def _extract_market_price(row: Any) -> float | None:
        if isinstance(row, dict):
            for key in ("lastPrice", "price", "closePrice"):
                val = row.get(key)
                if val is not None:
                    try:
                        return float(val)
                    except (TypeError, ValueError):
                        continue
        return None

    def _print_price(self, token: TokenSpec, price: float, *, source: str, liquidity: Optional[float] = None) -> None:
        address_key = canonical_token_address(token.token_address)
        last_price = self._last_price.get(address_key)
        
        # We still want to call on_price if liquidity changed or price changed
        if last_price == price and liquidity is None:
            return
            
        self._last_price[address_key] = price
        if self._on_price:
            try:
                self._on_price(token, price, source, self.chain_id, liquidity)
            except Exception:  # pragma: no cover - defensive
                logging.exception("Price callback failure for %s", token.label)
        else:
            liq_str = f", liq: {liquidity}" if liquidity else ""
            print(f"[{self.chain_id}] {token.label} price ({source}): {price}{liq_str}")

    def request_stop(self) -> None:
        self._stop_requested = True
        loop = self._loop
        stop_event = self._stop_event
        if loop and stop_event:
            loop.call_soon_threadsafe(stop_event.set)

        ws = self._current_ws
        if loop and ws and not ws.closed:
            loop.call_soon_threadsafe(lambda: asyncio.create_task(ws.close()))


async def detect_chain_id(token_address: str, *, timeout: float = 20.0) -> Optional[str]:
    """Try to find a matching chain by probing known IDs.

    Returns the detected chain_id as a string, or None if not found.
    """

    per_chain_timeout = max(timeout / max(len(AUTO_CHAIN_IDS), 1), 1.0)
    timeout_config = aiohttp.ClientTimeout(total=None)
    async with aiohttp.ClientSession(timeout=timeout_config) as session:
        target_token = canonical_token_address(token_address)

        for chain_id in AUTO_CHAIN_IDS:
            try:
                async with session.ws_connect(WS_URL, heartbeat=20) as ws:
                    for msg in build_subscribe_messages(chain_id, [target_token]):
                        await ws.send_json(msg)

                    if await _await_token_data(
                        ws, chain_id, target_token, per_chain_timeout
                    ):
                        return chain_id
            except Exception as exc:  # pragma: no cover - diagnostics only
                logging.debug("Chain detection error for %s: %s", chain_id, exc)

    return None


async def _await_token_data(
    ws: aiohttp.ClientWebSocketResponse,
    chain_id: str,
    token_address: str,
    timeout: float,
) -> bool:
    """Wait for actual data for the given chain within timeout seconds."""

    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(timeout, 0.5)

    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return False

        try:
            message = await asyncio.wait_for(ws.receive(), timeout=remaining)
        except asyncio.TimeoutError:
            return False

        if message.type == aiohttp.WSMsgType.ERROR:
            raise message.data or RuntimeError("WebSocket error during detection")
        if message.type != aiohttp.WSMsgType.TEXT:
            if message.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING):
                return False
            continue

        try:
            payload = json.loads(message.data)
        except json.JSONDecodeError:
            continue

        arg = payload.get("arg")
        if not isinstance(arg, dict) or arg.get("chainId") != chain_id:
            continue

        payload_token = extract_token_address(payload)
        if payload_token and payload_token != token_address:
            continue

        if payload.get("data"):
            return True

        if payload.get("event") == "error":
            return False


def parse_token_entries(user_input: str) -> list[TokenRequest]:
    if not user_input.strip():
        return []

    entries = [part.strip() for part in re.split(r"[\s,]+", user_input) if part.strip()]
    requests: list[TokenRequest] = []

    for entry in entries:
        alias: Optional[str] = None
        value = entry

        if "=" in value:
            alias_part, _, remainder = value.partition("=")
            alias = alias_part.strip() or None
            value = remainder.strip()

        chain_id: Optional[str] = None
        if ":" in value:
            chain_part, _, remainder = value.partition(":")
            if remainder:
                chain_id = chain_part.strip() or None
                value = remainder.strip()

        if not value:
            continue

        raw_address = value
        token_address = canonical_token_address(raw_address)
        label = alias or raw_address

        requests.append(
            TokenRequest(
                token_address=token_address,
                label=label,
                chain_id=chain_id,
            )
        )

    return requests


def apply_default_chain(requests: list[TokenRequest], default_chain: str) -> None:
    for request in requests:
        if not request.chain_id:
            request.chain_id = default_chain


def build_streamers(requests: Sequence[TokenRequest]) -> list[PriceStream]:
    tokens_by_chain: defaultdict[str, list[TokenSpec]] = defaultdict(list)

    for request in requests:
        chain_id = request.chain_id
        if not chain_id:
            logging.info("Detecting chain ID for %s...", request.label)
            detected = asyncio.run(detect_chain_id(request.token_address))
            if detected:
                logging.info("Detected chain ID %s for %s", detected, request.label)
                chain_id = detected
            else:
                logging.warning(
                    "Could not detect chain automatically for %s.", request.label
                )
                manual_chain = input(
                    f"Enter chain ID for {request.label} (press Enter for default {DEFAULT_CHAIN_ID}): "
                ).strip()
                chain_id = manual_chain or DEFAULT_CHAIN_ID

        tokens_by_chain[chain_id].append(
            TokenSpec(
                token_address=request.token_address,
                label=request.label,
                token_name=request.label,
            )
        )

    return [
        PriceStream(chain_id=chain_id, tokens=token_list)
        for chain_id, token_list in tokens_by_chain.items()
    ]


async def run_streamers(streamers: Sequence[PriceStream]) -> None:
    tasks = [asyncio.create_task(streamer.run()) for streamer in streamers]
    try:
        await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        raise
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(message)s")
    try:
        raw_tokens = input(
            "Enter token contract addresses (comma/space separated, optional alias= or chainId:address): "
        ).strip()

        token_requests = parse_token_entries(raw_tokens)
        if not token_requests:
            token_requests = [
                TokenRequest(
                    token_address=DEFAULT_TOKEN_ADDRESS,
                    label=DEFAULT_LABEL,
                    chain_id=DEFAULT_CHAIN_ID,
                )
            ]

        default_chain_input = input(
            "Default chain ID for tokens without hint (press Enter to auto-detect/ask): "
        ).strip()

        if default_chain_input:
            apply_default_chain(token_requests, default_chain_input)

        streamers = build_streamers(token_requests)
        if not streamers:
            logging.warning("No tokens to monitor.")
        else:
            summary_parts: list[str] = []
            for streamer in streamers:
                for token in streamer.tokens:
                    summary_parts.append(f"{token.label}@{streamer.chain_id}")
            summary = ", ".join(summary_parts)
            logging.info("Starting price streams: %s", summary)

            asyncio.run(run_streamers(streamers))
    except KeyboardInterrupt:
        pass

