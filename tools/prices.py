#!/usr/bin/env python3
"""Keeps the prices in data.json current.

New prices are US camera-only prices from Focus Camera's listings, and from Pictureline's for the models Focus had
no camera-only listing for last time. Used prices are the low and high of MPB's US range for a model. The update
runs daily: every new price each day, and a share of the used pages, so each used price is read about once a week. Nothing here fetches a page: `plan` says which pages to look at, and `apply` takes what was
read from them, checks it, and updates data.json.

    python3 tools/prices.py plan > plan.tsv
        kind <TAB> camera id <TAB> page to open <TAB> what the page should be about

    python3 tools/prices.py apply readings.tsv [--date 2026-12-06] [--dry-run]
        readings.tsv holds one line per page looked at:
            used <TAB> id <TAB> slug <TAB> product name shown on the page <TAB> low <TAB> high
            used <TAB> id <TAB> slug <TAB> product name shown on the page <TAB> NONE      (the page exists, nothing on sale)
            used <TAB> id <TAB> slug <TAB> MISSING                                        (no such page)
            new  <TAB> id <TAB> title of the body-only listing <TAB> price      (Focus Camera)
            new  <TAB> id <TAB> MISSING
            new2 <TAB> id <TAB> title of the body-only listing <TAB> price      (Pictureline; used only when Focus has none)
            new2 <TAB> id <TAB> MISSING

            used_uk / used_eu <TAB> id <TAB> slug <TAB> name shown <TAB> low <TAB> high   (MPB UK in pounds, MPB EU in euros; NONE or MISSING)
            used2 <TAB> id <TAB> address <TAB> name shown <TAB> low <TAB> high   (Adorama used page; NONE or MISSING as for MPB)
            new3  <TAB> id <TAB> exact title <TAB> price       (Adorama product page, Pentax; or MISSING when it is not on sale new)
            lused <TAB> lens key <TAB> slug <TAB> name shown on the page <TAB> low <TAB> high    (MPB; NONE or MISSING as for cameras)
            lnew  <TAB> lens key <TAB> title of the lens-only listing <TAB> price             (Focus Camera; or MISSING)

    python3 tools/prices.py stopped <step> <message>
        records a run that stopped early in status.json (apply records a finished one)

A reading is ignored, and listed for review, when the page turns out to be about a different model, when a new
listing is a kit, a bundle or not new, or when the price has moved further than a week's change plausibly would.
"""
import datetime, json, os, re, sys, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, '..', 'data.json')
STATE = os.path.join(HERE, 'prices-state.json')
USED_PER_RUN = 60         # MPB pages looked at in one daily run; every camera comes round about once a week
NEW_TRIES = 8             # models with no MPB page on file that still get a guess once most pages are known
RETRY_DAYS = 42           # when every guess for a model has failed, start over after this long: MPB may list it by then
WINDOW = 7                # a price read within a week of the latest check counts as current
MAX_USED_MOVE = 0.40      # a used midpoint may move this far between checks
MAX_NEW_MOVE = 0.25       # so may a new price; sales rarely go deeper
NEW_LOOKS = 6             # cameras with no new price looked for at Focus each run, oldest look first
LENS_PER_RUN = 20
INTL_PER_RUN = 15         # cameras looked up at MPB UK and at MPB EU in one run each: every camera about every 25 days         # lens pages of each kind (MPB used, Focus new) looked at in one run, oldest first
NOISE = {'alpha', 'cyber', 'shot', 'cybershot', 'dsc', 'dc', 'dmc', 'ilce', 'slt', 'dslr', 'eos', 'lumix', 'powershot', 'coolpix', 'mark', 'digital', 'camera'}
# a special-firmware edition or a grey import is priced differently from the ordinary camera
NOT_A_BODY = re.compile(r'bundle|\bkit\b|open[ -]?box|\bused\b|refurb|renewed|gimbal|essentials|accessor|\bcage\b|firmware|\bjapan\b|international|monochrom|\bedition\b|\bhdf\b|\bwith\b.*\b(lens|mm)\b', re.I)


def load():
    d = json.load(open(DATA, encoding='utf-8'))
    f = d['fields']
    cams = {r[0]: dict(zip(f, r)) for r in d['rows']}
    state = json.load(open(STATE, encoding='utf-8')) if os.path.exists(STATE) else {}
    state.setdefault('mpb', {}); state.setdefault('checked', {})
    return d, cams, state


def dump(o):
    """data.json keeps one camera, one price and one lens system per line, so a price run shows up as a short difference."""
    j = lambda x: json.dumps(x, ensure_ascii=False, separators=(',', ':'))
    parts = ['{"v":%d,"asOf":%s,%s%s"lensAsOf":%s,' % (o['v'], j(o['asOf']), ('"to":%s,' % j(o['to'])) if o.get('to') else '',
                                                    ('"older":%s,' % j(o['older'])) if o.get('older') else '', j(o['lensAsOf']))]
    if o.get('lensTo'):
        parts[0] += '"lensTo":%s,' % j(o['lensTo'])
    parts.append('"fields":' + j(o['fields']) + ',\n"rows":[\n')
    parts.append(',\n'.join(j(r) for r in o['rows']))
    parts.append('\n],\n"est":{\n' + ',\n'.join(j(k) + ':' + j(v) for k, v in sorted(o['est'].items())) + '\n},\n')
    parts.append('"prices":{\n' + ',\n'.join(j(k) + ':' + j(v) for k, v in o['prices'].items()) + '\n},\n')
    parts.append('"stillNew":' + j(o['stillNew']) + ',\n"kitOnly":' + j(o['kitOnly']) + ',\n')
    parts.append('"lens":{\n' + ',\n'.join(j(k) + ':' + j(v) for k, v in o['lens'].items()) + '\n}')
    if o.get('intl'):       # UK and EU used prices: one region per block, one camera per line
        parts.append(',\n"intl":{\n' + ',\n'.join('%s:{"asOf":%s,"to":%s,"u":{\n%s\n}}' % (j(r), j(v.get('asOf')), j(v.get('to')),
                     ',\n'.join(j(k) + ':' + j(x) for k, x in sorted(v['u'].items()))) for r, v in sorted(o['intl'].items())) + '\n}')
    parts.append('}\n')
    return ''.join(parts)


def words(text, brand=''):
    """A product name as lower-case words, without brackets, the maker or series words. Sony's 'Alpha 7' reads as 'a7'."""
    text = re.sub(r'\([^)]*\)', ' ', text.lower())
    text = re.sub(r'\balpha\s*(\d)', r'a\1', text)
    return [w for w in re.split(r'[^a-z0-9]+', text) if w and w not in NOISE and w != brand.lower()]


def model_key(text, brand=''):
    """The model in a product name run together: 'Sony Alpha A7 IV' -> 'a7iv'."""
    return ''.join(words(text, brand))


def names_model(cam, title, cams):
    """True when a listing's title names this camera and not a longer-named relative: a Z6 III listing is not a Z6 II."""
    mine = {model_key(n, cam['brand']) for n in names(cam)}
    others = {model_key(n, c['brand']) for c in cams.values() if c['brand'] == cam['brand'] for n in names(c)} - mine
    w = words(title, cam['brand'])
    for i in range(len(w)):
        rest = ''.join(w[i:])
        for key in mine:
            if key and rest.startswith(key) and not any(len(o) > len(key) and rest.startswith(o) for o in others):
                return True
    return False


def names(cam):
    """Every way the model may be written: the name on file, and what sits in its brackets, as in 'Lumix G85 (G80)'."""
    out = [cam['name']]
    inner = re.findall(r'\(([^)]*)\)', cam['name'])
    if inner:
        out.append(re.sub(r'\s*\([^)]*\)', '', cam['name']))
        out += [re.sub(r'\([^)]*\)', x, cam['name']) if False else x for x in inner]
    return out


def slugify(text):
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')


def candidates(cam):
    """Likely addresses of a model's page on MPB, best guess first."""
    brand, out = cam['brand'], []
    alt = names(cam)
    for n in alt[1:] + alt[:1]:             # the plain US name first, then the name in brackets, then both together
        n = n.strip()
        forms = [n]
        if brand == 'Sony':
            if re.match(r'a\d', n):             # most are 'Alpha A7 IV'; a few are plainly 'A1'
                forms = ['Alpha ' + n[0].upper() + n[1:], n]
            elif re.match(r'A\d\d\b', n):       # 'Alpha SLT-A58'
                forms = ['Alpha SLT-' + n, 'Alpha ' + n, n]
            elif re.match(r'A\d', n):           # 'Alpha A700'
                forms = ['Alpha ' + n, 'Alpha DSLR-' + n, n]
            elif re.match(r'NEX', n):           # 'Alpha NEX-6'
                forms = ['Alpha ' + n, n]
            elif re.match(r'RX', n):            # mostly 'Cyber-shot RX100 Mark IV', a few plainly 'RX10 V'
                mark = re.sub(r'\s+(II|III|IV|VA|VI|VII|V)$', r' Mark \1', n)
                forms = ['Cyber-shot ' + mark, 'Cyber-shot ' + n, n, 'Cyber-shot DSC-' + n]
            elif re.match(r'(ZV|FX)', n):
                forms = [n, 'Alpha ' + n]
        elif brand == 'Canon':
            if not re.match(r'(EOS|PowerShot)', n):
                n = 'EOS ' + n
            forms = [n, n.replace(' Mark ', ' '), n.replace('1D X', '1DX').replace('1D C', '1DC')]
        elif brand == 'Nikon':
            forms = [n, re.sub(r'^Z(f|fc|5|6|7|8|9|30|50)\b', lambda m: 'Z ' + m.group(1), n)]
        elif brand == 'Fujifilm':               # mostly 'GFX 100S' and 'X-Pro 3', but 'GFX100RF'; 'X100V' but 'X100 VI'
            forms = [re.sub(r'^GFX\s*', 'GFX ', n), re.sub(r'^X-Pro\s*(\d)', r'X-Pro \1', n), n,
                     re.sub(r'^X100(\w+)$', r'X100 \1', n), re.sub(r'^GFX\s+', 'GFX', n)]
        elif brand == 'Panasonic':
            bare = re.sub(r'^Lumix\s+', '', n)      # 'Lumix S5 II', 'Lumix DC-GH5', and before 2017 'Lumix DMC-GH4'
            pre = ['', 'DC-', 'DMC-'] if re.match(r'S\d', bare) else ['DC-', 'DMC-', ''] if (cam.get('year') or 0) >= 2017 else ['DMC-', 'DC-', '']
            forms = ['Lumix ' + p + bare for p in pre]
        elif brand == 'Pentax':                 # 'K-1 Mark II' but 'K-3 III'
            forms = [n, n.replace(' Mark ', ' ')]
        elif brand in ('OM System', 'Olympus'):   # 'OM SYSTEM OM-5 Mark II'; older bodies are 'Olympus OM-D E-M1 Mark III'
            forms = [n, n.replace(' Mark ', ' ')]
        for form in forms:
            s = slugify(brand + ' ' + form)
            if s not in out:
                out.append(s)
    return out


def plan():
    d, cams, state = load()
    lines, today = [], datetime.date.today().isoformat()
    for cid, p in d['prices'].items():
        if p.get('n') and cid in cams and cid not in d.get('kitOnly', []):
            q = urllib.parse.quote('%s %s body' % (cams[cid]['brand'], re.sub(r'\s*\([^)]*\)', '', cams[cid]['name'])))
            lines.append(('new', cid, 'https://www.focuscamera.com/search/suggest.json?q=%s&resources[type]=product&resources[limit]=10' % q,
                          '%s %s, camera only, new' % (cams[cid]['brand'], cams[cid]['name'])))
            if cid in state.get('focusMiss', {}):     # Focus had no camera-only listing last time: ask Pictureline too
                q2 = urllib.parse.quote('%s %s' % (cams[cid]['brand'], re.sub(r'\s*\([^)]*\)', '', cams[cid]['name'])))
                lines.append(('new2', cid, 'https://www.pictureline.com/search/suggest.json?q=%s&resources[type]=product&resources[limit]=10' % q2,
                              '%s %s, camera only, new' % (cams[cid]['brand'], cams[cid]['name'])))
    # cameras from the last six years with no new price: a few a day are looked for at Focus, in case one is still sold
    year = datetime.date.today().year
    lost = sorted((state['checked'].get(cid, {}).get('nTry', ''), cid) for cid, cam in cams.items()
                  if not d['prices'].get(cid, {}).get('n') and cid not in d.get('kitOnly', []) and (cam.get('year') or 0) >= year - 6)
    for _, cid in lost[:NEW_LOOKS]:
        q = urllib.parse.quote('%s %s body' % (cams[cid]['brand'], re.sub(r'\s*\([^)]*\)', '', cams[cid]['name'])))
        lines.append(('new', cid, 'https://www.focuscamera.com/search/suggest.json?q=%s&resources[type]=product&resources[limit]=10' % q,
                      '%s %s, camera only, new' % (cams[cid]['brand'], cams[cid]['name'])))
    for cid, url in sorted(state.get('adorama', {}).items()):   # makers Focus and Pictureline do not carry (Pentax)
        if cid in cams and d['prices'].get(cid, {}).get('n'):
            lines.append(('new3', cid, url, '%s %s, camera only, new' % (cams[cid]['brand'], cams[cid]['name'])))
    for cid, url in sorted(state.get('adoramaUsed', {}).items()):   # used copies when MPB has none on sale
        if cid in cams and not d['prices'].get(cid, {}).get('m'):
            lines.append(('used2', cid, url, '%s %s, used' % (cams[cid]['brand'], cams[cid]['name'])))
    known, unknown = [], []
    for cid, cam in cams.items():
        m = state['mpb'].get(cid, {})
        if m.get('slug'):
            known.append((state['checked'].get(cid, {}).get('u', ''), cid, m['slug']))
        elif not m.get('gone'):
            left = [s for s in candidates(cam) if s not in m.get('tried', [])]
            if not left and m.get('last') and (datetime.date.today() - datetime.date.fromisoformat(m['last'])).days >= RETRY_DAYS:
                left = candidates(cam)      # a model too new for MPB, or one it has since added
            if left:
                unknown.append((cid, left[0]))
    known.sort()
    # while few pages are on file most of the run goes on finding them; after that a few guesses ride along each week
    picks = [(cid, slug) for cid, slug in unknown[:max(NEW_TRIES, USED_PER_RUN - len(known))]] + [(cid, slug) for _, cid, slug in known]
    for cid, slug in picks[:USED_PER_RUN]:
        lines.append(('used', cid, 'https://www.mpb.com/en-us/product/' + slug, '%s %s' % (cams[cid]['brand'], cams[cid]['name'])))
    for region, loc in (('uk', 'en-uk'), ('eu', 'en-eu')):     # MPB's UK and EU shops, a few cameras a day each
        due = sorted((state['checked'].get(cid, {}).get(region, ''), cid) for cid in cams if state['mpb'].get(cid, {}).get('slug'))
        for _, cid in due[:INTL_PER_RUN]:
            lines.append(('used_' + region, cid, 'https://www.mpb.com/%s/product/%s' % (loc, state['mpb'][cid]['slug']),
                          '%s %s, used, in %s' % (cams[cid]['brand'], cams[cid]['name'], 'pounds' if region == 'uk' else 'euros')))
    lens = state.get('lens', {})
    for kind, field in (('lused', 'slug'), ('lnew', 'q')):
        due = sorted((v.get('checked', {}).get(kind, ''), key) for key, v in lens.items() if v.get(field))
        for _, key in due[:LENS_PER_RUN]:
            v = lens[key]
            if kind == 'lused':
                lines.append(('lused', key, 'https://www.mpb.com/en-us/product/' + v['slug'], key.split('|', 1)[1] + ', lens'))
            else:
                lines.append(('lnew', key, 'https://www.focuscamera.com/search/suggest.json?q=%s&resources[type]=product&resources[limit]=10'
                              % urllib.parse.quote(v['q']), key.split('|', 1)[1] + ', lens only, new'))
    for line in lines:
        print('\t'.join(line))
    sys.stderr.write('%d pages: %d new, %d new from the second store, %d from Adorama, %d used, %d lens used, %d lens new; %d models have a confirmed MPB page, %d still need one\n'
                     % (len(lines), sum(1 for x in lines if x[0] == 'new'), sum(1 for x in lines if x[0] == 'new2'), sum(1 for x in lines if x[0] == 'new3'),
                        sum(1 for x in lines if x[0] in ('used', 'used2', 'used_uk', 'used_eu')), sum(1 for x in lines if x[0] == 'lused'), sum(1 for x in lines if x[0] == 'lnew'),
                        len(known), len(unknown)))


def money(text):
    m = re.search(r'\d[\d,]*(?:\.\d+)?', text.replace('$', ''))
    return float(m.group(0).replace(',', '')) if m else None


def apply_intl(d, region, cam, cid, cols, cams, date):
    """A used price from MPB UK (pounds) or MPB EU (euros): used_uk <TAB> id <TAB> slug <TAB> name <TAB> low <TAB> high, or NONE / MISSING."""
    label = '%s %s (MPB %s)' % (cam['brand'], cam['name'], region.upper())
    if len(cols) < 5 or cols[3].upper() == 'MISSING':
        return ('missing', label + ': the page did not open')
    if model_key(cols[3], cam['brand']) not in {model_key(n, cam['brand']) for n in names(cam)}:
        return ('review', '%s: the page is for "%s"' % (label, cols[3][:60]))
    if cols[4].upper() == 'NONE':
        return ('none', '')
    lo, hi = money(cols[4]), money(cols[5]) if len(cols) > 5 else None
    if not lo:
        return ('review', '%s: unreadable used prices' % label)
    lo, hi = int(round(lo)), int(round(hi or lo))
    if hi < lo:
        lo, hi = hi, lo
    box = d.setdefault('intl', {}).setdefault(region, {'asOf': date, 'to': date, 'u': {}})
    old = box['u'].get(cid)
    if old and abs((lo + hi) / 2.0 - sum(old) / 2.0) > MAX_USED_MOVE * sum(old) / 2.0:
        return ('review', '%s: used %d to %d is a long way from %d to %d, left as it was' % (label, lo, hi, old[0], old[1]))
    box['to'] = max(box.get('to') or date, date)
    if old == [lo, hi]:
        return ('same', '')
    box['u'][cid] = [lo, hi]
    return ('done', '%s: used %s -> %d to %d' % (label, ('%d to %d' % tuple(old)) if old else 'none', lo, hi))


def apply_used2(price, cam, cols, cams):
    """An Adorama used page for a camera MPB has none of: used <TAB> id <TAB> url <TAB> name <TAB> low <TAB> high (or NONE / MISSING)."""
    label = '%s %s (Adorama used)' % (cam['brand'], cam['name'])
    if price.get('m'):
        return ('skip', '')                 # MPB has copies again; its range counts
    if len(cols) < 5 or cols[3].upper() == 'MISSING':
        return ('missing', label + ': the page did not open')
    if not names_model(cam, cols[3], cams):
        return ('review', '%s: the page is for "%s"' % (label, cols[3][:60]))
    if cols[4].upper() == 'NONE':
        return ('skip', '')
    lo, hi = money(cols[4]), money(cols[5]) if len(cols) > 5 else None
    if not lo:
        return ('review', '%s: unreadable used prices' % label)
    lo, hi = int(round(lo)), int(round(hi or lo))
    old = price.get('u')
    if old and abs((lo + hi) / 2.0 - sum(old) / 2.0) > MAX_USED_MOVE * sum(old) / 2.0:
        return ('review', '%s: used %d to %d is a long way from %d to %d, left as it was' % (label, lo, hi, old[0], old[1]))
    price['ua'] = cols[2].split('adorama.com/', 1)[-1]
    if old == [lo, hi]:
        return ('same', '')
    price['u'] = [lo, hi]
    return ('done', '%s: used %s -> %d to %d' % (label, ('%d to %d' % tuple(old)) if old else 'none', lo, hi))


def lens_rows(d, key):
    """Every row of the lens table for one lens: the key is the mount family and the name, e.g. 'sonyE|Sony FE 50mm f/1.8'."""
    fam, name = key.split('|', 1)
    for sysid, s in d['lens'].items():
        if sysid.split('_')[0] != fam:
            continue
        for need in ('std', 'wide', 'tele', 'long', 'prime', 'super'):
            for o in s.get(need, []):
                if o[0] == name:
                    yield o


def lens_token(name):
    m = re.search(r'(\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?)?)mm', name)
    return m.group(1) if m else ''


def apply_lens(d, lens_state, cols, date):
    """One lens reading. Returns (outcome, text): done, same, review, missing or skip."""
    kind, key = cols[0], cols[1]
    rows = list(lens_rows(d, key))
    if key not in lens_state or not rows:
        return ('review', 'unknown lens ' + key[:70])
    name, tok = key.split('|', 1)[1], lens_token(key.split('|', 1)[1])
    def seen(text):     # the page or listing has to name the same focal length or range
        t = text.lower().replace(' ', '')
        return bool(tok) and (tok + 'mm' in t or tok.replace('.', ',') + 'mm' in t)
    if kind == 'lused':
        if len(cols) < 5 or cols[3].upper() == 'MISSING':
            return ('missing', name + ': its MPB page did not open')
        if not seen(cols[3]):
            return ('review', '%s: the MPB page is for "%s"' % (name, cols[3][:60]))
        lens_state[key].setdefault('checked', {})['lused'] = date
        if cols[4].upper() == 'NONE':
            return ('skip', '')
        lo, hi = money(cols[4]), money(cols[5]) if len(cols) > 5 else None
        if not lo or not hi or hi < lo:
            return ('review', '%s: unreadable used prices "%s" to "%s"' % (name, cols[4], cols[5] if len(cols) > 5 else ''))
        mid, old = int(round((lo + hi) / 2.0)), rows[0][2]
        if old and abs(mid - old) > MAX_USED_MOVE * old:
            return ('review', '%s: used %d is a long way from %d, left as it was' % (name, mid, old))
        if old == mid and not rows[0][3]:
            return ('same', '')
        for o in rows:
            o[2], o[3] = mid, 0
        return ('done', '%s: used %s -> %d' % (name, old, mid))
    if len(cols) < 4 or cols[2].upper() == 'MISSING':
        return ('missing', name + ': no lens-only listing at Focus')
    title, amount = cols[2], money(cols[3])
    if not seen(title) or re.search(r'bundle|kit|open[ -]?box|\bused\b|refurb|renewed|\bdemo\b', title, re.I):
        return ('review', '%s: the listing is "%s"' % (name, title[:60]))
    if not amount:
        return ('review', '%s: unreadable price "%s"' % (name, cols[3]))
    amount, old = int(round(amount)), rows[0][1]
    if old and abs(amount - old) > MAX_NEW_MOVE * old:
        return ('review', '%s: new %d is a long way from %d, left as it was' % (name, amount, old))
    lens_state[key].setdefault('checked', {})['lnew'] = date
    if old and abs(old - amount) <= 1:
        return ('same', '')
    for o in rows:
        o[1] = amount
    return ('done', '%s: new %s -> %d' % (name, old, amount))


def apply(path, date, dry):
    d, cams, state = load()
    lens0 = (d.get('lensAsOf'), d.get('lensTo'))
    done, review, missing, none, same = [], [], [], [], 0
    # when most MPB pages fail at once the site is unreachable, and that says nothing about any one page guess
    used = [r.rstrip('\n').split('\t') for r in open(path, encoding='utf-8') if r.startswith('used\t')]
    failed = [r for r in used if len(r) < 5 or r[3].strip().upper() == 'MISSING']
    down = len(used) >= 20 and len(failed) * 2 > len(used)
    if down:
        review.append('MPB looks unreachable (%d of %d pages did not open): no page guess was written off' % (len(failed), len(used)))
    raws = open(path, encoding='utf-8').read().split('\n')
    # the second store's readings come last, so a Focus price read in the same run wins
    raws = [r for r in raws if not r.startswith(('new2\t', 'new3\t'))] + [r for r in raws if r.startswith('new2\t')] + [r for r in raws if r.startswith('new3\t')]
    miss, took = state.setdefault('focusMiss', {}), set()
    lens_state, lens_done = state.setdefault('lens', {}), 0
    for raw in raws:
        cols = [c.strip() for c in raw.rstrip('\n').split('\t')]
        if cols[0] in ('lused', 'lnew') and len(cols) >= 3:
            r = apply_lens(d, lens_state, cols, date)
            if r[0] == 'done':
                done.append(r[1]); lens_done += 1
            elif r[0] == 'same':
                same += 1; lens_done += 1
            elif r[0] == 'review':
                review.append(r[1])
            elif r[0] == 'missing':
                missing.append(r[1])
            continue
        if cols[0] in ('used_uk', 'used_eu') and len(cols) >= 3 and cols[1] in cams:
            region, cid = cols[0][5:], cols[1]
            r = apply_intl(d, region, cams[cid], cid, cols, cams, date)
            if r[0] in ('done', 'same', 'none'):
                state['checked'].setdefault(cid, {})[region] = date
            if r[0] == 'done':
                done.append(r[1])
            elif r[0] == 'same':
                same += 1
            elif r[0] in ('review', 'missing'):
                (review if r[0] == 'review' else missing).append(r[1])
            continue
        if cols[0] == 'used2' and len(cols) >= 3 and cols[1] in cams:
            r = apply_used2(d['prices'].setdefault(cols[1], {'n': None, 'u': None}), cams[cols[1]], cols, cams)
            if r[0] in ('done', 'same'):
                state['checked'].setdefault(cols[1], {})['u'] = date
            if r[0] == 'done':
                done.append(r[1])
            elif r[0] == 'same':
                same += 1
            elif r[0] in ('review', 'missing'):
                (review if r[0] == 'review' else missing).append(r[1])
            continue
        if len(cols) < 3 or cols[0] not in ('new', 'new2', 'new3', 'used') or cols[1] not in cams:
            if raw.strip():
                review.append('unreadable line: ' + raw.strip()[:80])
            continue
        kind, cid = cols[0], cols[1]
        cam, price = cams[cid], d['prices'].setdefault(cid, {'n': None, 'u': None})
        keys = {model_key(n, cam['brand']) for n in names(cam)}
        label = '%s %s' % (cam['brand'], cam['name'])
        if kind == 'used':
            slug, m = cols[2], state['mpb'].setdefault(cid, {})
            if len(cols) < 5 or cols[3].upper() == 'MISSING':
                if m.get('slug') == slug:
                    missing.append(label + ': its MPB page did not open')
                elif not down:
                    if slug in m.get('tried', []):      # a second round of guesses has begun
                        m['tried'] = []
                    m.setdefault('tried', []).append(slug)
                    m['last'] = date
                continue
            if model_key(cols[3], cam['brand']) not in keys:
                review.append('%s: the page is for "%s"' % (label, cols[3]))
                m.setdefault('tried', []).append(slug) if slug not in m.get('tried', []) else None
                continue
            if cols[4].upper() == 'NONE':       # the right page, with no copies on sale today: the last range stands
                m['slug'] = slug; m.pop('tried', None); m.pop('last', None)
                none.append(label)
                continue
            lo, hi = (money(cols[4]), money(cols[5])) if len(cols) > 5 else (None, None)
            if not lo or not hi or lo > hi:
                review.append('%s: unreadable used prices "%s" to "%s"' % (label, cols[4], cols[5]))
                continue
            lo, hi = int(round(lo)), int(round(hi))
            old = price.get('u')
            if old and abs((lo + hi) / 2.0 - (old[0] + old[1]) / 2.0) > MAX_USED_MOVE * (old[0] + old[1]) / 2.0:
                review.append('%s: used %d to %d is a long way from %d to %d, left as it was' % (label, lo, hi, old[0], old[1]))
                m['slug'] = slug
                continue
            m['slug'] = slug; m.pop('tried', None); m.pop('last', None)
            state['checked'].setdefault(cid, {})['u'] = date
            price['m'] = slug                       # the app links to this MPB page
            price.pop('ua', None)
            if old == [lo, hi]:
                same += 1
            else:
                done.append('%s: used %s -> %d to %d' % (label, ('%d to %d' % tuple(old)) if old else 'none', lo, hi))
                price['u'] = [lo, hi]
        else:
            second = kind in ('new2', 'new3')
            if second and cid in took:
                continue
            if len(cols) < 4 or cols[2].upper() == 'MISSING':
                if kind == 'new' and not price.get('n'):
                    state['checked'].setdefault(cid, {})['nTry'] = date     # looked for, still not sold new
                elif kind == 'new3':
                    missing.append(label + ': not on sale new at Adorama')
                elif second:
                    missing.append(label + ': no camera-only listing at either store')
                else:
                    miss[cid] = date
                continue
            if second:
                label += ' (Adorama)' if kind == 'new3' else ' (Pictureline)'
            title, amount = cols[2], money(cols[3])
            fixed = cam.get('sys') == 'fixed'
            if not names_model(cam, title, cams):
                review.append('%s: the listing is "%s"' % (label, title[:70]))
                continue
            if NOT_A_BODY.search(title) and not (fixed and not re.search(r'bundle|open[ -]?box|\bused\b|refurb|renewed|gimbal|accessor|monochrom|\bedition\b|\bhdf\b', title, re.I)):
                review.append('%s: not a plain new body: "%s"' % (label, title[:70]))
                continue
            if not amount:
                review.append('%s: unreadable price "%s"' % (label, cols[3]))
                continue
            amount, old = int(round(amount)), price.get('n')
            if old and abs(amount - old) > MAX_NEW_MOVE * old:
                review.append('%s: new %d is a long way from %d, left as it was' % (label, amount, old))
                continue
            state['checked'].setdefault(cid, {})['n'] = date
            took.add(cid)
            price['s'] = {'new2': 'p', 'new3': 'a'}.get(kind, 'f')     # which store the new price is from, for the app's link
            if not second:
                miss.pop(cid, None)
            if old and abs(old - amount) <= 1:      # 1,799.95 against 1,799 on file is the same price
                same += 1
            else:
                done.append('%s: new %s -> %d' % (label, old, amount))
                price['n'] = amount
    # The app gives the span of days in which the current prices were read: `asOf` is the first of those days and
    # `to` the last, so an older copy of the app, which knows only `asOf`, still gives a date no later than the truth.
    # A price counts as current when it was read within WINDOW days of this run; `older` counts the rest and says
    # how far back they go. A price never read from a page goes back to `base`. The span moves only when this run
    # read at least a tenth of the prices and at least half of them are current.
    if lens_done:
        # a lens with no reading on file still carries the old date, so the span never claims more than is true
        days = sorted(max(v.get('checked', {}).values() or [d['lensAsOf']]) for v in lens_state.values())
        if days:
            d['lensAsOf'], d['lensTo'] = days[0], days[-1]
    base = state.setdefault('base', d['asOf'])
    stamps = []
    for cid, p in d['prices'].items():
        c = state['checked'].get(cid, {})
        stamps += [c.get(k, base) for k in ('n', 'u') if p.get(k)]
    as_of, to, older = d['asOf'], d.get('to'), d.get('older')
    cut = (datetime.date.fromisoformat(date) - datetime.timedelta(days=WINDOW)).isoformat()
    recent = [s for s in stamps if cut <= s <= date]
    if date >= (to or as_of) and sum(1 for s in stamps if s == date) * 10 >= len(stamps) and len(recent) * 2 >= len(stamps):
        rest = [s for s in stamps if s < cut]
        as_of = min(recent)
        to = date if date > as_of else None
        older = [len(rest), min(rest)] if rest else None
    changed = bool(done) or lens0 != (d.get('lensAsOf'), d.get('lensTo')) or as_of != d['asOf'] or to != d.get('to') or older != d.get('older')
    print('%d prices changed, %d confirmed unchanged, %d left for review, %d pages missing.' % (len(done), same, len(review), len(missing)))
    for title, items in (('Changed', done), ('For review, nothing changed', review), ('Missing', missing), ('On MPB with none on sale today', none)):
        if items:
            print('\n%s:' % title)
            for line in items:
                print('  ' + line)
    span = lambda a, b: a + (' to ' + b if b else '')
    print('\nDates shown in the app: %s%s' % (span(as_of, to), '' if (as_of, to) == (d['asOf'], d.get('to')) else ' (was %s)' % span(d['asOf'], d.get('to'))))
    if older:
        print('%d of %d prices were last read before then and go back to %s.' % (older[0], len(stamps), older[1]))
    if dry:
        print('Dry run: nothing written.')
        return
    json.dump(state, open(STATE, 'w', encoding='utf-8'), indent=1, sort_keys=True)
    write_status('ok', 'apply', '%d prices changed, %d confirmed unchanged, %d left for review, %d pages missing.' % (len(done), same, len(review), len(missing)),
                 changed=len(done), confirmed=same, review=len(review), missing=len(missing), shown=span(as_of, to))
    if changed:
        d['asOf'] = as_of
        d.pop('to', None); d.pop('older', None)
        if to:
            d['to'] = to
        if older:
            d['older'] = older
        d['v'] = max(d['v'] + 1, int(date.replace('-', '')) * 100 + 1)
        text = dump(d)
        assert json.loads(text) == d
        open(DATA, 'w', encoding='utf-8').write(text)
        print('data.json written, version %d.' % d['v'])
        record_history(d, date)
    else:
        print('data.json left as it was.')


STATUS = os.path.join(HERE, '..', 'status.json')
HISTORY = os.path.join(HERE, '..', 'history.json')


def snap(p):
    """One camera's prices as a short list: [new, used low, used high], 0 where there is none."""
    u = p.get('u') or [0, 0]
    return [p.get('n') or 0, u[0] or 0, u[1] or 0]


def record_history(d, day):
    """history.json keeps, for each camera, the days its prices changed: {id: [[day, new, used low, used high], ...]}."""
    try:
        h = json.load(open(HISTORY, encoding='utf-8'))
    except (OSError, ValueError):
        h = {}
    for cid, p in d['prices'].items():
        row = [day] + snap(p)
        past = h.setdefault(cid, [])
        if past and past[-1][0] == day:
            past[-1] = row
        elif not past or past[-1][1:] != row[1:]:
            past.append(row)
    for cid in list(h):
        if cid not in d['prices']:
            del h[cid]
    text = '{\n' + ',\n'.join('%s:%s' % (json.dumps(k), json.dumps(h[k], separators=(',', ':'))) for k in sorted(h)) + '\n}\n'
    open(HISTORY, 'w', encoding='utf-8').write(text)


def write_status(result, step, message, **extra):
    """status.json says when prices were last checked and how it went, so a run that stops early is visible."""
    st = {'checked': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), 'result': result, 'step': step, 'message': message[:300]}
    st.update(extra)
    json.dump(st, open(STATUS, 'w', encoding='utf-8'), indent=1, sort_keys=True)
    open(STATUS, 'a', encoding='utf-8').write('\n')


if __name__ == '__main__':
    args = sys.argv[1:]
    if args[:1] == ['plan']:
        plan()
    elif args[:1] == ['apply'] and len(args) > 1:
        day = args[args.index('--date') + 1] if '--date' in args else datetime.date.today().isoformat()
        apply(args[1], day, '--dry-run' in args)
    elif args[:1] == ['stopped'] and len(args) > 2:
        write_status('stopped', args[1], ' '.join(args[2:]))
        print('status.json written: stopped at %s.' % args[1])
    else:
        sys.exit(__doc__)
