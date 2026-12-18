#!/usr/bin/env python3
"""Read public signals for a creator. No login, publishing, LLM or scheduler."""
import argparse
import html
import json
import re
import statistics
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler

UTC = timezone.utc
FX = 'https://api.fxtwitter.com/2/'
LB = 'https://lanbuzhu.org/api/open/v1/hot'
GH = 'https://github.com/trending'
UA = 'CreatorTopicFinder/2.0 (+https://github.com/xiaoci86/creator-topic-finder)'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def read_url(url, raw=False):
    with build_opener(NoRedirect()).open(Request(url, headers={'User-Agent': UA}), timeout=10) as res:
        data = res.read(4_000_001)
    if len(data) > 4_000_000:
        raise ValueError('response too large')
    return data.decode('utf-8') if raw else json.loads(data)


def moment(t):
    if isinstance(t, (int, float)):
        return datetime.fromtimestamp(t, UTC)
    d = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError('timestamp requires offset')
    return d.astimezone(UTC)


def count(x):
    if isinstance(x, bool):
        return None
    return int(x) if str(x).isascii() and str(x).isdigit() else None


def handle(name):
    name = str(name or '').lstrip('@')
    if not re.fullmatch(r'[A-Za-z0-9_]{1,15}', name):
        raise ValueError('invalid public handle')
    return name.lower()


def validate(p):
    if not isinstance(p, dict):
        raise ValueError('profile must be an object')
    for k in ('keywords', 'exclude', 'peers', 'repos', 'post_ids'):
        if not isinstance(p.get(k, []), list) or not all(isinstance(t, str) and t.strip() for t in p.get(k, [])):
            raise ValueError('expected a list of nonempty strings for ' + k)
    if type(p.get('auto_discussions', 0)) is not int or not 0<=p.get('auto_discussions',0)<=5:
        raise ValueError('auto_discussions must be 0..5')
    if not p.get('keywords'):
        raise ValueError('keywords required')
    groups=p.get('groups',{})
    if not isinstance(groups,dict) or any(not isinstance(terms,list) or not terms or
            not all(isinstance(word,str) and word.strip() for word in terms) for terms in groups.values()):
        raise ValueError('groups must map topic names to keyword lists')
    if p.get('account'):
        handle(p['account'])
    for h in p.get('peers', []):
        handle(h)
    for repo in p.get('repos', []):
        if not re.fullmatch(r'[\w-]+/[\w.-]+', repo, re.ASCII) or repo.split('/')[1] in {'.','..'}:
            raise ValueError('invalid repository slug')
    if any(not re.fullmatch(r'[0-9]{10,22}', i) for i in p.get('post_ids', [])):
        raise ValueError('post_ids must be digit strings')
    for k, cap in dict(peers=5, repos=8, post_ids=18).items():
        if len(p.get(k, [])) > cap:
            raise ValueError('too many ' + k + ', limit ' + str(cap))
    if p.get('track', '') not in ('', 'ai', 'crypto', 'finance', 'media'):
        raise ValueError('unknown track')
    if not 1 <= int(p.get('small_max', 10000)) <= 1000000:
        raise ValueError('small_max must be 1..1000000')


def post(x, src):
    a = x.get('author') or x.get('account') or {}
    i = str(x['id'])
    if not re.fullmatch(r'[0-9]{10,22}', i):
        raise ValueError('invalid id')
    h = handle(a.get('screen_name') or a.get('handle') or x.get('handle'))
    dt = moment(x.get('created_timestamp') or x.get('created_at'))
    parent = x.get('replying_to') or {}
    m=x.get('media') or {}
    media_kind=('video' if m.get('videos') else 'image' if m.get('photos') else 'text') if isinstance(m,dict) else str(m)
    fmt='quote' if x.get('quote') else {'photo':'image','photos':'image','videos':'video'}.get(media_kind,media_kind)
    return dict(id=i, format=fmt, author=h, url='https://x.com/'+h+'/status/'+i, source=src,
                text=str(x.get('text') or '')[:1200], created_at=dt.isoformat(),
                followers=count(a.get('followers', x.get('followers'))),
                parent=str(parent.get('status') if isinstance(parent, dict) else '') if parent else '',
                repost=bool(x.get('reposted_by') or x.get('repost')),
                **{k:count(x.get(k)) for k in ('views','likes','bookmarks','replies')})


def trend_rows(doc):
    found = []
    for item in re.split(r'<article\b',doc)[1:]:
        section = item.split('</article>')[0]
        link = re.search(r'<h2\b.*?href="/([\w.-]+/[\w.-]+)"',section,re.S)
        if not link:
            continue
        desc = re.search(r'<p\b[^>]*>(.*?)</p>',section,re.S)
        txt = html.unescape(re.sub('<[^>]+>',' ',desc.group(1))) if desc else ''
        stars = re.search(r'([\d,]+)\s+stars? today',section)
        slug = link.group(1)
        found.append(dict(source='GitHub Trending',title=slug, text=' '.join(txt.split())[:500],
                          url='https://github.com/'+slug, published=None,
                          stars_today=int(stars.group(1).replace(',','')) if stars else None))
    if not found:
        raise ValueError('no trending projects parsed')
    return found


def collect(p, fetch=read_url):
    validate(p)
    obs = dict(posts=[], projects=[], errors=[], checks=[], discussions={})
    def call(source, url, parse, raw=False):
        try:
            result = parse(fetch(url,raw))
            obs['checks'].append({'source':source,'items':len(result)})
            return result
        except Exception as err:
            obs['errors'].append({'source':source,'reason':str(err)[:120]})
            return []
    def unpack(data,key,src):
        if not isinstance(data.get(key),list):
            raise ValueError('missing '+key)
        rows=[]
        for entry in data[key]:
            try:
                rows.append(post(entry,src))
            except (TypeError,ValueError,AttributeError,OverflowError,OSError,KeyError):
                pass
        if len(rows)<len(data[key]):
            obs['errors'].append(dict(source=src,reason='invalid rows skipped: '+str(len(data[key])-len(rows))))
        return rows
    for sort in ('heat','views'):
        args = dict(hours=24, sort=sort, limit=30)
        if p.get('track'):
            args['track']=p['track']
        obs['posts']+=call('蓝不住 lanbuzhu.org '+sort,LB+'?'+urlencode(args),
                           lambda d:unpack(d,'rows','蓝不住 lanbuzhu.org'))
    obs['projects']+=call('GitHub Trending',GH,trend_rows,True)
    for repo in dict.fromkeys(p.get('repos',[])):
        def release(d):
            return [dict(source='GitHub Release',title=repo+' '+str(d.get('name') or d['tag_name']),
                         text=str(d.get('body') or '')[:600],url=d['html_url'],
                         published=moment(d['published_at']).isoformat())]
        obs['projects']+=call(repo,'https://api.github.com/repos/'+repo+'/releases/latest',release)
    people = ([p['account']] if p.get('account') else [])+p.get('peers',[])
    for person in dict.fromkeys(map(handle,people)):
        src='FxTwitter @'+person
        items=call(src,FX+'profile/'+person+'/statuses?count=40',lambda d:unpack(d,'results','FxTwitter timeline'))
        if not items:
            items=call(src+' media fallback',FX+'profile/'+person+'/media?count=40',
                       lambda d:unpack(d,'results','FxTwitter media'))
        obs['posts']+=[t for t in items if t['author']==person]
    if p.get('auto_discussions', 0):
        obs['observed_at']=datetime.now(UTC).isoformat()
        early=analyse(p,obs)
        mine=[t['id'] for t in early['own'] if t['replies'] and t['matched'] and not t['blocked']]
        top=[t['id'] for t in early['candidates'] if t['replies']]
        # Include one relevant first-party conversation unless already supplied.
        pool=top if set(mine).intersection(p.get('post_ids',[])) else mine[:1]+top
        extra=[i for i in pool if i not in p.get('post_ids',[])][:p['auto_discussions']]
    else:
        extra=[]
    for pid in dict.fromkeys(p.get('post_ids',[])+extra):
        def discussion(d):
            root=post(d['status'],'FxTwitter detail')
            if root['id']!=pid:
                raise ValueError('unexpected post')
            responses=[]
            for raw in (d.get('replies') or [])[:50]:
                try:
                    one=post(raw,'FxTwitter reply')
                except (KeyError,ValueError,TypeError,AttributeError):
                    continue
                if one['id']!=pid and one['author']!=root['author']:
                    one['direct']=one['parent']==pid
                    responses.append(one)
            obs['discussions'][pid]=list({t['id']:t for t in responses}.values())
            return [root]
        rows=call('FxTwitter discussion '+pid,FX+'conversation/'+pid,discussion)
        if not rows:
            rows=call('FxTwitter status '+pid,FX+'status/'+pid,lambda d:[post(d['status'],'FxTwitter detail')])
        obs['posts']+=[r for r in rows if r['id']==pid]
    obs['observed_at']=datetime.now(UTC).isoformat()
    return obs


def hits(content, terms):
    text=content.casefold()
    def match(t):
        t=t.strip().casefold()
        if re.fullmatch(r'[a-z0-9]{1,3}',t):
            return re.search(r'(?<![a-z0-9])'+t+r'(?![a-z0-9])',text)
        return t in text
    return [t for t in dict.fromkeys(terms) if match(t)]


def analyse(p,obs):
    validate(p)
    now=moment(obs['observed_at'])
    own=handle(p['account']) if p.get('account') else ''
    def age(t):
        return (now-moment(t)).total_seconds()/3600
    pool={}
    for raw in obs.get('posts',[]):
        rank={'FxTwitter detail':3,'FxTwitter timeline':2,'FxTwitter media':2}
        prev=pool.get(raw['id'])
        if prev and rank.get(prev['source'],1)>rank.get(raw['source'],1):
            continue
        pool[raw['id']]=raw.copy()
    pool={k:t for k,t in pool.items() if not t.get('parent') and not t.get('repost')
          and age(t['created_at'])>=0}
    for x in pool.values():
        x['matched']=hits(x['text'],p['keywords'])
        x['blocked']=hits(x['text'],p.get('exclude',[]))
        x['groups']=[k for k,terms in p.get('groups',{}).items() if hits(x['text'],terms)]
    chosen=[]; own_rows=[]; outside=[]
    for t in pool.values():
        hours=age(t['created_at'])
        t['age_hours']=round(hours,2)
        v=t['views']; b=t['bookmarks']
        t['saves_per_1000']=round(1000*b/v,2) if v and b is not None else None
        t['window']='24h' if hours<=24 else '24-72h' if hours<=72 else 'history'
        if t['author']==own:
            own_rows.append(t)
            continue
        if hours>72 or not t['matched'] or t['blocked']:
            continue
        compare='groups' if p.get('groups') else 'matched'
        prior=[z for z in pool.values() if z['author']==t['author'] and z['matched'] and not z['blocked']
               and not z['source'].startswith('蓝不住') and set(z[compare]).intersection(t[compare])
               and z.get('format')==t.get('format') and t.get('format') in {'text','video','image'}
               and hours<age(z['created_at'])<=hours+30*24 and z['views'] is not None]
        prior=sorted(prior,key=lambda z:moment(z['created_at']),reverse=True)[:20]
        median=statistics.median(z['views'] for z in prior) if len(prior)>=5 else None
        ratio=round(v/median,2) if median and v is not None else None
        t.update(baseline_n=len(prior),median_views=median,vs_median=ratio,
                 baseline_links=[z['url'] for z in prior],
                 small_breakout_lead=bool(t['followers'] and t['followers']<=int(p.get('small_max',10000))
                                     and ratio is not None and v>=3*median))
        chosen.append(t)
    for raw in obs.get('projects',[]):
        t=raw.copy()
        content=t.get('title','')+' '+t.get('text','')
        t['matched']=hits(content,p['keywords'])
        if not t['matched'] or hits(content,p.get('exclude',[])):
            continue
        if t.get('published'):
            h=age(t['published'])
            if not 0<=h<=72:
                continue
            t['window']='24h' if h<=24 else '24-72h'
        else:
            t['window']='ranking only'
        outside.append(t)
    chosen.sort(key=lambda t:(t['window']=='24h', t['small_breakout_lead'],len(t['matched']),
                              t['bookmarks'] if t['bookmarks'] is not None else -1),reverse=True)
    own_rows.sort(key=lambda t:t['created_at'],reverse=True)
    return dict(observed_at=obs['observed_at'],account=own,checks=obs.get('checks',[]),
                errors=obs.get('errors',[]),unique_originals=len(pool),own=own_rows,
                candidates=chosen,projects=outside,discussions=obs.get('discussions',{}))


def attach_history(res, history):
    """Keep an explicitly supplied, matching prior run separate from the live window."""
    if not res['account'] or history.get('account')!=res['account']:
        raise ValueError('account does not match the history file')
    if moment(history['observed_at']) >= moment(res['observed_at']):
        raise ValueError('history must be older than this snapshot')
    if not res['own']:
        prior=[x for x in history.get('own',[]) if x.get('author')==res['account']]
        res['prior_own']={'observed_at':history['observed_at'],'posts':prior}


def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--profile',required=True,type=Path)
    a.add_argument('--out',required=True,type=Path,help='new local directory')
    a.add_argument('--replay',type=Path,help='local snapshot.json, no network')
    a.add_argument('--history',type=Path,help='earlier signals.json from this account; shown separately if live posts are missing')
    args=a.parse_args()
    p=json.loads(args.profile.read_text(encoding='utf-8-sig'))
    validate(p)
    args.out.mkdir(parents=True,exist_ok=False)
    obs=json.loads(args.replay.read_text(encoding='utf-8-sig')) if args.replay else collect(p)
    res=analyse(p,obs)
    if args.history:
        attach_history(res,json.loads(args.history.read_text(encoding='utf-8-sig')))
    for name,contents in [('snapshot',obs),('signals',res)]:
        (args.out/(name+'.json')).write_text(json.dumps(contents,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(dict(observed_at=obs['observed_at'],replay=bool(args.replay),
          own=len(res['own']),prior_own=len(res.get('prior_own',{}).get('posts',[])),x_candidates=len(res['candidates']),projects=len(res['projects']),
          errors=obs.get('errors',[])),ensure_ascii=True))
    if not obs['posts'] and not obs['projects']:
        return 2
    return 0


if __name__=='__main__':
    sys.exit(main())
