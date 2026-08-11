import threading
from PyQt5.QtCore import QObject, pyqtSignal
from universal_ladder.core.workers import DataSignals, MEXCWorker, BinanceWorker, OKXWorker, BybitWorker, GateWorker, BitgetWorker
from universal_ladder.core.workers import PrivateWSWorker, BinancePrivateWSWorker, OKXPrivateWSWorker, BybitPrivateWSWorker, BitgetPrivateWSWorker, GatePrivateWSWorker

class MainDataManager(QObject):
    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(MainDataManager, cls).__new__(cls)
                cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized: return
        super().__init__()
        self.public_workers = {} # symbol -> {exchange: worker}
        self.public_signals = {} # symbol -> DataSignals
        self.ref_counts = {}     # symbol -> count
        
        self.private_workers = {} # exchange -> worker
        self.balances = {} # exchange -> float
        self.config = {}
        self._initialized = True

    def set_config(self, config):
        self.config = config

    def get_public_signals(self, symbol):
        """Returns the shared DataSignals object for a symbol, starting workers if needed."""
        symbol = symbol.upper()
        with self._lock:
            if symbol not in self.public_signals:
                signals = DataSignals()
                self.public_signals[symbol] = signals
                self.public_workers[symbol] = {
                    'mexc': MEXCWorker(symbol, signals),
                    'binance': BinanceWorker(symbol, signals),
                    'okx': OKXWorker(symbol, signals),
                    'bybit': BybitWorker(symbol, signals),
                    'gate': GateWorker(symbol, signals),
                    'bitget': BitgetWorker(symbol, signals)
                }
                for w in self.public_workers[symbol].values():
                    w.start()
                self.ref_counts[symbol] = 0
                print(f"[DataManager] Started collectors for {symbol}")
            
            self.ref_counts[symbol] += 1
            return self.public_signals[symbol]

    def release_public_signals(self, symbol):
        """Decrements reference count and stops workers for a symbol if no one is watching."""
        symbol = symbol.upper()
        with self._lock:
            if symbol in self.ref_counts:
                self.ref_counts[symbol] -= 1
                if self.ref_counts[symbol] <= 0:
                    print(f"[DataManager] Stopping collectors for {symbol} (No active widgets)")
                    workers = self.public_workers.pop(symbol, {})
                    for w in workers.values():
                        w.stop()
                    self.public_signals.pop(symbol, None)
                    self.ref_counts.pop(symbol, None)

    def get_private_worker(self, exchange, api_key, secret_key, symbol, passphrase=None):
        """Returns or starts a shared private worker for an exchange."""
        exchange = exchange.upper()
        with self._lock:
            if exchange not in self.private_workers:
                worker = None
                if exchange == "MEXC":
                    worker = PrivateWSWorker(api_key, secret_key, symbol)
                elif exchange == "BINANCE":
                    worker = BinancePrivateWSWorker(api_key, secret_key, symbol)
                elif exchange == "OKX":
                    worker = OKXPrivateWSWorker(api_key, secret_key, passphrase, symbol)
                elif exchange == "BYBIT":
                    worker = BybitPrivateWSWorker(api_key, secret_key, symbol)
                elif exchange == "BITGET":
                    worker = BitgetPrivateWSWorker(api_key, secret_key, passphrase, symbol)
                elif exchange == "GATE":
                    worker = GatePrivateWSWorker(api_key, secret_key, symbol)
                
                if worker:
                    worker.balance_updated.connect(lambda b, e=exchange: self._update_balance(e, b))
                    worker.start()
                    self.private_workers[exchange] = worker
                    print(f"[DataManager] Started Private Worker for {exchange}")
            
            return self.private_workers.get(exchange)

    def _update_balance(self, exchange, balance):
        self.balances[exchange] = balance

    def get_last_balance(self, exchange):
        """Returns the last known balance for an exchange."""
        return self.balances.get(exchange.upper(), 0.0)
