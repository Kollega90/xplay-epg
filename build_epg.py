#!/usr/bin/env python3
"""Сжимает большой XMLTV (.xml / .xml.gz, ~200 МБ) для XPlayTv.

Выход (рядом с выходным файлом):
  epg.json         - как раньше: ближайшие ~24 часа, названия каналов, описания у 2 ближайших передач;
                     у каждого канала добавлено поле f - имя файла с полной программой (стабильный хеш id)
  d/<f>.json       - лёгкая программа канала (-3..+24 ч, описания до 1500 символов) для мгновенных описаний в списке
  ch/<f>.json      - полная программа канала: от 7 суток назад до 7 суток вперёд, с описаниями (для экрана «Программа и архив»)

Использование: python3 build_epg.py вход.xml[.gz] выход.json [запасной.xml[.gz]]
  переменные (2026-12-18, сборка epg.one для iLook/Edem): EPG_ICONS=1 — у канала поле i (логотип из <icon src>);
  EPG_KEEP_EMPTY=1 — в epg.json и каналы без передач (n + i, без f/p: логотип и сопоставление);
  EPG_HOURS_AHEAD — главный epg.json вперёд, часов (по умолчанию 24)
  запасной источник (те же id каналов): у каналов без передач на ближайшие FILL_AHEAD_H часов
  будущее берётся из него; прошлое (архив) остаётся из основного."""
import sys, os, gzip, json, time, calendar, re, hashlib, xml.etree.ElementTree as ET

HOURS_AHEAD = int(os.environ.get('EPG_HOURS_AHEAD', '24'))   # главный epg.json: вперёд
HOURS_BACK = 3          # главный epg.json: назад (на случай ушедших часов пояса/задержки)
DESC_FOR = 0            # главный epg.json без описаний (как OTT: описания приложение догружает из d/<f>.json для видимых строк). Было 1 — главный файл ~6.7 МБ > лимита localStorage ТВ
DESC_MAX = 1500

QD_BACK_H = 3           # d/<f>.json (лёгкие файлы для мгновенных описаний в списке): назад
QD_AHEAD_H = 24         # ... и вперёд
QD_DESC_MAX = 1500      # описание в лёгком файле (как в ch/<f>.json)
CH_BACK_H = 7 * 24 + 2  # файлы каналов: назад (архив у провайдера 7 суток)
CH_AHEAD_H = 7 * 24 + 2  # файлы каналов: вперёд (как у OTTPlay — неделя; сколько реально, зависит от источника)
CH_DESC_AHEAD_H = 7 * 24 + 2   # 1.7.64: описания у будущих передач на всю неделю (было 48 ч; ch/ ~133 → ~200 МБ, предел MAX_TOTAL)
CH_DESC_MAX = 1500
ICONS = os.environ.get('EPG_ICONS') == '1'
KEEP_EMPTY = os.environ.get('EPG_KEEP_EMPTY') == '1'
MAX_TOTAL = int(os.environ.get('EPG_MAX_TOTAL_MB', '300')) * 1024 * 1024   # предел суммарного размера файлов каналов
# если файлы получаются слишком большими: (длина описания, описания только у передач, закончившихся не раньше N секунд назад; None = у всех)
LEVELS = [(CH_DESC_MAX, None), (400, None), (200, 36 * 3600), (0, 0)]


def ts(s):
    m = re.match(r'^(\d{4})(\d\d)(\d\d)(\d\d)(\d\d)(\d\d)?\s*([+-]\d{4})?', s or '')
    if not m: return 0
    t = calendar.timegm((int(m[1]), int(m[2]), int(m[3]), int(m[4]), int(m[5]), int(m[6] or 0)))
    if m[7]:
        off = (int(m[7][1:3]) * 60 + int(m[7][3:5])) * 60
        t -= off if m[7][0] == '+' else -off
    return t


NN_RE = re.compile(r'(?:(?<=[.!?\u2026\u00bb"\u201d)\]:;])|^)(?:nn)+(?=[\s\u0410-\u042f\u0406\u0407\u0404\u0490A-Z0-9\u00ab"\u201c(\-\u2013\u2014]|$)')


def clean(d):
    # провайдер пишет перенос строки как «nn» (после знака препинания, перед заглавной); слова с «nn» внутри (ODonnell) не трогаем
    d = (d or '').strip().replace('\\n', ' ')
    return NN_RE.sub(' ', d).strip()


def fname(cid, used):
    n = 10
    while True:
        h = hashlib.md5(cid.encode('utf-8')).hexdigest()[:n]
        if used.get(h, cid) == cid:
            used[h] = cid
            return h
        n += 2


def dedupe(lst):
    # в источнике бывают дубли: одна и та же передача много раз с разницей в минуту - оставляем первую
    ded = []
    for p in lst:
        if ded and p[2] == ded[-1][2] and p[0] < ded[-1][1]:
            if len(p[3]) > len(ded[-1][3]): ded[-1][3] = p[3]
            continue
        ded.append(p)
    return ded


def drop_umbrella(lst):
    # в источнике бывают «накрывающие» записи на сутки (одна передача поверх всей сетки): удаляем запись длиннее 5 ч,
    # если внутри неё целиком лежат 2 и больше других передач
    if len(lst) < 3: return lst
    res = []
    for p in lst:
        if p[1] - p[0] > 5 * 3600:
            inner = 0
            for q in lst:
                if q is not p and q[0] >= p[0] and q[1] <= p[1]:
                    inner += 1
                    if inner >= 2: break
            if inner >= 2: continue
        res.append(p)
    return res


def write_channels(chdir, wide, files, now, desc_max, desc_from):
    os.makedirs(chdir, exist_ok=True)
    for old in os.listdir(chdir):
        if old.endswith('.json'): os.remove(os.path.join(chdir, old))
    total = 0
    for cid, lst in wide.items():
        rows = []
        for p in lst:
            d = p[3][:desc_max] if desc_max and (desc_from is None or p[1] >= now - desc_from) and p[0] < now + CH_DESC_AHEAD_H * 3600 else ''
            rows.append([p[0], p[1], p[2], d] if d else [p[0], p[1], p[2]])
        path = os.path.join(chdir, files[cid] + '.json')
        with open(path, 'w', encoding='utf-8') as o:
            json.dump({'v': 1, 'g': now, 'p': rows}, o, ensure_ascii=False, separators=(',', ':'))
        total += os.path.getsize(path)
    return total


ICON = {}   # id канала -> адрес логотипа (<icon src>), только при EPG_ICONS=1


def parse(src, wlo, whi):
    names, wide = {}, {}
    if not src or not os.path.exists(src) or os.path.getsize(src) == 0: return names, wide
    f = open(src, 'rb')
    magic = f.read(2); f.seek(0)
    if magic == b'\x1f\x8b': f = gzip.GzipFile(fileobj=f)
    try:
        for ev, el in ET.iterparse(f, events=('end',)):
            if el.tag == 'channel':
                cid = el.get('id')
                for d in el.findall('display-name'):
                    if d.text:
                        names.setdefault(cid, [])
                        if d.text.strip() not in names[cid]: names[cid].append(d.text.strip())
                if ICONS and cid not in ICON:
                    ic = el.find('icon')
                    if ic is not None and ic.get('src'): ICON[cid] = ic.get('src').strip()
                el.clear()
            elif el.tag == 'programme':
                a, b = ts(el.get('start')), ts(el.get('stop'))
                cid = el.get('channel')
                if a and b and b > wlo and a < whi and cid and not cid.lower().startswith('no_epg'):
                    t = el.find('title'); d = el.find('desc')
                    wide.setdefault(cid, []).append([a, b, (t.text or '').strip() if t is not None else '',
                                                     clean(d.text)[:max(DESC_MAX, CH_DESC_MAX) + 50] if d is not None else ''])
                el.clear()
    except ET.ParseError as e:
        print('parse error in %s: %s (берём, что успели разобрать)' % (src, e))
    return names, wide


FILL_AHEAD_H = 6   # запасной источник: канал без передач на ближайшие N часов в основном берёт будущее из запасного
TAIL_AHEAD_H = 24  # 2026-12-14: основной обрывается раньше, чем через N часов, — продолжаем программу запасным после его конца
                   # (14.12 сборка 05:59 из only4 закончилась до вечера, а GitHub пропустил 4 запуска — на ТВ к 23:00 программы не было)


def fill_from(names, wide, names2, wide2, now):
    # основной источник главный; запасной (те же id каналов) подставляет только будущее у каналов, где в основном пусто.
    # Каналы, которых нет в основном источнике, не добавляем (если основной не скачался вовсе - запасной становится основным).
    known = set(names) | set(wide)
    soon = now + FILL_AHEAD_H * 3600
    tail = now + TAIL_AHEAD_H * 3600
    filled = []
    tailed = []
    for cid, l2 in wide2.items():
        if known and cid not in known: continue
        l1 = wide.get(cid, [])
        if any(p[1] > now and p[0] < soon for p in l1):
            # основной на ближайшие часы есть — но если он кончается раньше TAIL_AHEAD_H, продолжаем запасным с его конца
            end = max(p[1] for p in l1)
            if end >= tail: continue
            ext = [p for p in l2 if p[0] >= end - 60 and p[1] > end]
            if not ext: continue
            wide[cid] = l1 + ext
            tailed.append(cid)
            continue
        fut = [p for p in l2 if p[1] > now]
        if not any(p[0] < soon for p in fut): continue
        wide[cid] = [p for p in l1 if p[1] <= now] + fut
        if not names.get(cid) and names2.get(cid): names[cid] = names2[cid]
        filled.append(cid)
    print('tail-extended from fallback: %d channels' % len(tailed))
    return filled


def main(src, dst, src2=None):
    now = int(time.time())
    lo, hi = now - HOURS_BACK * 3600, now + HOURS_AHEAD * 3600
    wlo, whi = now - CH_BACK_H * 3600, now + CH_AHEAD_H * 3600
    names, wide = parse(src, wlo, whi)
    print('main source: %d channels, %d with programmes' % (len(names), len(wide)))
    if src2:
        names2, wide2 = parse(src2, wlo, whi)
        print('fallback source: %d channels, %d with programmes' % (len(names2), len(wide2)))
        filled = fill_from(names, wide, names2, wide2, now)
        print('filled from fallback: %d channels%s' % (len(filled), (' (' + ', '.join(sorted(filled)[:15]) + (' ...' if len(filled) > 15 else '') + ')') if filled else ''))
    out, used, files = {}, {}, {}
    for cid in list(wide):
        lst = drop_umbrella(dedupe(sorted(wide[cid], key=lambda x: x[0])))
        if not lst:
            del wide[cid]; continue
        wide[cid] = lst
        files[cid] = fname(cid, used)
    for cid, lst in wide.items():
        main_l = [list(p) for p in lst if p[1] > lo and p[0] < hi]
        k = 0
        for p in main_l:
            if p[1] > now and k < DESC_FOR:
                p[3] = p[3][:DESC_MAX]; k += 1
            else:
                p[3] = ''
        out[cid] = {'n': names.get(cid, []), 'f': files[cid], 'p': [p if p[3] else p[:3] for p in main_l]}
        if cid in ICON: out[cid]['i'] = ICON[cid]
    if KEEP_EMPTY:
        ne = 0
        for cid in names:
            if cid in out or cid.lower().startswith('no_epg'): continue
            out[cid] = {'n': names[cid]}
            if cid in ICON: out[cid]['i'] = ICON[cid]
            ne += 1
        print('channels without programmes kept (names/icons): %d' % ne)
    with open(dst, 'w', encoding='utf-8') as o:
        json.dump({'v': 1, 'g': now, 'c': out}, o, ensure_ascii=False, separators=(',', ':'))
    # d/<f>.json: передачи от -3 ч до +24 ч с описаниями (5-15 КБ) - приложение заранее грузит их для видимой страницы списка (как OTT)
    qdir = os.path.join(os.path.dirname(os.path.abspath(dst)), 'd')
    os.makedirs(qdir, exist_ok=True)
    for old in os.listdir(qdir):
        if old.endswith('.json'): os.remove(os.path.join(qdir, old))
    qlo, qhi, qtot = now - QD_BACK_H * 3600, now + QD_AHEAD_H * 3600, 0
    for cid, lst in wide.items():
        rows = []
        for p in lst:
            if p[1] > qlo and p[0] < qhi:
                d = p[3][:QD_DESC_MAX]
                rows.append([p[0], p[1], p[2], d] if d else [p[0], p[1], p[2]])
        path = os.path.join(qdir, files[cid] + '.json')
        with open(path, 'w', encoding='utf-8') as o:
            json.dump({'v': 1, 'g': now, 'p': rows}, o, ensure_ascii=False, separators=(',', ':'))
        qtot += os.path.getsize(path)
    print('d/: %d files, %.1f MB' % (len(wide), qtot / 1048576.0))
    chdir = os.path.join(os.path.dirname(os.path.abspath(dst)), 'ch')
    total = 0
    for desc_max, desc_from in LEVELS:
        total = write_channels(chdir, wide, files, now, desc_max, desc_from)
        print('channel files: desc_max=%s total=%.1f MB' % (desc_max, total / 1048576.0))
        if total <= MAX_TOTAL: break
    n = sum(len(v.get('p', [])) for v in out.values())
    nw = sum(len(v) for v in wide.values())
    print('channels with programmes:', len(out), 'main programmes:', n, 'channel files:', len(wide), 'file programmes:', nw)
    print('epg.json: %.1f MB, ch/: %.1f MB' % (os.path.getsize(dst) / 1048576.0, total / 1048576.0))


if __name__ == '__main__':
    if len(sys.argv) not in (3, 4): sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) == 4 else None)
