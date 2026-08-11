from collections import deque, OrderedDict
import time
import math
from datetime import datetime
from PyQt5.QtWidgets import QWidget, QMenu
from PyQt5.QtCore import Qt, QRect, QRectF, QPointF, QPoint
from PyQt5.QtGui import QFont, QColor, QPainter, QPen, QBrush, QFontMetrics, QPixmap

from universal_ladder.utils.helpers import format_value, quantize, format_price
from universal_ladder.utils.constants import COLOR_BUY, COLOR_SELL, COLOR_BG

class ResourceCache:
    _fonts = {}
    _pens = {}
    _brushes = {}
    _colors = {}

    @classmethod
    def get_font(cls, family, size, bold=False):
        key = (family, size, bold)
        if key not in cls._fonts:
            f = QFont(family, size)
            if bold: f.setBold(True)
            cls._fonts[key] = f
        return cls._fonts[key]

    @classmethod
    def get_color(cls, color_name, alpha=255, lighter=0, darker=0):
        key = (color_name, alpha, lighter, darker)
        if key not in cls._colors:
            c = QColor(color_name)
            if lighter: c = c.lighter(lighter)
            if darker: c = c.darker(darker)
            if alpha != 255: c.setAlpha(alpha)
            cls._colors[key] = c
        return cls._colors[key]

    @classmethod
    def get_pen(cls, color_name, width=1, style=Qt.SolidLine, alpha=255):
        key = (color_name, width, style, alpha)
        if key not in cls._pens:
            cls._pens[key] = QPen(cls.get_color(color_name, alpha), width, style)
        return cls._pens[key]

    @classmethod
    def get_brush(cls, color_name, alpha=255, lighter=0, darker=0):
        key = (color_name, alpha, lighter, darker)
        if key not in cls._brushes:
            cls._brushes[key] = QBrush(cls.get_color(color_name, alpha, lighter, darker))
        return cls._brushes[key]

class LabelCache:
    _pixmaps = OrderedDict() # (text, font_key, color_key) -> QPixmap
    MAX_SIZE = 1000
    
    @classmethod
    def get_label(cls, text, font, color):
        key = (text, id(font), color.rgba())
        if key in cls._pixmaps:
            cls._pixmaps.move_to_end(key)
            return cls._pixmaps[key]
            
        if len(cls._pixmaps) >= cls.MAX_SIZE:
            cls._pixmaps.popitem(last=False)

        fm = QFontMetrics(font)
        rect = fm.boundingRect(text)
        # Add padding to the pixmap to ensure text is not clipped
        pixmap = QPixmap(rect.width() + 4, rect.height() + 4) 
        pixmap.fill(Qt.transparent)
        
        painter = QPainter(pixmap)
        painter.setFont(font)
        painter.setPen(color)
        # Draw text with padding
        painter.drawText(pixmap.rect(), Qt.AlignCenter, text)
        painter.end()
        
        cls._pixmaps[key] = pixmap
        return pixmap

def get_ladder_win(widget):
    """Finds the parent LadderWidget for any child/layer."""
    curr = widget
    while curr:
        if hasattr(curr, 'tick_size'): # Characteristic of LadderWidget
            return curr
        curr = curr.parent()
    return widget.window() # Fallback

def get_buckets(book_vols, tick_size, compression, center_price=None, scan_range=300):
    if not book_vols: return {}
    b = {}
    if not tick_size or tick_size <= 0: return b
    inv_step = 1.0 / (tick_size * compression)
    
    # Calculate limits for optimization (300 steps is ~150 pixels up/down)
    min_p, max_p = 0, float('inf')
    if center_price:
        delta = scan_range * tick_size * compression
        min_p = center_price - delta
        max_p = center_price + delta

    for price, volume in book_vols.items():
        if price < min_p or price > max_p: continue
        try:
            bucket_idx = int(price * inv_step + 0.5)
            if bucket_idx in b: b[bucket_idx] += volume
            else: b[bucket_idx] = volume
        except: continue
    return b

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
        self.trade_history = deque(maxlen=50000) # Circular buffer

    def clear(self):
        self.bars = []
        self.trade_history.clear()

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
            self._process_single(ts, price, vol, side)
        except Exception as e:
            print(f"[ClusterManager(futures)] add_trade error: {e}")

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
        self.setMinimumWidth(50)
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
        win = get_ladder_win(self)
        if not hasattr(win, 'view_center_price') or not win.view_center_price: return

        row_h = win.row_height
        step = win.tick_size * win.compression
        num_rows = self.height() // row_h
        mid_idx = num_rows // 2
        base_price = quantize(win.view_center_price, step)

        bar_w = getattr(win, 'cluster_bar_width', 75)
        spacing = 2
        footer_h = 35 # Space for Volume + Time at the bottom
        # Use cached resources
        f_size_header = max(6, min(9, int(row_h * 0.45)))
        f_size_vol = max(6, min(11, int(row_h * 0.55)))
        font_header = ResourceCache.get_font("Consolas", f_size_header, True)
        font_vol = ResourceCache.get_font("Consolas", f_size_vol, True)
        font_time = ResourceCache.get_font("Consolas", max(6, min(8, int(row_h * 0.4))), True)
        color_header = QColor(150, 150, 150)
        pen_white = ResourceCache.get_pen("white")
        pen_grid = ResourceCache.get_pen("#282828") # QColor(40, 40, 40)
        
        bars = self.manager.bars[::-1]
        for idx, bar in enumerate(bars):
            x = self.width() - (idx + 1) * (bar_w + spacing)
            if x + bar_w < 0: break
            
            # Footers will be drawn at the bottom, so we'll collect info or draw later
            # For now, just skip the top time drawing
            
            # --- Draw FOOTER (Volume + Time) ---
            footer_y = self.height() - footer_h
            
            # 1. Total Volume (First row of footer)
            total_qty = bar.total_buy + bar.total_sell
            b_src = getattr(self, 'source', 'MEXC')
            d_total_qty = win.get_adjusted_vol(total_qty, b_src)
            if win.display_mode == "USD":
                # For footer volume, we might want an average price or just use the bar's max price/current price
                # But usually total volume in clusters is just contract count or sum of USD
                # Let's use the format_value without prefixing $ if requested, or just follow display_mode
                v_f_footer = format_value(d_total_qty * (win.last_price if win.display_mode == "USD" else 1), win.display_mode)
                if v_f_footer.startswith("$"): v_f_footer = v_f_footer[1:] # Remove $ as requested
            else:
                v_f_footer = format_value(d_total_qty, win.display_mode)

            painter.setPen(color_header)
            painter.setFont(font_header)
            painter.drawText(QRect(x, footer_y, bar_w, 15), Qt.AlignCenter, v_f_footer)
            
            # 2. Time (Second row of footer)
            if bar.timestamp in self._time_cache:
                self._time_cache.move_to_end(bar.timestamp)
            else:
                if len(self._time_cache) >= self._MAX_TIME_CACHE:
                    self._time_cache.popitem(last=False)
                self._time_cache[bar.timestamp] = datetime.fromtimestamp(bar.timestamp).strftime("%H:%M")
            painter.setFont(font_time)
            painter.drawText(QRect(x, footer_y + 15, bar_w, 15), Qt.AlignCenter, self._time_cache[bar.timestamp])

            bucketed = bar.get_bucketed(step)
            draw_vol_text = (idx < 6)
            
            b_src = getattr(self, 'source', 'MEXC')
            c_buy = win.color_buy
            c_sell = win.color_sell

            for p, cell in bucketed.items():
                dist_price = p - base_price
                row_offset = dist_price / step
                y = int(mid_idx * row_h - row_offset * row_h)
                
                if y + row_h < 0 or y > self.height() - footer_h:
                    continue

                total_qty = cell['buy'] + cell['sell']
                if total_qty > 0:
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
                        c_name = c_buy if delta > 0 else (c_sell if delta < 0 else None)
                        if c_name:
                            painter.fillRect(x, y, bar_w, row_h - 1, ResourceCache.get_color(c_name, alpha))
                    
                    if draw_vol_text:
                        painter.setFont(font_vol)
                        v_f = format_value(d_total, win.display_mode)
                        painter.setPen(pen_white)
                        painter.drawText(QRect(x, y, bar_w, row_h), Qt.AlignCenter, v_f)

            painter.setPen(pen_grid)
            painter.drawLine(x + bar_w + 1, 0, x + bar_w + 1, self.height())

class BubbleLayer(QWidget):
    def __init__(self, parent=None, source="MEXC"):
        super().__init__(parent)
        self.source = source
        self.bubbles = deque(maxlen=60)
        self.exchange_bubbles = {} # source -> deque
        self._metrics_cache = {} 

    def animate(self):
        changed = False
        win = get_ladder_win(self)
        spacing = getattr(win, 'tape_spacing', 42)
        multi_mode = getattr(win, 'multi_tape_mode', 'Consolidated')
        multi_enabled = getattr(win, 'multi_tape_enabled', False)
        
        if multi_enabled and multi_mode == 'Independent':
            for ex_src, b_list in self.exchange_bubbles.items():
                for i, b in enumerate(reversed(b_list)):
                    target_x = self.width() - 50 - i * spacing
                    if abs(b['x_pos'] - target_x) > 0.1:
                        b['x_pos'] += (target_x - b['x_pos']) * getattr(win, 'tape_anim_speed', 0.7)
                        changed = True
        else:
            for i, b in enumerate(reversed(self.bubbles)):
                target_x = self.width() - 50 - i * spacing
                if abs(b['x_pos'] - target_x) > 0.1:
                    b['x_pos'] += (target_x - b['x_pos']) * getattr(win, 'tape_anim_speed', 0.7)
                    changed = True
        return changed 

    def add_trade(self, trade, source=None):
        try:
            p = float(trade.get('p', 0))
            v = float(trade.get('v', 0))
            side = trade.get('T', trade.get('S', 1))
            if p == 0: return
            src = source if source else self.source
            
            win = get_ladder_win(self)
            multi_mode = getattr(win, 'multi_tape_mode', 'Consolidated')
            multi_enabled = getattr(win, 'multi_tape_enabled', False)
            
            b_obj = {'price': p, 'val': v, 'side': side, 'x_pos': float(self.width() + 50), 'source': src}
            
            if multi_enabled and multi_mode == 'Independent':
                if src not in self.exchange_bubbles:
                    self.exchange_bubbles[src] = deque(maxlen=60)
                self.exchange_bubbles[src].append(b_obj)
            else:
                self.bubbles.append(b_obj)
        except Exception as e:
            print(f"[BubbleLayer(futures)] add_trade error: {e}")

    def paintEvent(self, event):
        painter = QPainter(self)
        win = get_ladder_win(self)
        if not hasattr(win, 'view_center_price') or not win.view_center_price: return

        multi_mode = getattr(win, 'multi_tape_mode', 'Consolidated')
        multi_enabled = getattr(win, 'multi_tape_enabled', False)
        
        to_draw = []
        if multi_enabled and multi_mode == 'Independent':
            hidden = getattr(win, 'hidden_tapes', [])
            for src, b_list in self.exchange_bubbles.items():
                if src.lower() in hidden: continue
                if b_list: to_draw.append((b_list, src))
        else:
            if self.bubbles:
                to_draw.append((self.bubbles, self.source))

        if not to_draw: return

        # 1. Background Lines (Batch drawing, optimized)
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.setPen(ResourceCache.get_pen("#969696", 1, alpha=40))
        from PyQt5.QtGui import QPolygonF
        
        for b_list, src in to_draw:
            if len(b_list) > 1:
                poly = QPolygonF()
                for b in b_list:
                    poly.append(QPointF(b['x_pos'], self.get_y_for_price(b['price'], win)))
                painter.drawPolyline(poly)

        # 2. Bubbles (AA enabled)
        painter.setRenderHint(QPainter.Antialiasing, True)
        c_buy, c_sell = win.color_buy, win.color_sell
        display_mode = win.display_mode
        b_size_base = getattr(win, 'bubble_size', 15)
        v_weight = (getattr(win, 'volume_weight', 100) / 100.0)
        h = self.height()

        for b_list, src_layer in to_draw:
            num_b = len(b_list)
            for i, b in enumerate(b_list):
                y = self.get_y_for_price(b['price'], win)
                if y < -50 or y > h + 50: continue
                    
                b_src = b.get('source', src_layer)
                real_vol = win.get_adjusted_vol(b['val'], b_src)
                display_val = real_vol * (b['price'] if display_mode == "USD" else 1)
                usd_vol = real_vol * b['price']
                
                # Use user-configurable exponent for volume scaling
                v_pow = getattr(win, 'tape_volume_power', 0.4)
                
                if getattr(win, 'tape_adaptive_sizing', False) and getattr(win, 'avg_volume_5m', 0) > 0:
                    # Variant B: Scale volume relative to the 5m candle liquidity
                    # Multiplier 1000.0 ensures that 0.1% of 5m volume = 1.0 norm_vol (standard size)
                    relative_vol = (usd_vol / win.avg_volume_5m) * 1000.0
                    radius = min(b_size_base * 20.0, b_size_base + (relative_vol ** v_pow * v_weight))
                else:
                    radius = min(b_size_base * 20.0, b_size_base + (usd_vol ** v_pow * v_weight))
                
                if multi_enabled:
                    source_color = getattr(win, f"color_{b_src.lower()}", "#ffffff")
                    if b['side'] == 1:
                        side_brush = ResourceCache.get_brush(source_color, lighter=120)
                    else:
                        side_brush = ResourceCache.get_brush(source_color, darker=120)
                else:
                    side_color = c_buy if b['side'] == 1 else c_sell
                    side_brush = ResourceCache.get_brush(side_color)
                
                if radius < 12:
                    # Tiny trade - just a dot (ellipse) without text
                    bw = radius * 2
                    bh = radius * 2
                    rect = QRectF(b['x_pos'] - bw/2, y - bh/2, bw, bh)
                    painter.setBrush(side_brush)
                    painter.setPen(Qt.NoPen)
                    painter.drawEllipse(rect)
                else:
                    v_str = format_value(display_val, display_mode)
                    f_size = 9 if radius < 20 else (11 if radius < 30 else 13)
                    font = ResourceCache.get_font("Consolas", f_size, True)
                    fm = QFontMetrics(font)
                    txt_w = fm.width(v_str)
                    txt_h = fm.height()
                    bw = max(radius * 2, txt_w + 8)
                    bh = max(radius * 2, txt_h + 4)
                    
                    rect = QRectF(b['x_pos'] - bw/2, y - bh/2, bw, bh)
                    painter.setBrush(side_brush)
                    painter.setPen(ResourceCache.get_pen("#000000", 1))
                    painter.drawRoundedRect(rect, bh/2, bh/2)
                    
                    painter.setFont(font)
                    painter.setPen(ResourceCache.get_pen("#000000", 1))
                    painter.drawText(rect.translated(1, 1), Qt.AlignCenter, v_str)
                    painter.setPen(ResourceCache.get_pen("#ffffff", 1))
                    painter.drawText(rect, Qt.AlignCenter, v_str)


    def get_y_for_price(self, price, window):
        center = window.view_center_price
        eff_tick = window.tick_size * window.compression
        y_diff = (center - price) / eff_tick * window.row_height
        return self.height() / 2 + y_diff

class RulerOverlay(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.pct_text = ""
        self.hide()

    def update_pos(self, y, text, color=None):
        win = get_ladder_win(self)
        self.setFixedHeight(win.row_height)
        self.pct_text = text
        self.override_color = color
        self.move(0, y)
        self.show()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        
        # Default ruler color (purple/blue) or Red/Green for SL/TP
        bg_col = self.override_color if getattr(self, 'override_color', None) else "#5000ff"
        border_col = "white"
        
        painter.fillRect(self.rect().adjusted(0, 0, 0, -1), ResourceCache.get_color(bg_col, 110))
        painter.setPen(ResourceCache.get_pen(border_col, 1))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        
        text_w = 75
        side_bg = ResourceCache.get_color(bg_col).darker(150)
        painter.fillRect(0, 0, text_w, self.height() - 1, side_bg)
        painter.setPen(Qt.white)
        f_size = max(6, min(10, int(self.height() * 0.55)))
        painter.setFont(ResourceCache.get_font("Consolas", f_size, True))
        painter.drawText(QRect(0, 0, text_w, self.height() - 1), Qt.AlignCenter, getattr(self, 'pct_text', ''))
class PriceLayer(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.orders = []
        self.ruler_overlay = RulerOverlay(self)
        
        # Grid Cache (Sprite)
        self._grid_cache = None
        self._cache_symbol = ""
        self._cache_tick = 0
        self._cache_comp = 0
        self._cache_width = 0
        self._cache_base_price = 0
        self._frame_pixmap = None  # Full frame cache
        self._frame_dirty = True

    def mousePressEvent(self, event):
        win = get_ladder_win(self)
        if not hasattr(win, 'place_order_at'): return
        
        y = event.y()
        row_h = win.row_height
        i = y // row_h
        mid_idx = (self.height() // row_h) // 2
        step = win.tick_size * win.compression
        base_price = quantize(win.view_center_price, step)
        price = quantize(base_price + (mid_idx - i) * step, step)
        
        if getattr(win, 'sl_tp_key_pressed', False):
            # SL/TP Mode: Call the specialized method
            if hasattr(win, 'place_sl_tp_at'):
                side = 1 if event.button() == Qt.LeftButton else 3
                win.place_sl_tp_at(price, side)
            return

        if getattr(win, 'pendings_key_pressed', False):
            # Pending Mode: Call the specialized method
            if hasattr(win, 'place_pending_at'):
                side = 1 if event.button() == Qt.LeftButton else 3
                win.place_pending_at(price, side)
            return

        if event.button() == Qt.LeftButton:
            win.place_order_at(price, win.default_vol, 1) # Side 1 = Buy
        elif event.button() == Qt.RightButton:
            win.place_order_at(price, win.default_vol, 3) # Side 3 = Sell

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.ruler_overlay.setFixedWidth(self.width())
        self._frame_dirty = True

    def mouseMoveEvent(self, event):
        win = get_ladder_win(self)
        row_h = win.row_height
        y = event.y()
        i = y // row_h
        y_snap = i * row_h
        
        # Calculate text for ruler
        step = win.tick_size * win.compression
        vcp = win.view_center_price
        mid_idx = (self.height() // row_h) // 2
        base_price = quantize(vcp, step)
        price = base_price + (mid_idx - i) * step
        
        ref_p = win.last_price if hasattr(win, 'last_price') and win.last_price else vcp
        pct = ((price / ref_p) - 1) * 100 if ref_p else 0
        text = f"{pct:+.2f}%"

        # Determined ruler color if SL/TP hotkey is held
        ruler_color = None
        if getattr(win, 'sl_tp_key_pressed', False) and hasattr(win, 'current_position') and win.current_position:
            pos = win.current_position
            pos_side = pos['side'] # 1=Long, 2=Short
            entry = pos['entryPrice']
            
            is_profit = (price > entry) if pos_side == 1 else (price < entry)
            ruler_color = "#008800" if is_profit else "#880000" # Green for TP, Red for SL
            
            # Update text to show PNL at this target price
            pnl_pct = ((price - entry) / entry * 100) if pos_side == 1 else ((entry - price) / entry * 100)
            text = f"{pnl_pct:+.2f}%"
        elif getattr(win, 'pendings_key_pressed', False):
            # Special color for Pending/Deferred Orders (Cyan)
            ruler_color = "#00ffff"
            text = f"{text}"

        # Update overlay independently of PriceLayer repaint
        self.ruler_overlay.update_pos(y_snap, text, ruler_color)
        win.mouse_price = price

    def leaveEvent(self, event):
        win = get_ladder_win(self)
        win.mouse_price = None
        self.ruler_overlay.hide()

    def _render_grid_cache(self, win):
        """Pre-renders 300 rows of grid and labels once to a QPixmap."""
        row_h = win.row_height
        # Render a taller strip to allow for fractional scrolling (e.g., 300 visible + buffers)
        cache_rows = 500 
        h = cache_rows * row_h
        w = self.width()
        
        self._grid_cache = QPixmap(w, h)
        self._grid_cache.fill(Qt.transparent)
        
        painter = QPainter(self._grid_cache)
        pen_grid = ResourceCache.get_pen("#323232")
        f_size = max(6, min(11, int(row_h * 0.55)))
        font_normal = ResourceCache.get_font("Consolas", f_size)
        c_white = ResourceCache.get_color("white")
        
        step = win.tick_size * win.compression
        vcp = win.view_center_price
        base_price = quantize(vcp, step)
        
        # Draw from -100 rows to +400 rows relative to base_price
        for i in range(cache_rows):
            y = i * row_h
            # Draw grid line
            painter.setPen(pen_grid)
            painter.drawLine(0, y + row_h - 1, w, y + row_h - 1)
            
            # Draw price label
            # Row 100 in cache is theRow with base_price
            p = base_price + (100 - i) * step
            p_f = format_price(p, win.tick_size)
            px = LabelCache.get_label(p_f, font_normal, c_white)
            painter.drawPixmap(w - px.width() - 5, y + (row_h - px.height()) // 2, px)
            
        painter.end()
        self._cache_tick = win.tick_size
        self._cache_comp = win.compression
        self._cache_width = w
        self._cache_symbol = win.current_symbol
        self._cache_base_price = base_price
        self._cache_row_h = win.row_height

    def update_orders(self, orders):
        self.orders = orders
        self._frame_dirty = True
        self.update()

    def mark_dirty(self):
        self._frame_dirty = True

    def get_required_width(self, win):
        """Calculates minimum width needed for the price string."""
        from PyQt5.QtGui import QFont, QFontMetrics
        from universal_ladder.utils.helpers import format_price
        f_size = max(6, min(11, int(win.row_height * 0.55)))
        font = QFont("Consolas", f_size)
        metrics = QFontMetrics(font)
        sample = format_price(win.view_center_price or 1234.56, win.tick_size)
        # Add generous padding for the bars and margins (approx 15px margins + 35px minimum bar space)
        return metrics.width(sample) + 60

    def paintEvent(self, event):
        win = get_ladder_win(self)
        if not hasattr(win, 'order_book_mexc') or not win.view_center_price: return

        # --- Auto-Invalidate cache if view params changed (Scroll, Zoom, Mode) ---
        vcp = win.view_center_price
        step = win.tick_size * win.compression
        disp = getattr(win, 'display_mode', 'USD')
        src = getattr(win, 'active_source', 'MEXC')
        
        if (not hasattr(self, '_last_vcp') or self._last_vcp != vcp or 
            self._last_step != step or self._last_disp != disp or 
            self._last_src != src or getattr(self, '_last_row_h', 0) != win.row_height):
            self._frame_dirty = True
            self._last_vcp = vcp
            self._last_step = step
            self._last_disp = disp
            self._last_src = src
            self._last_row_h = win.row_height

        # --- Frame Cache Logic ---
        if not self._frame_dirty and self._frame_pixmap is not None and \
           self._frame_pixmap.size() == self.size():
            painter = QPainter(self)
            painter.drawPixmap(0, 0, self._frame_pixmap)
            return

        # Render fresh frame to pixmap
        from PyQt5.QtGui import QPixmap
        pixmap = QPixmap(self.width(), self.height())
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)

        # Constants
        row_h = win.row_height
        step = win.tick_size * win.compression
        vcp = win.view_center_price
        base_price = quantize(vcp, step)
        num_rows = self.height() // row_h
        if num_rows > 300: num_rows = 300
        mid_idx = num_rows // 2
        
        # 1. Sprite Grid Caching
        if (self._grid_cache is None or self._cache_tick != win.tick_size or 
            self._cache_comp != win.compression or self._cache_width != self.width() or
            self._cache_symbol != win.current_symbol or self._cache_base_price != base_price or
            getattr(self, '_cache_row_h', 0) != win.row_height):
            self._render_grid_cache(win)
            
        dy = (vcp - base_price) / step * row_h
        offset_y = (mid_idx - 100) * row_h + dy

        # 2. Static Elements (Highlights, Bars, Volume labels)
        active_src = win.active_source
        active_src_lower = active_src.lower()
        buckets = getattr(win, 'cached_buckets', {})
        if not buckets: return

        pri_buckets = buckets.get(active_src_lower, {})
        pri_ask_buckets = pri_buckets.get('asks', {})
        pri_bid_buckets = pri_buckets.get('bids', {})
        
        c_buy = win.color_buy; c_sell = win.color_sell
        f_size = max(6, min(11, int(row_h * 0.55)))
        font_normal = ResourceCache.get_font("Consolas", f_size)
        font_bold = ResourceCache.get_font("Consolas", f_size, True)
        c_white = ResourceCache.get_color("white")
        
        exchanges = [
            ('mexc', ResourceCache.get_color(win.color_mexc), getattr(win, 'threshold_significant', 1000000.0)),
            ('binance', ResourceCache.get_color(win.color_binance), getattr(win, 'threshold_binance_sig', 1000000.0)),
            ('okx', ResourceCache.get_color(win.color_okx), getattr(win, 'threshold_okx_sig', 1000000.0)),
            ('bybit', ResourceCache.get_color(win.color_bybit), getattr(win, 'threshold_bybit_sig', 1000000.0)),
            ('gate', ResourceCache.get_color(win.color_gate), getattr(win, 'threshold_gate_sig', 1000000.0)),
            ('bitget', ResourceCache.get_color(win.color_bitget), getattr(win, 'threshold_bitget_sig', 1000000.0)),
            ('kucoin', ResourceCache.get_color(win.color_kucoin), getattr(win, 'threshold_kucoin_sig', 1000000.0)),
            ('aster', ResourceCache.get_color(win.color_aster), getattr(win, 'threshold_aster_sig', 1000000.0))
        ]
        ex_fast = []
        for ex_n, ex_c, ex_t in exchanges:
            ex_fast.append((ex_n, ex_c, ex_t, win.get_adjusted_vol(1.0, ex_n.upper())))
        active_mult = win.get_adjusted_vol(1.0, active_src)

        max_book_vol = 1.0
        if active_src == "MEXC": max_book_vol = exchanges[0][2]
        elif active_src == "BINANCE": max_book_vol = exchanges[1][2]
        elif active_src == "OKX": max_book_vol = exchanges[2][2]
        elif active_src == "BYBIT": max_book_vol = exchanges[3][2]
        elif active_src == "BITGET": max_book_vol = exchanges[5][2]
        elif active_src == "KUCOIN": max_book_vol = exchanges[6][2]
        elif active_src == "ASTER": max_book_vol = exchanges[7][2]
        else: max_book_vol = exchanges[4][2]
        
        if max_book_vol < 1.0: max_book_vol = 1.0

        my_orders = getattr(self, 'orders', [])
        best_bid_idx = max(pri_bid_buckets.keys(), default=-1)
        best_ask_idx = min(pri_ask_buckets.keys(), default=-1)

        # --- Pre-calculate Significant Borders Map ---
        # bucket_idx -> [color_index]
        sig_map = {}
        hidden = getattr(win, 'hidden_tapes', [])
        for ex_n, ex_c, ex_t, ex_m in ex_fast:
            if ex_n.lower() in hidden: continue
            ex_b = buckets.get(ex_n, {})
            # Get book threshold for this exchange (calculated in fetch_volume_analysis)
            book_t = getattr(win, f'threshold_{ex_n}_book', 0)
            
            # Check all asks/bids for this exchange once
            for side in ['asks', 'bids']:
                for b_idx, q in ex_b.get(side, {}).items():
                    # Calculate USD value of this bucket
                    v_usd = q * ex_m * (b_idx * win.compression * win.tick_size)
                    # Condition: Must exceed BOTH REST average threshold AND book top-N% threshold
                    if v_usd > ex_t and v_usd > book_t:
                        if b_idx not in sig_map: sig_map[b_idx] = []
                        if ex_c not in sig_map[b_idx]:
                            sig_map[b_idx].append(ex_c)

        # Optimization: Single Loop for Backgrounds, PNL, Bars
        for i in range(-1, num_rows + 1):
            y = i * row_h + dy
            p = base_price + (mid_idx - i) * step
            p_steps = round(p / win.tick_size)
            bucket_idx = p_steps // win.compression
            pq = bucket_idx * win.compression * win.tick_size

            # 1. Position PNL Background
            pos = getattr(win, 'current_position', None)
            if pos and pos.get('size', 0) > 0 and pos.get('entryPrice', 0) > 0:
                entry = pos['entryPrice']
                last_p = getattr(win, 'last_price', entry)
                p_min = min(entry, last_p)
                p_max = max(entry, last_p)
                if p_min <= pq <= p_max:
                    is_profit = (last_p >= entry) if pos['side'] == 1 else (last_p <= entry)
                    pnl_col = ResourceCache.get_color(c_buy if is_profit else c_sell, 35)
                    painter.fillRect(0, int(y), self.width(), row_h - 1, pnl_col)

            # 2. Backgrounds (Low layer: Bid/Ask)
            bid_ask_bg = None
            if bucket_idx == best_bid_idx:
                bid_ask_bg = ResourceCache.get_color(win.color_best_bid)
            elif bucket_idx == best_ask_idx:
                bid_ask_bg = ResourceCache.get_color(win.color_best_ask)
            
            if bid_ask_bg:
                painter.fillRect(0, int(y), self.width(), row_h - 1, bid_ask_bg)

            # 3. Volume Bars
            ask_vol = pri_ask_buckets.get(bucket_idx, 0)
            bid_vol = pri_bid_buckets.get(bucket_idx, 0)
            vol = ask_vol if ask_vol > 0 else (bid_vol if bid_vol > 0 else 0)
            is_sell = (ask_vol > 0)

            if vol > 0:
                v_real = vol * active_mult
                usd_v = v_real * pq
                bar_w = int(min(1.0, usd_v / max_book_vol) * self.width())
                # Restore alpha 255 for bars (Reverting user report about broken colors)
                painter.fillRect(0, int(y), bar_w, row_h - 1, ResourceCache.get_color(c_sell if is_sell else c_buy))

        # 4. Grid Sprite (Draw over backgrounds/bars, but under own orders)
        painter.drawPixmap(0, int(offset_y), self._grid_cache)

        # 5. Foregrounds & Orders Pass (Top layer)
        painter.setFont(font_bold)
        for i in range(-1, num_rows + 1):
            y = i * row_h + dy
            p = base_price + (mid_idx - i) * step
            p_steps = round(p / win.tick_size)
            bucket_idx = p_steps // win.compression
            pq = bucket_idx * win.compression * win.tick_size

            # Significant borders from pre-calculated map
            if bucket_idx in sig_map:
                for color in sig_map[bucket_idx]:
                    pw_sig = max(1, min(3, int(row_h * 0.15)))
                    painter.setPen(ResourceCache.get_pen(color.name(), pw_sig))
                    painter.drawRect(1, int(y) + 1, self.width() - 3, row_h - 2)

            # Own order highlights
            has_order = False
            order_side = 0
            order_vol = 0
            order_type = 'limit'
            if my_orders:
                for o in my_orders:
                    if abs(pq - o.get('price', 0)) < step * 0.51:
                        is_buy = (o.get('side') == 1)
                        order_type = o.get('type', 'limit').lower()
                        
                        if order_type != 'limit':
                            if 'stop' in order_type:
                                bg_c = "#ff8c00" # Orange for Stop
                                border_c = "#ff8c00"
                            elif 'take' in order_type:
                                bg_c = "#d500f9" # Purple for Take Profit
                                border_c = "#d500f9"
                            else:
                                bg_c = win.color_my_buy_bg if is_buy else win.color_my_sell_bg
                                border_c = win.color_my_buy_border if is_buy else win.color_my_sell_border
                        else:
                            bg_c = win.color_my_buy_bg if is_buy else win.color_my_sell_bg
                            border_c = win.color_my_buy_border if is_buy else win.color_my_sell_border

                        # Full row highlight OVER the grid
                        painter.fillRect(0, int(y), self.width(), row_h - 1, ResourceCache.get_color(bg_c, 180))
                        
                        pw_own = max(1, min(2, int(row_h * 0.12)))
                        painter.setPen(ResourceCache.get_pen(border_c, pw_own))
                        painter.drawRect(1, int(y) + 1, self.width() - 3, row_h - 2)
                        
                        has_order = True
                        order_side = o.get('side')
                        order_vol = float(o.get('vol', o.get('origQty', 0)))
                        break

            # Own order details (flags)
            if has_order and (order_vol > 0 or order_type != 'limit'):
                is_buy = (order_side == 1)
                
                if order_vol == 0 and order_type != 'limit':
                    vol_str = "SL" if 'stop' in order_type else ("TP" if 'take' in order_type else "CLOSE")
                else:
                    disp_vol = win.get_adjusted_vol(order_vol, active_src)
                    v_val = disp_vol * (pq if win.display_mode == 'USD' else 1)
                    vol_str = f"{format_value(v_val, win.display_mode)}"
                    if order_type != 'limit':
                        vol_str = f"SL {vol_str}" if 'stop' in order_type else f"TP {vol_str}"
                
                price_w = min(110, int(self.width() * 0.55)) # Wider for prefix
                rect_x = self.width() - price_w - 5
                
                # Flag background
                if order_type != 'limit':
                    if 'stop' in order_type:
                        bg_color_btn = ResourceCache.get_color("#ff8c00", 255)
                        text_color = "black"
                    else:
                        bg_color_btn = ResourceCache.get_color("#d500f9", 255)
                        text_color = "white"
                else:
                    bg_color_btn = ResourceCache.get_color(win.color_buy if is_buy else win.color_sell, 255)
                    text_color = "black" if is_buy else "white"

                painter.fillRect(rect_x, int(y) + 1, price_w + 5, row_h - 2, bg_color_btn)
                painter.setPen(ResourceCache.get_pen(text_color))
                painter.setFont(font_bold)
                painter.drawText(QRect(rect_x, int(y), price_w, row_h), Qt.AlignRight | Qt.AlignVCenter, vol_str)

            # 6. Volume Text
            ask_vol = pri_ask_buckets.get(bucket_idx, 0)
            bid_vol = pri_bid_buckets.get(bucket_idx, 0)
            vol = ask_vol if ask_vol > 0 else (bid_vol if bid_vol > 0 else 0)
            if vol > 0:
                is_best = (bucket_idx == best_bid_idx or bucket_idx == best_ask_idx)
                painter.setFont(font_bold if is_best else font_normal)
                painter.setPen(c_white)
                v_real = vol * active_mult
                v_f = format_value(v_real * (pq if win.display_mode == "USD" else 1), win.display_mode)
                painter.drawText(QRect(5, int(y), self.width()-10, row_h), Qt.AlignLeft | Qt.AlignVCenter, v_f)

        painter.end()
        self._frame_pixmap = pixmap
        self._frame_dirty = False
        
        # Finally blit the fresh frame to the widget
        final_painter = QPainter(self)
        final_painter.drawPixmap(0, 0, self._frame_pixmap)
