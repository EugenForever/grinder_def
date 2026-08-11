"""Manage OKX Web3 DEX price streams grouped by chain."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections import defaultdict
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Sequence

from core.okx_ws import PriceStream, TokenSpec

logger = logging.getLogger(__name__)


CHAIN_NAME_TO_ID = {
    "bsc": "56",
    "bnb": "56",
    "bnb chain": "56",
    "binance smart chain": "56",
    "base": "8453",
    "ethereum": "1",
    "eth": "1",
    "erc20": "1",
    "arbitrum": "42161",
    "arbitrum one": "42161",
    "polygon": "137",
    "matic": "137",
    "optimism": "10",
    "op": "10",
    "avax": "43114",
    "avalanche": "43114",
    "fantom": "250",
    "ftm": "250",
    "linea": "59144",
    "zksync": "324",
    "zksync era": "324",
    "moonbeam": "1284",
    "blast": "81457",
    "opbnb": "204",
    "sol": "501",
    "solana": "501",
    "solana mainnet": "501",
    "ton": "607",
    "the open network": "607",
}

SOLANA_ADDRESS_CHARS = set("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz")


@dataclass(frozen=True)
class DexToken:
    name: str
    address: str
    chain_hint: Optional[str]


class DexWebsocketManager:
    """Create and maintain one PriceStream per chain with shared callbacks."""

    def __init__(self, on_price: Callable[[str, str, float, str, Optional[float]], None]) -> None:
        self._on_price = on_price
        self._streams: Dict[str, Dict[str, object]] = {}
        self._lock = threading.Lock()

    def start(self, tokens: Iterable[DexToken]) -> None:
        grouped = self._group_tokens(tokens)
        with self._lock:
            # Stop chains that are no longer needed
            for chain_id in list(self._streams.keys()):
                if chain_id not in grouped:
                    self._stop_chain(chain_id)

            # Start or refresh required chains
            for chain_id, specs in grouped.items():
                if not specs:
                    continue
                current = self._streams.get(chain_id)
                if current and self._same_tokens(current["stream"], specs):
                    continue
                if current:
                    self._stop_chain(chain_id)
                self._start_chain(chain_id, specs)

    def stop(self) -> None:
        with self._lock:
            for chain_id in list(self._streams.keys()):
                self._stop_chain(chain_id)

    # -- internal helpers -------------------------------------------------

    def _start_chain(self, chain_id: str, specs: Sequence[TokenSpec]) -> None:
        stream = PriceStream(
            chain_id=chain_id,
            tokens=specs,
            on_price=self._make_callback(),
        )
        thread = threading.Thread(
            target=self._run_stream,
            args=(chain_id, stream),
            name=f"dex-ws-{chain_id}",
            daemon=True,
        )
        self._streams[chain_id] = {"stream": stream, "thread": thread, "tokens": specs}
        thread.start()
        logger.debug(
            "Started DEX websocket for chain %s (%d tokens)", chain_id, len(specs)
        )

    def _stop_chain(self, chain_id: str) -> None:
        info = self._streams.pop(chain_id, None)
        if not info:
            return

        stream: PriceStream = info["stream"]  # type: ignore[assignment]
        thread: threading.Thread = info["thread"]  # type: ignore[assignment]
        stream.request_stop()
        if thread.is_alive():
            thread.join(timeout=5)
        logger.debug("Stopped DEX websocket for chain %s", chain_id)

    def _run_stream(self, chain_id: str, stream: PriceStream) -> None:
        try:
            asyncio.run(stream.run())
        except Exception:  # pragma: no cover - defensive logging
            logger.exception("DEX stream crashed for chain %s", chain_id)

    def _group_tokens(self, tokens: Iterable[DexToken]) -> Dict[str, List[TokenSpec]]:
        tokens_by_chain: Dict[str, List[TokenSpec]] = defaultdict(list)

        for token in tokens:
            address = (token.address or "").strip()
            if not address:
                continue

            normalized_address = address.lower() if address.startswith("0x") else address
            chain_id = self._resolve_chain_id(token.chain_hint, normalized_address)
            if not chain_id:
                logger.debug("Skip token %s: unsupported chain %s", token.name, token.chain_hint)
                continue

            spec = TokenSpec(
                token_address=normalized_address,
                label=token.name or normalized_address,
                token_name=token.name or normalized_address,
            )
            tokens_by_chain[chain_id].append(spec)

        return tokens_by_chain

    @staticmethod
    def _looks_like_solana_address(token_address: str) -> bool:
        length = len(token_address)
        if length < 32 or length > 44:
            return False
        return all(char in SOLANA_ADDRESS_CHARS for char in token_address)

    def _resolve_chain_id(self, chain_hint: Optional[str], token_address: str) -> Optional[str]:
        if chain_hint:
            chain_id = CHAIN_NAME_TO_ID.get(chain_hint.strip().lower())
            if chain_id:
                return chain_id

        token_address = token_address.strip()
        if not token_address:
            return None

        if token_address.startswith("0x"):
            # Default to BSC if chain is unknown but address looks EVM-based.
            return "56"

        if self._looks_like_solana_address(token_address):
            return CHAIN_NAME_TO_ID.get("solana")

        if token_address.upper().startswith("EQ"):
            return CHAIN_NAME_TO_ID.get("the open network")

        return None

    def _same_tokens(self, stream_obj: object, specs: Sequence[TokenSpec]) -> bool:
        if not isinstance(stream_obj, PriceStream):
            return False
        current_addresses = {token.token_address for token in stream_obj.tokens}
        new_addresses = {token.token_address for token in specs}
        return current_addresses == new_addresses

    def _make_callback(self) -> Callable[[TokenSpec, float, str, str, Optional[float]], None]:
        def _callback(token: TokenSpec, price: float, source: str, chain_id: str, liquidity: Optional[float] = None) -> None:
            token_name = token.token_name or token.label
            try:
                self._on_price(token_name, chain_id, price, source, liquidity)
            except Exception:  # pragma: no cover - defensive
                logger.exception("DEX price callback error for %s", token_name)

        return _callback

