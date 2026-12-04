#!/usr/bin/env python3
"""Checks that data.json (and history.json, if present) is complete and consistent. Exits non-zero on any problem.

    python3 tools/check_data.py"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, '..')
problems = []
def bad(msg):
    problems.append(msg)

d = json.load(open(os.path.join(ROOT, 'data.json'), encoding='utf-8'))
F = d['fields']
ids = []
for r in d['rows']:
    if len(r) != len(F):
        bad('%s has %d values for %d fields' % (r[0], len(r), len(F))); continue
    c = dict(zip(F, r)); ids.append(c['id'])
    for k in ('name', 'brand', 'bk', 'fmt', 'year', 'mp', 'sys', 'fam', 'pdr', 'll', 'afUse', 'weight', 'battery'):
        if c.get(k) in (None, ''):
            bad('%s: %s is empty' % (c['id'], k))
    if c['sys'] != 'fixed' and c['sys'] not in d['lens']:
        bad('%s: lens system %s is not in the lens table' % (c['id'], c['sys']))
    if c['sys'] == 'fixed' and not (c.get('eqMin') and c.get('fmax')):
        bad('%s: a fixed-lens camera needs its focal length and aperture' % c['id'])
    if not 2000 <= (c['year'] or 0) <= 2030:
        bad('%s: year %s' % (c['id'], c['year']))
    if not 50 <= (c['weight'] or 0) <= 3000:
        bad('%s: weight %s g' % (c['id'], c['weight']))
dupes = set(i for i in ids if ids.count(i) > 1)
if dupes:
    bad('duplicate ids: %s' % sorted(dupes))
if set(d['prices']) != set(ids):
    bad('price entries do not match the cameras: missing %s, extra %s' % (sorted(set(ids) - set(d['prices']))[:5], sorted(set(d['prices']) - set(ids))[:5]))
for cid, p in d['prices'].items():
    n, u = p.get('n'), p.get('u')
    if not n and not u:
        bad('%s has neither a new nor a used price' % cid)
    if n is not None and not (50 <= n <= 60000):
        bad('%s: new price %s' % (cid, n))
    if u is not None and not (isinstance(u, list) and len(u) == 2 and 0 < u[0] <= u[1] <= 60000):
        bad('%s: used range %s' % (cid, u))
for cid, e in d.get('est', {}).items():
    if cid not in ids:
        bad('estimate notes for unknown camera %s' % cid)
    for k, src in e.items():
        if k not in F and k != 'vol':          # vol (body size) is worked out from w x h x d
            bad('%s: estimate note for unknown field %s' % (cid, k))
        if src and src not in ids:
            bad('%s: estimate for %s borrowed from unknown camera %s' % (cid, k, src))
for sysid, s in d['lens'].items():
    for need in ('std', 'wide', 'tele', 'long', 'prime', 'super'):
        for o in s.get(need, []):
            if not (isinstance(o, list) and len(o) >= 6 and o[0]):
                bad('%s %s: lens entry %s' % (sysid, need, o))
            elif o[1] is None and o[2] is None:
                bad('%s %s: %s has no price' % (sysid, need, o[0]))
for region, box in (d.get('intl') or {}).items():
    if region not in ('uk', 'eu'):
        bad('unknown price region %s' % region)
    for cid, u in box.get('u', {}).items():
        if cid not in ids:
            bad('%s price for unknown camera %s' % (region, cid))
        elif not (isinstance(u, list) and len(u) == 2 and 0 < u[0] <= u[1] <= 80000):
            bad('%s: %s used range %s' % (cid, region, u))
hp = os.path.join(ROOT, 'history.json')
if os.path.exists(hp):
    h = json.load(open(hp, encoding='utf-8'))
    for cid, rows in h.items():
        if cid not in ids:
            bad('history for unknown camera %s' % cid)
        days = [x[0] for x in rows]
        if days != sorted(days) or len(set(days)) != len(days):
            bad('history for %s is out of order' % cid)
if problems:
    print('\n'.join(problems[:60]))
    print('%d problems' % len(problems))
    sys.exit(1)
print('data.json fine: %d cameras, %d lens systems, %d with price history' % (len(ids), len(d['lens']), len(json.load(open(hp))) if os.path.exists(hp) else 0))
