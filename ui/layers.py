from collections import OrderedDict
import time
import math
from datetime import datetime
from PyQt5.QtWidgets import QWidget, QMenu
from PyQt5.QtCore import Qt, QRect, QRectF, QPointF
from PyQt5.QtGui import QFont, QColor, QPainter, QPen, QBrush, QFontMetrics

from utils.helpers import format_value, quantize, format_price
from utils.constants import COLOR_BUY, COLOR_SELL, COLOR_BG

class ResourceCache:
    """Module-level cache for QFont/QColor/QPen objects to avoid per-frame allocations."""
    _fonts = {}
    _colors = {}
    _pens = {}

    @classmethod
    def get_font(cls, family, size, bold=False):
        key = (family, size, bold)
        if key not in cls._fonts:
            f = QFont(family, size)
            if bold: f.setBold(True)
            cls._fonts[key] = f
        return cls._fonts[key]

    @classmethod
    def get_color(cls, r, g, b, a=255, lighter=0, darker=0):
        key = (r, g, b, a, lighter, darker)
        if key not in cls._colors:
            if isinstance(r, str):
                c = QColor(r)
            else:
                c = QColor(r, g, b, a)
            
            if a != 255: c.setAlpha(a)
            if lighter > 0: c = c.lighter(lighter)
            if darker > 0: c = c.darker(darker)
            cls._colors[key] = c
        return cls._colors[key]

    @classmethod
    def get_qcolor(cls, qcolor_or_str, a=255):
        """Cache a QColor by its rgba value."""
        if isinstance(qcolor_or_str, str):
            key = (qcolor_or_str, a)
            if key not in cls._pens:
                c = QColor(qcolor_or_str); c.setAlpha(a)
                cls._pens[key] = c
            return cls._pens[key]
        c = QColor(qcolor_or_str); c.setAlpha(a)
        return c

class ClusterBar:
    def __init__(self, timestamp):
        self.timestamp = timestamp
        self.volumes = {} # price -> {'buy': vol, 'sell': vol}
        self.max_vol = 0
        self.total_buy = 0
        self.total_sell = 0
        self._cache_step = None
        self._cache_data = {} # bucket_price -> {'buy': v, 'sell': v}

    def add_trade(self, price, vol, side):
        if price not in self.volumes:
            self.volumes[price] = {'buy': 0, 'sell': 0}
        
        if side == 1: # Buy / Long
            self.volumes[price]['buy'] += vol
            self.total_buy += vol
        else: # Sell / Short
            self.volumes[price]['sell'] += vol
            self.total_sell += vol
        
        v = self.volumes[price]['buy'] + self.volumes[price]['sell']
        if v > self.max_vol:
            self.max_vol = v
        self._cache_step = None # Invalidate cache

    def get_bucketed(self, step):
        if self._cache_step == step:
            return self._cache_data
        
        new_cache = {}
        for p, v in self.volumes.items():
            b_p = round(p / step) * step
            if b_p not in new_cache:
                new_cache[b_p] = {'buy': 0, 'sell': 0}
            new_cache[b_p]['buy'] += v['buy']
            new_cache[b_p]['sell'] += v['sell']
        
        self._cache_data = new_cache
        self._cache_step = step
        return self._cache_data

class ClusterManager:
    def __init__(self, timeframe_sec=300): # 5 min default
        self.timeframe = timeframe_sec
        self.bars = [] # List of ClusterBar
        self.max_bars = 40 # Keep more history
        self.trade_history = [] # List of (timestamp, price, vol, side)

    def clear(self):
        self.bars = []
        self.trade_history = []

    def set_timeframe(self, sec):
        if self.timeframe == sec: return
        self.timeframe = sec
        self.bars = []
        sorted_history = sorted(self.trade_history, key=lambda x: x[0])
        for ts, p, v, s in sorted_history:
            self._process_single(ts, p, v, s)

    def add_trade(self, t):
        try:
            price = float(t.get('p', 0))
            vol = float(t.get('v', 0))
            side = int(t.get('T', t.get('S', 1)))
            ts = int(t.get('t', time.time()*1000) / 1000)
            
            self.trade_history.append((ts, price, vol, side))
            if len(self.trade_history) > 50000:
                 self.trade_history = self.trade_history[-40000:]
            
            self._process_single(ts, price, vol, side)
        except Exception as e:
            print(f"[ClusterManager(workspace)] add_trade error: {e}")

    def _process_single(self, ts, p, v, side):
        bar_ts = (ts // self.timeframe) * self.timeframe
        
        target_bar = None
        if self.bars and self.bars[-1].timestamp == bar_ts:
            target_bar = self.bars[-1]
        else:
            for b in reversed(self.bars):
                if b.timestamp == bar_ts:
                    target_bar = b
                    break
                    
        if not target_bar:
            target_bar = ClusterBar(bar_ts)
            self.bars.append(target_bar)
            self.bars.sort(key=lambda x: x.timestamp)
            if len(self.bars) > self.max_bars:
                self.bars.pop(0)
                
        target_bar.add_trade(p, v, side)

class ClusterLayer(QWidget):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.setMinimumWidth(0)
        self._font = QFont("Consolas", 8, QFont.Bold)
        self._color_header = QColor(150, 150, 150)
        self._time_cache = OrderedDict() # bar.timestamp -> string
        self._MAX_TIME_CACHE = 200

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.setStyleSheet("QMenu { background: #222; color: #fff; border: 1px solid #444; } QMenu::item:selected { background: #444; }")
        
        tfs = [
            ("1 Minute", 60),
            ("5 Minutes", 300),
            ("15 Minutes", 900),
            ("1 Hour", 3600)
        ]
        
        actions = []
        for label, sec in tfs:
            act = menu.addAction(f"{label} {'(Current)' if self.manager.timeframe == sec else ''}")
            actions.append((act, sec))
            
        action = menu.exec_(self.mapToGlobal(event.pos()))
        for act, sec in actions:
            if action == act:
                self.manager.set_timeframe(sec)
                self._time_cache.clear()
                self.update()
                break

    def paintEvent(self, event):
        painter = QPainter(self)
        win = self.window()
        if not hasattr(win, 'view_center_price') or not win.view_center_price: return

        row_h = 20
        step = win.tick_size * win.compression
        num_rows = self.height() // row_h
        mid_idx = num_rows // 2
        base_price = quantize(win.view_center_price, step)

        bar_w = getattr(win, 'cluster_bar_width', 75)
        spacing = 2
        
        bars = self.manager.bars[::-1]
        for idx, bar in enumerate(bars):
            x = self.width() - (idx + 1) * (bar_w + spacing)
            if x + bar_w < 0: break
            
            if bar.timestamp in self._time_cache:
                self._time_cache.move_to_end(bar.timestamp)
            else:
                if len(self._time_cache) >= self._MAX_TIME_CACHE:
                    self._time_cache.popitem(last=False)
                self._time_cache[bar.timestamp] = datetime.fromtimestamp(bar.timestamp).strftime("%H:%M")
            
            painter.setPen(self._color_header)
            painter.setFont(self._font)
            painter.drawText(QRect(x, 0, bar_w, 20), Qt.AlignCenter, self._time_cache[bar.timestamp])

            bucketed = bar.get_bucketed(step)
            draw_vol_text = (idx < 6)
            
            for p, cell in bucketed.items():
                dist_price = p - base_price
                row_offset = dist_price / step
                y = int(mid_idx * row_h - row_offset * row_h)
                
                if y + row_h < 0 or y > self.height():
                    continue

                total_qty = cell['buy'] + cell['sell']
                if total_qty > 0:
                    b_src = getattr(self, 'source', 'MEXC')
                    d_buy = win.get_adjusted_vol(cell['buy'], b_src)
                    d_sell = win.get_adjusted_vol(cell['sell'], b_src)
                    d_total = d_buy + d_sell
                    max_ref = win.get_adjusted_vol(bar.max_vol, b_src)

                    if win.display_mode == "USD":
                        d_buy *= p; d_sell *= p; d_total *= p
                        max_ref *= p

                    delta = d_buy - d_sell
                    abs_delta = abs(delta)
                    predominance = abs_delta / d_total if d_total != 0 else 0
                    
                    heat = min(1.0, d_total / (max_ref or 1))
                    alpha = int(45 + (165 * heat * predominance))
                    
                    if alpha > 5:
                        if delta > 0:
                            c = QColor(win.color_buy)
                            c.setAlpha(alpha)
                        elif delta < 0:
                            c = QColor(win.color_sell)
                            c.setAlpha(alpha)
                        else:
                            c = None
                        
                        if c: painter.fillRect(x, y, bar_w, row_h - 1, c)
                    
                    if draw_vol_text:
                        v_f = format_value(d_total, win.display_mode)
                        painter.setPen(Qt.white)
                        painter.drawText(QRect(x, y, bar_w, row_h), Qt.AlignCenter, v_f)

            painter.setPen(QColor(40, 40, 40))
            painter.drawLine(x + bar_w + 1, 0, x + bar_w + 1, self.height())

class BubbleLayer(QWidget):
    def __init__(self, parent=None, source="MEXC"):
        super().__init__(parent)
        self.source = source
        self.bubbles = [] 
        self.exchange_bubbles = {} # For Independent Mode: source -> list of bubbles
        self.max_bubbles = 60
        self._font_cache = {} # size -> QFont
        self._metrics_cache = {} # size -> QFontMetrics

    def animate(self):
        changed = False
        win = self.window()
        spacing = getattr(win, 'tape_spacing', 42)
        multi_tape_mode = getattr(win, 'multi_tape_mode', 'Consolidated')
        
        if multi_tape_mode == 'Independent' and getattr(win, 'multi_tape_enabled', False):
            # Animate each exchange stream separately
            for ex_src, b_list in self.exchange_bubbles.items():
                for i, b in enumerate(reversed(b_list)):
                    target_x = self.width() - 50 - i * spacing
                    if abs(b['x_pos'] - target_x) > 0.1:
                        b['x_pos'] += (target_x - b['x_pos']) * 0.7
                        changed = True
        else:
            # Traditional consolidated animation
            for i, b in enumerate(reversed(self.bubbles)):
                target_x = self.width() - 50 - i * spacing
                if abs(b['x_pos'] - target_x) > 0.1:
                    b['x_pos'] += (target_x - b['x_pos']) * 0.7
                    changed = True
        return changed 

    def add_trade(self, trade, source=None):
        try:
            p = float(trade.get('p', 0))
            v = float(trade.get('v', 0))
            side = trade.get('T', trade.get('S', 1))
            if p == 0: return
            src = source if source else self.source
            
            win = self.window()
            multi_mode = getattr(win, 'multi_tape_mode', 'Consolidated')
            multi_enabled = getattr(win, 'multi_tape_enabled', False)
            
            b_obj = {'price': p, 'val': v, 'side': side, 'x_pos': float(self.width() + 50), 'source': src}
            
            if multi_enabled and multi_mode == 'Independent':
                if src not in self.exchange_bubbles:
                    self.exchange_bubbles[src] = []
                self.exchange_bubbles[src].append(b_obj)
                if len(self.exchange_bubbles[src]) > self.max_bubbles:
                    self.exchange_bubbles[src].pop(0)
            else:
                self.bubbles.append(b_obj)
                if len(self.bubbles) > self.max_bubbles:
                    self.bubbles.pop(0)
                    
        except Exception as e:
            print(f"[BubbleLayer] add_trade error: {e}")
            import traceback
            traceback.print_exc()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        win = self.window()
        if not hasattr(win, 'view_center_price') or not win.view_center_price: return

        multi_mode = getattr(win, 'multi_tape_mode', 'Consolidated')
        multi_enabled = getattr(win, 'multi_tape_enabled', False)
        
        # Determine what to draw
        to_draw = [] # List of (bubbles_list, source_for_vol_calc)
        if multi_enabled and multi_mode == 'Independent':
            for src, b_list in self.exchange_bubbles.items():
                if b_list: to_draw.append((b_list, src))
        else:
            if self.bubbles:
                to_draw.append((self.bubbles, self.source))

        if not to_draw: return

        # 1. Draw connecting lines
        painter.setPen(QPen(QColor(150, 150, 150, 60), 1))
        for b_list, src in to_draw:
            if len(b_list) > 1:
                last_pt = None
                for b in b_list:
                    y = self.get_y_for_price(b['price'], win)
                    curr_pt = QPointF(b['x_pos'], y)
                    if last_pt: painter.drawLine(last_pt, curr_pt)
                    last_pt = curr_pt

        # 2. Draw Bubbles
        b_size_base = getattr(win, 'bubble_size', 15)
        v_weight = (getattr(win, 'volume_weight', 100) / 100.0)
        display_mode = win.display_mode
        multi_enabled = getattr(win, 'multi_tape_enabled', False)
        for b_list, src_layer in to_draw:
            num_b = len(b_list)
            for i, b in enumerate(b_list):
                y = self.get_y_for_price(b['price'], win)
                b_src = b.get('source', src_layer)
                
                real_vol = win.get_adjusted_vol(b['val'], b_src)
                display_val = real_vol * (b['price'] if display_mode == "USD" else 1)
                usd_vol = real_vol * b['price']
                
                radius = min(b_size_base * 4.0, b_size_base + (math.pow(usd_vol, 0.35) * 0.6 * v_weight))
                alpha = int(255 * (i + 15) / (num_b + 15))
                
                is_buy = (b['side'] == 1)
                if multi_enabled:
                    base_color = getattr(win, f"color_{b_src.lower()}", "#ffffff")
                    if is_buy:
                        color = ResourceCache.get_color(base_color, a=alpha, lighter=150)
                    else:
                        color = ResourceCache.get_color(base_color, a=alpha, darker=150)
                else:
                    color = QColor(win.color_buy if is_buy else win.color_sell)
                    color.setAlpha(alpha)
                
                v_str = format_value(display_val, display_mode)
                f_size = min(14, max(8, int(radius * 0.65)))
                
                if f_size not in self._font_cache:
                    self._font_cache[f_size] = QFont("Consolas", f_size, QFont.Bold)
                    self._metrics_cache[f_size] = QFontMetrics(self._font_cache[f_size])
                
                font = self._font_cache[f_size]
                fm = self._metrics_cache[f_size]
                
                painter.setFont(font)
                tw = fm.width(v_str)
                bh = radius * 2
                bw = max(radius * 2, tw + 14)
                rect = QRectF(b['x_pos'] - bw/2, y - bh/2, bw, bh)
                
                painter.setBrush(QBrush(color))
                a_val = alpha
                painter.setPen(QPen(QColor(0,0,0, a_val), 1))
                painter.drawRoundedRect(rect, bh/2, bh/2)
                
                painter.setPen(QColor(0, 0, 0, a_val))
                painter.drawText(rect.translated(1, 1), Qt.AlignCenter, v_str)
                painter.setPen(QColor(255, 255, 255, a_val))
                painter.drawText(rect, Qt.AlignCenter, v_str)

    def get_y_for_price(self, price, window):
        center = window.view_center_price
        eff_tick = window.tick_size * window.compression
        y_diff = (center - price) / eff_tick * 20
        return self.height() / 2 + y_diff

class HoverOverlay(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFixedHeight(20)
        self.pct_text = ""
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect().adjusted(0, 0, 0, -1), QColor(80, 0, 255, 110))
        painter.setPen(QPen(Qt.white, 1))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        text_w = 75
        painter.fillRect(0, 0, text_w, self.height() - 1, QColor(40, 0, 180))
        painter.setPen(Qt.white)
        painter.setFont(QFont("Consolas", 10, QFont.Bold))
        painter.drawText(0, 0, text_w, self.height(), Qt.AlignCenter, self.pct_text)

class PriceLayer(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.orders = []
        self.hover_overlay = HoverOverlay(self)
        self._frame_pixmap = None  # QPixmap frame cache
        self._frame_dirty = True   # True = must re-render next paintEvent

    def mousePressEvent(self, event):
        win = self.window()
        if not hasattr(win, 'place_order_at'): return
        
        y = event.y()
        row_h = 20
        i = y // row_h
        mid_idx = (self.height() // row_h) // 2
        step = win.tick_size * win.compression
        base_price = quantize(win.view_center_price, step)
        price = quantize(base_price + (mid_idx - i) * step, step)
        
        if event.button() == Qt.LeftButton:
            win.place_order_at(price, win.default_vol, 1) # Side 1 = Buy
        elif event.button() == Qt.RightButton:
            win.place_order_at(price, win.default_vol, 3) # Side 3 = Sell

    def mouseMoveEvent(self, event):
        win = self.window()
        row_h = 20
        y = event.y()
        i = y // row_h
        y_snap = i * row_h
        mid_idx = (self.height() // row_h) // 2
        step = win.tick_size * win.compression
        base_price = quantize(win.view_center_price, step)
        price = quantize(base_price + (mid_idx - i) * step, step)
        
        if win.mouse_price != price:
            win.mouse_price = price
            self.hover_overlay.move(0, y_snap)
            ref_p = win.last_price if getattr(win, 'last_price', 0) > 0 else base_price
            if ref_p > 0:
                delta = abs((price / ref_p - 1) * 100)
                self.hover_overlay.pct_text = f"{delta:.2f}%"
            if not self.hover_overlay.isVisible(): self.hover_overlay.show()
            self.hover_overlay.update()

    def leaveEvent(self, event):
        win = self.window()
        win.mouse_price = None
        self.hover_overlay.hide()

    def resizeEvent(self, event):
        self.hover_overlay.setFixedWidth(self.width())
        self._frame_dirty = True  # size changed, invalidate cache
        super().resizeEvent(event)

    def update_orders(self, orders):
        self.orders = orders
        self._frame_dirty = True
        self.update()

    def mark_dirty(self):
        """Call this to force re-render on next paintEvent."""
        self._frame_dirty = True

    def paintEvent(self, event):
        win = self.window()
        if not hasattr(win, 'order_book_mexc') or not win.view_center_price: return

        # --- Auto-Invalidate cache if view params changed (Scroll, Zoom, Mode) ---
        vcp = win.view_center_price
        step = win.tick_size * win.compression
        disp = getattr(win, 'display_mode', 'USD')
        src = getattr(win, 'active_source', 'MEXC')
        
        if (not hasattr(self, '_last_vcp') or self._last_vcp != vcp or 
            self._last_step != step or self._last_disp != disp or self._last_src != src):
            self._frame_dirty = True
            self._last_vcp = vcp
            self._last_step = step
            self._last_disp = disp
            self._last_src = src

        # --- Frame Pixmap Cache: if nothing changed, just blit the cached frame ---
        if not self._frame_dirty and self._frame_pixmap is not None and \
           self._frame_pixmap.size() == self.size():
            painter = QPainter(self)
            painter.drawPixmap(0, 0, self._frame_pixmap)
            return

        # Full render into pixmap, then blit to widget
        from PyQt5.QtGui import QPixmap
        pixmap = QPixmap(self.width(), self.height())
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)

        step = win.tick_size * win.compression
        vcp = win.view_center_price
        base_price = quantize(vcp, step)
        row_h = 20
        num_rows = self.height() // row_h
        if num_rows > 300: num_rows = 300 # Safety limit
        mid_idx = num_rows // 2

        active_src = win.active_source
        if active_src == "MEXC":
            primary_book = win.order_book_mexc
        elif active_src == "BINANCE":
            primary_book = win.order_book_binance
        elif active_src == "OKX":
            primary_book = win.order_book_okx
        elif active_src == "BYBIT":
            primary_book = win.order_book_bybit
        elif active_src == "GATE":
            primary_book = win.order_book_gate
        elif active_src == "BITGET":
            primary_book = win.order_book_bitget
        else:
            primary_book = {'asks': {}, 'bids': {}}
        
        book_mexc = win.order_book_mexc
        book_binance = win.order_book_binance
        book_okx = win.order_book_okx
        book_bitget = win.order_book_bitget
        my_orders = getattr(self, 'orders', [])
        
        c_buy_bg = QColor(win.color_buy); c_buy_bg.setAlpha(100)
        c_sell_bg = QColor(win.color_sell); c_sell_bg.setAlpha(100)
        c_buy_bar = QColor(win.color_buy); c_buy_bar.setAlpha(180)
        c_sell_bar = QColor(win.color_sell); c_sell_bar.setAlpha(180)
        bar_color_neutral = QColor(60, 60, 60, 80)

        mexc_threshold = getattr(win, 'threshold_mexc_sig', getattr(win, 'threshold_significant', 1000000.0))
        binance_threshold = getattr(win, 'threshold_binance_sig', getattr(win, 'threshold_significant', 1000000.0))
        okx_threshold = getattr(win, 'threshold_okx_sig', getattr(win, 'threshold_significant', 1000000.0))
        bybit_threshold = getattr(win, 'threshold_bybit_sig', getattr(win, 'threshold_significant', 1000000.0))
        gate_threshold = getattr(win, 'threshold_gate_sig', getattr(win, 'threshold_significant', 1000000.0))
        bitget_threshold = getattr(win, 'threshold_bitget_sig', getattr(win, 'threshold_significant', 1000000.0))
        
        mexc_book_t = getattr(win, 'threshold_book_top_mexc', 0)
        binance_book_t = getattr(win, 'threshold_book_top_binance', 0)
        okx_book_t = getattr(win, 'threshold_book_top_okx', 0)
        bybit_book_t = getattr(win, 'threshold_book_top_bybit', 0)
        gate_book_t = getattr(win, 'threshold_book_top_gate', 0)
        bitget_book_t = getattr(win, 'threshold_book_top_bitget', 0)
        
        mexc_color = QColor(win.color_buy)
        binance_color = QColor(255, 215, 0)
        okx_color = Qt.white
        bybit_color = QColor(0, 170, 255) # #00aaff cyan-blue
        gate_color = QColor(255, 140, 0) # Dark Orange
        bitget_color = QColor(0, 255, 255) # Turquoise
        
        if active_src == "MEXC": max_book_vol = mexc_threshold
        elif active_src == "BINANCE": max_book_vol = binance_threshold
        elif active_src == "OKX": max_book_vol = okx_threshold
        elif active_src == "BYBIT": max_book_vol = bybit_threshold
        elif active_src == "BITGET": max_book_vol = bitget_threshold
        else: max_book_vol = gate_threshold

        book_has_asks = bool(primary_book['asks'])
        book_has_bids = bool(primary_book['bids'])
        if not book_has_asks and not book_has_bids: return

        ba = min(primary_book['asks'].keys()) if book_has_asks else (min(primary_book['bids'].keys()) if book_has_bids else vcp)
        bb = max(primary_book['bids'].keys()) if book_has_bids else (max(primary_book['asks'].keys()) if book_has_asks else vcp)
        win.last_price = (ba + bb) / 2 
        
        q_ba = quantize(ba, step) if book_has_asks else None
        q_bb = quantize(bb, step) if book_has_bids else None
        if max_book_vol < 1.0: max_book_vol = 1.0


        # --- Use locally defined get_buckets for fallback ---
        def _get_buckets_local(book_vols, tick_size, compression):
            if not book_vols: return {}
            b = {}
            if not tick_size or tick_size <= 0: return b
            inv_step = 1.0 / (tick_size * compression)
            for price, volume in book_vols.items():
                try:
                    bucket_idx = int(price * inv_step + 0.5)
                    if bucket_idx in b: b[bucket_idx] += volume
                    else: b[bucket_idx] = volume
                except: continue
            return b

        # Use cached_buckets from window (updated by _rebuild_bucket_cache / BucketWorker)
        # Fallback: compute inline if cache is empty (first frame)
        cached = getattr(win, 'cached_buckets', {})
        if cached:
            mexc_ask_buckets   = cached.get('mexc', {}).get('asks', {})
            mexc_bid_buckets   = cached.get('mexc', {}).get('bids', {})
            binance_ask_buckets = cached.get('binance', {}).get('asks', {})
            binance_bid_buckets = cached.get('binance', {}).get('bids', {})
            okx_ask_buckets    = cached.get('okx', {}).get('asks', {})
            okx_bid_buckets    = cached.get('okx', {}).get('bids', {})
            bybit_ask_buckets  = cached.get('bybit', {}).get('asks', {})
            bybit_bid_buckets  = cached.get('bybit', {}).get('bids', {})
            gate_ask_buckets   = cached.get('gate', {}).get('asks', {})
            gate_bid_buckets   = cached.get('gate', {}).get('bids', {})
            bitget_ask_buckets = cached.get('bitget', {}).get('asks', {})
            bitget_bid_buckets = cached.get('bitget', {}).get('bids', {})
        else:
            mexc_ask_buckets   = _get_buckets_local(book_mexc['asks'], win.tick_size, win.compression)
            mexc_bid_buckets   = _get_buckets_local(book_mexc['bids'], win.tick_size, win.compression)
            binance_ask_buckets = _get_buckets_local(book_binance['asks'], win.tick_size, win.compression)
            binance_bid_buckets = _get_buckets_local(book_binance['bids'], win.tick_size, win.compression)
            okx_ask_buckets    = _get_buckets_local(book_okx['asks'], win.tick_size, win.compression)
            okx_bid_buckets    = _get_buckets_local(book_okx['bids'], win.tick_size, win.compression)
            bybit_ask_buckets  = _get_buckets_local(win.order_book_bybit['asks'], win.tick_size, win.compression)
            bybit_bid_buckets  = _get_buckets_local(win.order_book_bybit['bids'], win.tick_size, win.compression)
            gate_ask_buckets   = _get_buckets_local(win.order_book_gate['asks'], win.tick_size, win.compression)
            gate_bid_buckets   = _get_buckets_local(win.order_book_gate['bids'], win.tick_size, win.compression)
            bitget_ask_buckets = _get_buckets_local(book_bitget['asks'], win.tick_size, win.compression)
            bitget_bid_buckets = _get_buckets_local(book_bitget['bids'], win.tick_size, win.compression)
        
        if active_src == "MEXC":
            pri_ask_buckets, pri_bid_buckets = mexc_ask_buckets, mexc_bid_buckets
        elif active_src == "BINANCE":
            pri_ask_buckets, pri_bid_buckets = binance_ask_buckets, binance_bid_buckets
        elif active_src == "OKX":
            pri_ask_buckets, pri_bid_buckets = okx_ask_buckets, okx_bid_buckets
        elif active_src == "BYBIT":
            pri_ask_buckets, pri_bid_buckets = bybit_ask_buckets, bybit_bid_buckets
        elif active_src == "BITGET":
            pri_ask_buckets, pri_bid_buckets = bitget_ask_buckets, bitget_bid_buckets
        else:
            pri_ask_buckets, pri_bid_buckets = gate_ask_buckets, gate_bid_buckets

        row_data = [] 
        for i in range(num_rows):
            p_center = base_price + (mid_idx - i) * step
            p_steps = round(p_center / win.tick_size)
            bucket_idx = p_steps // win.compression
            p = bucket_idx * win.compression * win.tick_size
            
            vol = 0; bar_color = bar_color_neutral; bg = None; is_best = False
            pq = quantize(p, win.tick_size)
            
            my_buy_vol = 0; my_sell_vol = 0
            if my_orders:
                for o in my_orders:
                    try:
                        op = float(o.get('price', 0))
                        if abs(p - op) < step / 2:
                            os_side = o.get('side')
                            ov = float(o.get('vol', o.get('origQty', 0)))
                            if os_side == 1: my_buy_vol += ov
                            elif os_side == 3: my_sell_vol += ov
                    except Exception as e: print(f"[PriceLayer(workspace)] order matching error: {e}")
            
            disp_my_buy = win.get_adjusted_vol(my_buy_vol, active_src)
            disp_my_sell = win.get_adjusted_vol(my_sell_vol, active_src)
            is_spot = ("Spot" in type(win).__name__ or "Spot" in getattr(win, 'embed_title', ''))
            is_bitget_spot = (active_src == "BITGET" and is_spot)
            
            if win.display_mode == "USD":
                if not is_bitget_spot:
                    disp_my_buy *= p; disp_my_sell *= p
            else:
                if is_bitget_spot and p > 0:
                    disp_my_buy /= p; disp_my_sell /= p
                
            my_buy_text = format_value(disp_my_buy, win.display_mode) if disp_my_buy > 0 else ""
            my_sell_text = format_value(disp_my_sell, win.display_mode) if disp_my_sell > 0 else ""

            if my_buy_vol > 0: bg = c_buy_bg; bg.setAlpha(100)
            if my_sell_vol > 0: bg = c_sell_bg; bg.setAlpha(100)

            if q_ba is not None and pq >= q_ba:
                bar_color = c_sell_bar; vol = pri_ask_buckets.get(bucket_idx, 0)
                if abs(pq - q_ba) < 1e-9: bg = c_sell_bg; bg.setAlpha(120); is_best = True
            elif q_bb is not None and pq <= q_bb:
                bar_color = c_buy_bar; vol = pri_bid_buckets.get(bucket_idx, 0)
                if abs(pq - q_bb) < 1e-9: bg = c_buy_bg; bg.setAlpha(120); is_best = True
            
            mexc_usd = win.get_adjusted_vol(mexc_ask_buckets.get(bucket_idx, 0) + mexc_bid_buckets.get(bucket_idx, 0), "MEXC") * p
            binance_usd = win.get_adjusted_vol(binance_ask_buckets.get(bucket_idx, 0) + binance_bid_buckets.get(bucket_idx, 0), "BINANCE") * p
            okx_usd = win.get_adjusted_vol(okx_ask_buckets.get(bucket_idx, 0) + okx_bid_buckets.get(bucket_idx, 0), "OKX") * p
            bybit_usd = win.get_adjusted_vol(bybit_ask_buckets.get(bucket_idx, 0) + bybit_bid_buckets.get(bucket_idx, 0), "BYBIT") * p
            gate_usd = win.get_adjusted_vol(gate_ask_buckets.get(bucket_idx, 0) + gate_bid_buckets.get(bucket_idx, 0), "GATE") * p
            bitget_usd = win.get_adjusted_vol(bitget_ask_buckets.get(bucket_idx, 0) + bitget_bid_buckets.get(bucket_idx, 0), "BITGET") * p
            
            outlines = []
            if mexc_usd > mexc_threshold and mexc_usd > mexc_book_t: outlines.append(mexc_color)
            if binance_usd > binance_threshold and binance_usd > binance_book_t: outlines.append(binance_color)
            if okx_usd > okx_threshold and okx_usd > okx_book_t: outlines.append(okx_color)
            if bybit_usd > bybit_threshold and okx_usd > bybit_book_t: outlines.append(bybit_color)
            if gate_usd > gate_threshold and gate_usd > gate_book_t: outlines.append(gate_color)
            if bitget_usd > bitget_threshold and bitget_usd > bitget_book_t: outlines.append(bitget_color)
            
            real_vol = win.get_adjusted_vol(vol, active_src)
            usd_vol = real_vol * p
            d_vol = real_vol if win.display_mode == "QTY" else usd_vol
            row_data.append((p, d_vol, usd_vol, bar_color, bg, is_best, my_buy_text, my_sell_text, outlines))

        # Pre-create fonts once for the entire render loop (not per-row)
        font_normal = ResourceCache.get_font("Consolas", 10, False)
        font_bold   = ResourceCache.get_font("Consolas", 10, True)
        c_white = QColor(Qt.white)

        for i, (p, d_vol, u_vol, b_color, bg, is_best, my_buy_v, my_sell_v, outlines) in enumerate(row_data):
            y = i * row_h
            if bg: 
                painter.fillRect(0, y, self.width(), row_h - 1, bg)
                if is_best:
                    painter.setPen(QPen(bg.lighter(150), 1))
                    painter.drawRect(0, y, self.width()-1, row_h - 1)
            
            if d_vol > 0:
                ref_vol = max_book_vol
                if ref_vol < 100 or u_vol > ref_vol * 1.5: ref_vol = max(100, u_vol)
                bar_w = int(min(1.0, u_vol / ref_vol) * self.width() * 0.85)
                painter.fillRect(0, y, bar_w, row_h - 1, b_color)

            if win.current_position:
                ep = win.current_position.get('entryPrice', 0)
                last_p = getattr(win, 'last_price', ep)
                side = win.current_position.get('side', 1)
                if ep > 0:
                    p_min, p_max = min(ep, last_p), max(ep, last_p)
                    if p_min - step/2 <= p <= p_max + step/2:
                        is_profit = (last_p >= ep) if side == 1 else (last_p <= ep)
                        h_color = QColor(win.color_buy) if is_profit else QColor(win.color_sell)
                        h_color.setAlpha(130); painter.fillRect(0, y, self.width(), row_h - 1, h_color)

            v_f = format_value(d_vol, win.display_mode) if d_vol > 0 else ""
            p_f = format_price(p, win.tick_size)
            
            # Адаптивное распределение ширины:
            # Отдаем ~50% ширины под объем (слева) и ~50% под цену (справа)
            # Минимальный отступ между ними = 5px
            price_w = int(self.width() * 0.45) # 45% от ширины под цену
            if price_w > 95: price_w = 95 # Не больше 95px
            price_x = self.width() - price_w - 5 # Прижимаем к правому краю
            
            vol_x = 5
            vol_w = price_x - 10 # Оставшееся место под объем

            if my_buy_v:
                painter.fillRect(QRect(price_x, y, price_w, row_h-1), QColor(win.color_buy))
                painter.setPen(Qt.black); painter.setFont(font_bold)
                painter.drawText(QRect(price_x, y, price_w, row_h), Qt.AlignCenter, my_buy_v)
            elif my_sell_v:
                painter.fillRect(QRect(price_x, y, price_w, row_h-1), QColor(win.color_sell))
                painter.setPen(Qt.white); painter.setFont(font_bold)
                painter.drawText(QRect(price_x, y, price_w, row_h), Qt.AlignCenter, my_sell_v)
            else:
                painter.setPen(Qt.white)
                painter.setFont(font_bold if is_best else font_normal)
                painter.drawText(QRect(price_x, y, price_w, row_h), Qt.AlignRight | Qt.AlignVCenter, p_f)

            painter.setPen(Qt.white)
            painter.setFont(font_bold if is_best else font_normal)
            painter.drawText(QRect(vol_x, y, vol_w, row_h), Qt.AlignLeft | Qt.AlignVCenter, v_f)
            
            for j, color in enumerate(outlines):
                # Жирная непрозрачная обводка
                color.setAlpha(255)
                painter.setPen(QPen(color, 3, Qt.SolidLine))
                off = j * 3
                painter.drawRect(1 + off, y + 1 + off, self.width() - (2 + 2 * off), row_h - (2 + 2 * off))
            
            painter.drawLine(0, y + row_h - 1, self.width(), y + row_h - 1)
            
            # Разделительная линия между объемом и ценой
            sep_x = int((vol_x + vol_w + price_x) / 2)
            painter.drawLine(sep_x, y+2, sep_x, y+row_h-3)

        painter.end()
        self._frame_pixmap = pixmap
        self._frame_dirty = False
        
        # Finally blit the fresh frame to the widget
        final_painter = QPainter(self)
        final_painter.drawPixmap(0, 0, self._frame_pixmap)
