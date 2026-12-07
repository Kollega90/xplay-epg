# Разовая проверка запасных источников телепрограммы: размер, сколько каналов с передачами на сегодня, есть ли 1+1
import urllib.request, gzip, time, re, io, xml.etree.ElementTree as ET
URLS = ['http://epg.one/epg.xml.gz', 'http://epg.one/epg2.xml.gz', 'http://epg.one/epg3.xml.gz', 'http://epg.one/epg-lite.xml.gz',
        'https://iptvx.one/epg/epg.xml.gz', 'https://iptvx.one/epg/epg_lite.xml.gz',
        'https://epg.pw/xmltv/epg_UA.xml.gz', 'https://iptv-epg.org/files/epg-ua.xml.gz', 'http://only4.tv/epg/epg.xml.gz']
now = int(time.time())
def ts(s):
    try:
        t = time.strptime(s[:14], '%Y%m%d%H%M%S'); v = int(time.mktime(t)) - time.timezone
        m = re.search(r'([+-])(\d\d)(\d\d)', s[14:])
        if m: v -= (1 if m.group(1) == '+' else -1) * (int(m.group(2)) * 3600 + int(m.group(3)) * 60)
        return v
    except Exception: return 0
for u in URLS:
    t0 = time.time()
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0'}), timeout=300)
        raw = r.read()
    except Exception as e:
        print('%-50s ERR %s' % (u, e)); continue
    f = io.BytesIO(raw)
    if raw[:2] == b'\x1f\x8b': f = gzip.GzipFile(fileobj=f)
    names = {}; fut = {}; nprog = 0; maxstop = 0
    try:
        for ev, el in ET.iterparse(f, events=('end',)):
            if el.tag == 'channel':
                names[el.get('id')] = [d.text for d in el.findall('display-name') if d.text]
                el.clear()
            elif el.tag == 'programme':
                nprog += 1; b = ts(el.get('stop') or ''); a = ts(el.get('start') or '')
                if b > maxstop: maxstop = b
                if b > now and a < now + 6 * 3600: fut[el.get('channel')] = fut.get(el.get('channel'), 0) + 1
                el.clear()
    except Exception as e:
        print('  parse error', e)
    pl = [(k, v[:2], fut.get(k, 0)) for k, v in names.items() if any('1+1' in x for x in v)]
    print('%-50s %.1f MB gz, %d ch, %d prog, ch with now..+6h: %d, max stop +%.1f h, %.0f s' % (u, len(raw) / 1048576.0, len(names), nprog, len(fut), (maxstop - now) / 3600.0, time.time() - t0))
    for x in pl[:8]: print('    1+1:', x)
