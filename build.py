#!/usr/bin/env python3
"""Catalogo RaiPlay / RSI Play / LA7 Cinema -> index.html (rieseguibile ogni giorno)."""
import json, re, os, gzip, pickle, time, html, unicodedata, datetime, urllib.request
from concurrent.futures import ThreadPoolExecutor
from experimental.build_streaming_catalog import SKY_PAGES, load_sky_catalog
D = os.path.dirname(os.path.abspath(__file__)); IM = os.path.join(D, 'imdb')
UA = {'User-Agent': 'Mozilla/5.0'}
EXCL = re.compile(r'sentiment|romant|love|bambin|kids|junior|ragazzi|animazion|famiglia|family|azione|action|reality', re.I)
CLOU_VOTES = 50000

def get(url, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as e:
            if i == tries - 1: print('ERR', url, e); return None
            time.sleep(2)

def pmap(f, xs, n=16):
    with ThreadPoolExecutor(n) as ex: return list(ex.map(f, xs))

def norm(s):
    s = unicodedata.normalize('NFKD', s or '').encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', ' ', s).strip()

# ---------------- RaiPlay ----------------
RAI = 'https://www.raiplay.it'
def rai_genre_pages(tipologia):
    d = get(f'{RAI}/tipologia/{tipologia}/index.json'); gens = []; blocks = {}
    # RaiPlay a volte restituisce una risposta vuota/non JSON: non deve bloccare
    # l'intera compilazione del catalogo.
    if not isinstance(d, dict) or not isinstance(d.get('contents'), list):
        raise RuntimeError(f'Indice RaiPlay non disponibile o non valido: {tipologia}')
    for b in d['contents']:
        if 'Generi' in b.get('type', '') or b['name'].startswith('Generi'):
            gens = [(c['name'], c['path_id']) for c in b['contents']]
        elif b.get('contents'):
            blocks[b['name']] = [c.get('path_id') for c in b['contents']]
    return gens, blocks

def rai_section(tipologia, plat_label):
    gens, blocks = rai_genre_pages(tipologia); items = {}
    for gname, path in gens:
        g = get(RAI + path)
        if not g: continue
        for letter, lst in g['contents'].items():
            for it in lst:
                p = it['path_id']
                e = items.setdefault(p, {'title': it['name'], 'url': RAI + it['weblink'], 'desc': it.get('vanity', ''),
                    'genres': set(), 'info': it.get('info_url'), 'img': it.get('images', {}).get('landscape', '')})
                if gname not in ('Tutti',): e['genres'].add(gname)
    popular = set()
    for bn, ps in blocks.items():
        if re.search(r'top 10|più visti|più viste', bn, re.I): popular |= set(ps)
    novita = set(blocks.get('Novità', []))
    def info(kv):
        p, e = kv
        d = get(RAI + e['info']) if e['info'] else None
        if d:
            det = {x['key']: x.get('value') for x in d.get('details', []) if x.get('type') == 'label'}
            e['year'] = det.get('year'); e['label'] = d.get('label', '') or ''
            e['desc'] = d.get('description') or e['desc']
        m = re.search(r'/dl/img/(\d{4})/(\d\d)/(\d\d)/', e['img'])
        e['added'] = '-'.join(m.groups()) if m else ''
        return e
    out = []
    for p, e in zip(items, pmap(info, list(items.items()))):
        out.append({'platform': plat_label, 'title': e['title'], 'year': e.get('year'), 'genres': sorted(e['genres']),
            'url': e['url'], 'desc': e['desc'], 'added': e['added'],
            'prima': bool(re.search(r'prima visione|in esclusiva|novit', e.get('label', ''), re.I)) or p in novita,
            'popular': p in popular, 'label': e.get('label', '')})
    return out

# LA7 Cinema: in attesa di un feed ufficiale o di autorizzazione scritta.
# ---------------- RSI ----------------
IL = 'https://il.srgssr.ch/integrationlayer/2.0/rsi'
def rsi():
    tl = get(f'{IL}/topicList/tv')['topicList']; out = {}
    for t in tl:
        if t['title'] not in ('Film', 'Serie TV'): continue
        for s in t.get('subTopicList', []):
            tid = s['urn'].split(':')[-1]; url = f'{IL}/mediaList/video/latestByTopic/{tid}?pageSize=100'; n = 0
            while url and n < 10:
                d = get(url); n += 1
                if not d: break
                for m in d.get('mediaList', []):
                    desc = m.get('description', '') or ''
                    if t['title'] == 'Film':
                        key = m['urn']; title = m['title']; link = f'https://www.rsi.ch/play/tv/redirect/detail/{m["id"]}'
                    else:
                        sh = m.get('show', {}); key = sh.get('urn', m['urn']); title = sh.get('title', m['title'])
                        link = f'https://www.rsi.ch/play/tv/redirect/show/{key.split(":")[-1]}'
                    ym = re.search(r'Anno:.*?(\d{4})', desc); om = re.search(r'Titolo originale:\s*(.+)', desc)
                    e = out.setdefault(key, {'platform': 'RSI ' + t['title'], 'title': title, 'year': ym.group(1) if ym else '',
                        'orig': om.group(1).strip() if om else '', 'genres': set(), 'url': link,
                        'desc': m.get('lead') or desc[:300], 'added': (m.get('date') or '')[:10],
                        'prima': bool(re.search(r'prima visione', desc + m.get('lead', ''), re.I)), 'popular': False, 'label': ''})
                    e['genres'].add(s['title'].replace('Serie TV ', '').replace('Serie Tv ', ''))
                    e['added'] = max(e['added'], (m.get('date') or '')[:10])
                url = d.get('next')
    for e in out.values(): e['genres'] = sorted(e['genres'])
    return list(out.values())

def rsi_seen(items, days=10):
    """AGGIUNTI: data di prima comparsa per titolo, salvata in rsi_seen.json (branch 'data')."""
    p = os.path.join(D, 'rsi_seen.json'); today = datetime.date.today()
    lim = (today - datetime.timedelta(days=days)).isoformat()
    seeding = not os.path.exists(p); seen = {} if seeding else json.load(open(p))
    for e in items:
        k = e['url']
        if k not in seen:
            # primo avvio: data pubblicazione RSI se recente, altrimenti "vecchio"
            seen[k] = (e['added'] if e['added'] > lim else (today - datetime.timedelta(days=days + 1)).isoformat()) if seeding else today.isoformat()
        e['seen'] = seen[k]; e['prima'] = seen[k] > lim
    json.dump(seen, open(p, 'w'), indent=0, sort_keys=True)

# ---------------- IMDb ----------------
def imdb_index():
    pk = os.path.join(IM, 'index.pkl'); r = os.path.join(IM, 'title.ratings.tsv.gz')
    if os.path.exists(pk) and os.path.getmtime(pk) > os.path.getmtime(r):
        cached = pickle.load(open(pk, 'rb'))
        if isinstance(cached, tuple) and len(cached) == 3:
            return cached
    ratings = {}
    with gzip.open(r, 'rt') as f:
        next(f)
        for l in f:
            a = l.rstrip('\\n').split('\\t')
            ratings[a[0]] = (float(a[1]), int(a[2]))
    idx = {}; years = {}; title_genres = {}
    types = {'movie', 'tvMovie', 'tvSeries', 'tvMiniSeries'}
    def add(t, k, y):
        idx.setdefault(k, []).append((y, t))
    with gzip.open(os.path.join(IM, 'title.basics.tsv.gz'), 'rt') as f:
        next(f)
        for l in f:
            a = l.rstrip('\\n').split('\\t')
            if a[1] in types:
                y = int(a[5]) if a[5].isdigit() else 0
                years[a[0]] = y
                title_genres[a[0]] = [g for g in (a[8].split(',') if len(a) > 8 and a[8] != '\\\\N' else []) if g != '\\\\N']
                add(a[0], norm(a[2]), y)
                if a[3] != a[2]: add(a[0], norm(a[3]), y)
    with gzip.open(os.path.join(IM, 'title.akas.tsv.gz'), 'rt') as f:
        next(f)
        for l in f:
            a = l.rstrip('\\n').split('\\t')
            if a[3] in ('IT', 'CH') and a[0] in years:
                add(a[0], norm(a[2]), years[a[0]])
    res = (idx, ratings, title_genres)
    pickle.dump(res, open(pk, 'wb'))
    return res

def enrich(items, idx, ratings, title_genres):
    hit = 0
    it_genres = {'Action':'Azione','Adventure':'Avventura','Animation':'Animazione','Biography':'Biografico','Comedy':'Commedia','Crime':'Crime','Documentary':'Documentario','Drama':'Drammatico','Family':'Famiglia','Fantasy':'Fantasy','Film-Noir':'Noir','History':'Storico','Horror':'Horror','Music':'Musica','Musical':'Musical','Mystery':'Mistero','Romance':'Romantico','Sci-Fi':'Fantascienza','Sport':'Sport','Thriller':'Thriller','War':'Guerra','Western':'Western','Reality-TV':'Reality','Game-Show':'Game show','Talk-Show':'Talk show','News':'Attualità'}
    for e in items:
        y = int(e['year']) if str(e.get('year') or '').isdigit() else None
        cands = []
        for t in (e['title'], e.get('orig', ''), re.sub(r'\s*[-–(].*$', '', e['title'])):
            if t: cands += idx.get(norm(t), [])
        best = None
        if y: c = [x for x in cands if abs(x[0] - y) <= 1]
        else: c = [] if len(set(cands)) != 1 else cands
        if not c and 'Serie' in e['platform'] and len({x[1] for x in cands}) == 1: c = cands
        if c: best = max(set(c), key=lambda x: ratings.get(x[1], (0, 0))[1])
        if best:
            tconst = best[1]
            if not y and best[0]: e['year'] = best[0]
            e['tconst'] = tconst
            if tconst in ratings:
                e['rating'], e['votes'] = ratings[tconst]
                e['imdb'] = 'https://www.imdb.com/title/' + tconst + '/'; hit += 1
            for genre in [it_genres.get(g, g) for g in title_genres.get(tconst, [])]:
                if genre not in e['genres']: e['genres'].append(genre)
    return hit

# ---------------- HTML ----------------
def page(sections, teche, stats):
    data = json.dumps({'sections': sections, 'teche': teche}, ensure_ascii=False).replace('</', '<\\/')
    now = datetime.datetime.now(__import__('zoneinfo').ZoneInfo('Europe/Rome')).strftime('%d/%m/%Y %H:%M')
    return open(os.path.join(D, 'template.html'), encoding='utf-8').read().replace('__DATA__', data).replace('__NOW__', now).replace('__STATS__', html.escape(stats))

def main():
    t0 = time.time(); S = {}

    # Recupera l'ultimo catalogo pubblicato (Pages): se RaiPlay è temporaneamente
    # irraggiungibile, conserva i dati precedenti invece di svuotare le sezioni.
    previous = None
    for old_path in (os.path.join(D, 'catalogo.json'),
                     'https://edbass1.github.io/catalogo-streaming/catalogo.json'):
        try:
            if old_path.startswith('http'):
                previous = get(old_path, tries=1)
            elif os.path.exists(old_path):
                with open(old_path, encoding='utf-8') as old_file:
                    previous = json.load(old_file)
            if isinstance(previous, dict) and isinstance(previous.get('sections'), dict):
                break
            previous = None
        except Exception as e:
            print('WARN impossibile leggere il catalogo precedente:', e)
            previous = None

    def rai_safe(tipologia, plat_label):
        try:
            return rai_section(tipologia, plat_label)
        except Exception as e:
            old_items = []
            if previous:
                for section in previous.get('sections', {}).values():
                    if isinstance(section, list):
                        old_items.extend(x for x in section
                                         if isinstance(x, dict) and x.get('platform') == plat_label)
            if old_items:
                print(f'WARN {plat_label}: RaiPlay non disponibile ({e}); mantengo {len(old_items)} elementi precedenti')
                return old_items
            print(f'WARN {plat_label}: RaiPlay non disponibile ({e}); nessun dato precedente recuperabile')
            return []

    S['RaiPlay'] = rai_safe('film', 'RaiPlay Film') + rai_safe('serieitaliane', 'RaiPlay Serie italiane')
    teche = rai_safe('techerai', 'Teche Rai')
    S['RSI Play'] = rsi(); rsi_seen(S['RSI Play'])
    # Cataloghi pubblici Sky Cinema e Sky Serie.
    for sky_label, (sky_url, sky_kind, sky_route, sky_page_name) in SKY_PAGES.items():
        try:
            sky_rows = load_sky_catalog(sky_label, sky_url, sky_kind, sky_route, sky_page_name)
            S[sky_label] = [{
                'platform': sky_label, 'title': x['title'], 'year': '',
                'genres': [], 'url': x['url'], 'desc': '',
                'added': '', 'prima': False, 'popular': False, 'label': '',
                'poster': x.get('poster', '')
            } for x in sky_rows]
            print(f'{sky_label}: {len(S[sky_label])} titoli')
        except Exception as e:
            old_items = previous.get('sections', {}).get(sky_label, []) if previous else []
            if isinstance(old_items, list) and old_items:
                S[sky_label] = old_items
                print(f'WARN {sky_label}: fonte non disponibile ({e}); mantengo {len(old_items)} elementi precedenti')
            else:
                S[sky_label] = []
                print(f'WARN {sky_label}: fonte non disponibile ({e})')
    # LA7 Cinema rimosso dal catalogo.
    def eps(e):
        d = get(e['url'] + '.json', tries=2) or {}
        e['episodes'] = sum((st.get('episode_size') or {}).get('number') or 0 for b in d.get('blocks', []) for st in b.get('sets', []))
    pmap(eps, teche)
    S['Teche Rai'] = teche
    print('Teche box set (>1 episodio):', sum(e['episodes'] > 1 for e in teche))
    idx, ratings, title_genres = imdb_index()
    stats = []
    for k, v in S.items():
        tot = len(v); h = enrich(v, idx, ratings, title_genres)
        for e in v:
            e['type'] = 'teche' if k == 'Teche Rai' else ('serie' if 'Serie' in e['platform'] else 'film')
            if e.get('type') == 'film' and str(e.get('year') or '').isdigit() and int(e['year']) <= 1989 and 'Classici' not in e['genres']:
                e['genres'].append('Classici')
            # Su Sky distinguiamo le uscite recenti dalle vere prime visioni TV,
            # che il catalogo pubblico non certifica.
            if k.startswith('Sky ') and str(e.get('year') or '').isdigit() and int(e['year']) >= datetime.date.today().year - 1:
                e['prima'] = True
                e['primaLabel'] = 'Novità (uscita recente)'
            e['excluded'] = any(EXCL.search(g) for g in e['genres'])
            e['clou'] = (e.get('votes') or 0) >= CLOU_VOTES or (e['popular'] and (e.get('rating') or 0) >= 6.5)
        stats.append(f'{k}: {tot} titoli, {h} con voto IMDb, {sum(bool(e["genres"]) for e in v)} con genere, {sum(e["excluded"] for e in v)} esclusi per genere, {sum(e["prima"] for e in v)} prime visioni/novità, {sum(e["clou"] and not e["excluded"] for e in v)} Il Clou')
    teche.sort(key=lambda e: e['added'], reverse=True)
    for k, v in S.items():
        f = sum(e['type'] == 'film' for e in v); print(f'{k}: {f} film, {len(v) - f} serie')
    s = ' | '.join(stats); print(s)
    open(os.path.join(D, 'index.html'), 'w', encoding='utf-8').write(page(S, [], s))
    json.dump({'sections': S}, open(os.path.join(D, 'catalogo.json'), 'w'), ensure_ascii=False)
    print('ok in %.0fs' % (time.time() - t0))
main()
