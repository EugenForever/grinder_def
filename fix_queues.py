import re

file_path = 'charts/chart_streams.py'
with open(file_path, 'r', encoding='utf-8') as f:
    content = f.read()

# 1. Replace standard _push put_nowait
target1 = r'self\.queue\.put_nowait\(PriceSnapshot\(timestamp=timestamp, prices=\{ex: v\}\)\)'
replacement1 = '''snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass'''
content = re.sub(target1, replacement1, content)

# 2. Replace DEX put_nowait
target2 = r'self\.queue\.put_nowait\(PriceSnapshot\(timestamp=dex_ts, prices=\{"dex": v\}, dex_liquidity=liq, dex_volume=vol\)\)'
replacement2 = '''snap = PriceSnapshot(timestamp=dex_ts, prices={"dex": v}, dex_liquidity=liq, dex_volume=vol)
                    try: self.queue.put_nowait(snap)
                    except queue.Full:
                        try: self.queue.get_nowait()
                        except queue.Empty: pass
                        try: self.queue.put_nowait(snap)
                        except queue.Full: pass'''
content = re.sub(target2, replacement2, content)

with open(file_path, 'w', encoding='utf-8') as f:
    f.write(content)
print('Replaced successfully.')
