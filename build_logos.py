# -*- coding: utf-8 -*-
"""2026-12-19: логотипы epg.one -> на github.io (ТВ не достаёт epg.one/img: таймаут 90 с).
python3 build_logos.py <eo.new/epg.json> <eo.new/logo> [<старый eo/logo>]
Поле i каждого канала заменяется на BASE + имя файла; не скачался — поле i убирается."""
import sys, os, json, hashlib, shutil, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
BASE = 'https://kollega90.github.io/xplay-epg/eo/logo/'
MAXB = 150 * 1024
TOTAL = 80 * 1024 * 1024
DEADLINE = time.time() + 480   # общий бюджет 8 мин; не успели — без логотипа (дозагрузим в следующем запуске)
FAILS = [0]
src, out, old = sys.argv[1], sys.argv[2], (sys.argv[3] if len(sys.argv) > 3 else '')
d = json.load(open(src, encoding='utf-8'))
os.makedirs(out, exist_ok=True)
def fname(u):
    e = os.path.splitext(u.split('?')[0])[1].lower()
    if e not in ('.png', '.jpg', '.jpeg', '.gif', '.webp'): e = '.png'
    return hashlib.sha1(u.encode('utf-8')).hexdigest()[:16] + e
urls = {}
for k, v in d['c'].items():
    if v.get('i'): urls[v['i']] = fname(v['i'])
print('unique logos', len(urls))
def get(item):
    u, f = item
    dst = os.path.join(out, f)
    if os.path.exists(dst): return u, f, 'have'
    if old and os.path.exists(os.path.join(old, f)):
        shutil.copy(os.path.join(old, f), dst); return u, f, 'cache'
    for cand in (u, u.replace('http://', 'https://', 1)):
        if time.time() > DEADLINE: break
        try:
            r = urllib.request.urlopen(urllib.request.Request(cand, headers={'User-Agent': 'Mozilla/5.0'}), timeout=8)
            b = r.read(MAXB + 1)
            if 0 < len(b) <= MAXB:
                open(dst, 'wb').write(b); return u, f, 'ok'
        except Exception:
            pass
    return u, f, 'fail'
res = {}
with ThreadPoolExecutor(16) as ex:
    for u, f, s in ex.map(get, urls.items()): res[u] = (f, s)
cnt = {}
for u, (f, s) in res.items(): cnt[s] = cnt.get(s, 0) + 1
print('result', cnt)
tot = sum(os.path.getsize(os.path.join(out, f)) for f in os.listdir(out))
print('logo MB %.1f' % (tot / 1048576.0))
assert tot < TOTAL, 'logos too big'
good = {u for u, (f, s) in res.items() if s != 'fail'}
for k, v in d['c'].items():
    if v.get('i'):
        if v['i'] in good: v['i'] = BASE + res[v['i']][0]
        else: del v['i']
json.dump(d, open(src, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
