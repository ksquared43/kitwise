#!/usr/bin/env python3
"""Keeps the prices in data.json current.

New prices are US camera-only prices from Focus Camera's listings. Used prices are the low and high of MPB's US
range for a model. Nothing here fetches a page: `plan` says which pages to look at, and `apply` takes what was
read from them, checks it, and updates data.json.

    python3 tools/prices.py plan > plan.tsv
        kind <TAB> camera id <TAB> page to open <TAB> what the page should be about

    python3 tools/prices.py apply readings.tsv [--date 2026-12-06] [--dry-run]
        readings.tsv holds one line per page looked at:
            used <TAB> id <TAB> slug <TAB> product name shown on the page <TAB> low <TAB> high
            used <TAB> id <TAB> slug <TAB> product name shown on the page <TAB> NONE      (the page exists, nothing on sale)
            used <TAB> id <TAB> slug <TAB> MISSING                                        (no such page)
            new  <TAB> id <TAB> title of the body-only listing <TAB> price
            new  <TAB> id <TAB> MISSING

A reading is ignored, and listed for review, when the page turns out to be about a different model, when a new
listing is a kit, a bundle or not new, or when the price has moved further than a week's change plausibly would.
"""
import datetime, json, os, re, sys, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, '..', 'data.json')
STATE = os.path.join(HERE, 'prices-state.json')
USED_PER_RUN = 220        # MPB pages looked at in one run; every camera comes round about every two weeks
NEW_TRIES = 25            # models with no MPB page on file that still get a guess once most pages are known
MAX_USED_MOVE = 0.40      # a used midpoint may move this far between checks
MAX_NEW_MOVE = 0.25       # so may a new price; sales rarely go deeper
NOISE = {'alpha', 'cyber', 'shot', 'cybershot', 'dsc', 'dc', 'dmc', 'ilce', 'slt', 'dslr', 'eos', 'lumix', 'powershot', 'coolpix', 'mark', 'digital', 'camera'}
# a special-firmware edition or a grey import is priced differently from the ordinary camera
NOT_A_BODY = re.compile(r'bundle|\bkit\b|open[ -]?box|\bused\b|refurb|renewed|gimbal|essentials|accessor|\bcage\b|firmware|\bjapan\b|international|\bwith\b.*\b(lens|mm)\b', re.I)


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
    parts = ['{"v":%d,"asOf":%s,%s"lensAsOf":%s,' % (o['v'], j(o['asOf']), ('"older":%s,' % j(o['older'])) if o.get('older') else '', j(o['lensAsOf']))]
    parts.append('"fields":' + j(o['fields']) + ',\n"rows":[\n')
    parts.append(',\n'.join(j(r) for r in o['rows']))
    parts.append('\n],\n"est":{\n' + ',\n'.join(j(k) + ':' + j(v) for k, v in sorted(o['est'].items())) + '\n},\n')
    parts.append('"prices":{\n' + ',\n'.join(j(k) + ':' + j(v) for k, v in o['prices'].items()) + '\n},\n')
    parts.append('"stillNew":' + j(o['stillNew']) + ',\n"kitOnly":' + j(o['kitOnly']) + ',\n')
    parts.append('"lens":{\n' + ',\n'.join(j(k) + ':' + j(v) for k, v in o['lens'].items()) + '\n}}\n')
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
    for n in names(cam):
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
            elif re.match(r'RX', n):
                forms = ['Cyber-shot ' + n, n, 'Cyber-shot DSC-' + n]
            elif re.match(r'(ZV|FX)', n):
                forms = [n, 'Alpha ' + n]
        elif brand == 'Canon':
            forms = [n, n.replace(' Mark ', ' '), n.replace('1D X', '1DX').replace('1D C', '1DC')]
        elif brand == 'Nikon':
            forms = [n, re.sub(r'^Z(f|fc|5|6|7|8|9|30|50)\b', lambda m: 'Z ' + m.group(1), n)]
        elif brand == 'Fujifilm':
            forms = [n, re.sub(r'^GFX\s*', 'GFX ', n), re.sub(r'^GFX\s+', 'GFX', n)]
        elif brand == 'Panasonic':
            bare = re.sub(r'^Lumix\s+', '', n)
            forms = ['Lumix ' + bare, 'Lumix DC-' + bare, 'Lumix DMC-' + bare]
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
    known, unknown = [], []
    for cid, cam in cams.items():
        m = state['mpb'].get(cid, {})
        if m.get('slug'):
            known.append((state['checked'].get(cid, {}).get('u', ''), cid, m['slug']))
        elif not m.get('gone'):
            left = [s for s in candidates(cam) if s not in m.get('tried', [])]
            if left:
                unknown.append((cid, left[0]))
    known.sort()
    # while few pages are on file most of the run goes on finding them; after that a few guesses ride along each week
    picks = [(cid, slug) for cid, slug in unknown[:max(NEW_TRIES, USED_PER_RUN - len(known))]] + [(cid, slug) for _, cid, slug in known]
    for cid, slug in picks[:USED_PER_RUN]:
        lines.append(('used', cid, 'https://www.mpb.com/en-us/product/' + slug, '%s %s' % (cams[cid]['brand'], cams[cid]['name'])))
    for line in lines:
        print('\t'.join(line))
    sys.stderr.write('%d pages: %d new, %d used; %d models have a confirmed MPB page, %d still need one\n'
                     % (len(lines), sum(1 for x in lines if x[0] == 'new'), sum(1 for x in lines if x[0] == 'used'), len(known), len(unknown)))


def money(text):
    m = re.search(r'\d[\d,]*(?:\.\d+)?', text.replace('$', ''))
    return float(m.group(0).replace(',', '')) if m else None


def apply(path, date, dry):
    d, cams, state = load()
    done, review, missing, none, same = [], [], [], [], 0
    # when most MPB pages fail at once the site is unreachable, and that says nothing about any one page guess
    used = [r.rstrip('\n').split('\t') for r in open(path, encoding='utf-8') if r.startswith('used\t')]
    failed = [r for r in used if len(r) < 5 or r[3].strip().upper() == 'MISSING']
    down = len(used) >= 20 and len(failed) * 2 > len(used)
    if down:
        review.append('MPB looks unreachable (%d of %d pages did not open): no page guess was written off' % (len(failed), len(used)))
    for raw in open(path, encoding='utf-8'):
        cols = [c.strip() for c in raw.rstrip('\n').split('\t')]
        if len(cols) < 3 or cols[0] not in ('new', 'used') or cols[1] not in cams:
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
                elif not down and slug not in m.get('tried', []):
                    m.setdefault('tried', []).append(slug)
                continue
            if model_key(cols[3], cam['brand']) not in keys:
                review.append('%s: the page is for "%s"' % (label, cols[3]))
                m.setdefault('tried', []).append(slug) if slug not in m.get('tried', []) else None
                continue
            if cols[4].upper() == 'NONE':       # the right page, with no copies on sale today: the last range stands
                m['slug'] = slug; m.pop('tried', None)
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
            m['slug'] = slug; m.pop('tried', None)
            state['checked'].setdefault(cid, {})['u'] = date
            if old == [lo, hi]:
                same += 1
            else:
                done.append('%s: used %s -> %d to %d' % (label, ('%d to %d' % tuple(old)) if old else 'none', lo, hi))
                price['u'] = [lo, hi]
        else:
            if len(cols) < 4 or cols[2].upper() == 'MISSING':
                missing.append(label + ': no camera-only listing found')
                continue
            title, amount = cols[2], money(cols[3])
            fixed = cam.get('sys') == 'fixed'
            if not names_model(cam, title, cams):
                review.append('%s: the listing is "%s"' % (label, title[:70]))
                continue
            if NOT_A_BODY.search(title) and not (fixed and not re.search(r'bundle|open[ -]?box|\bused\b|refurb|renewed|gimbal|accessor', title, re.I)):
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
            if old and abs(old - amount) <= 1:      # 1,799.95 against 1,799 on file is the same price
                same += 1
            else:
                done.append('%s: new %s -> %d' % (label, old, amount))
                price['n'] = amount
    # The app shows the day of the latest check that read at least half the prices, and says how many prices
    # that check could not read and how far back those go. A price never read from a page goes back to `base`.
    base = state.setdefault('base', d['asOf'])
    stamps = []
    for cid, p in d['prices'].items():
        c = state['checked'].get(cid, {})
        stamps += [c.get(k, base) for k in ('n', 'u') if p.get(k)]
    as_of, older = d['asOf'], d.get('older')
    if date >= d['asOf'] and sum(1 for s in stamps if s == date) * 2 >= len(stamps):
        rest = [s for s in stamps if s < date]
        as_of, older = date, ([len(rest), min(rest)] if rest else None)
    changed = bool(done) or as_of != d['asOf'] or older != d.get('older')
    print('%d prices changed, %d confirmed unchanged, %d left for review, %d pages missing.' % (len(done), same, len(review), len(missing)))
    for title, items in (('Changed', done), ('For review, nothing changed', review), ('Missing', missing), ('On MPB with none on sale today', none)):
        if items:
            print('\n%s:' % title)
            for line in items:
                print('  ' + line)
    print('\nDate shown in the app: %s%s' % (as_of, '' if as_of == d['asOf'] else ' (was %s)' % d['asOf']))
    if older:
        print('%d of %d prices could not be read then and go back to %s.' % (older[0], len(stamps), older[1]))
    if dry:
        print('Dry run: nothing written.')
        return
    json.dump(state, open(STATE, 'w', encoding='utf-8'), indent=1, sort_keys=True)
    if changed:
        d['asOf'] = as_of
        d.pop('older', None)
        if older:
            d['older'] = older
        d['v'] = max(d['v'] + 1, int(date.replace('-', '')) * 100 + 1)
        text = dump(d)
        assert json.loads(text) == d
        open(DATA, 'w', encoding='utf-8').write(text)
        print('data.json written, version %d.' % d['v'])
    else:
        print('data.json left as it was.')


if __name__ == '__main__':
    args = sys.argv[1:]
    if args[:1] == ['plan']:
        plan()
    elif args[:1] == ['apply'] and len(args) > 1:
        day = args[args.index('--date') + 1] if '--date' in args else datetime.date.today().isoformat()
        apply(args[1], day, '--dry-run' in args)
    else:
        sys.exit(__doc__)
