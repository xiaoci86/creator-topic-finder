"""Deterministic, synthetic fixtures. No network access."""
import sys
import unittest
from pathlib import Path
from datetime import timedelta

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'skills'/'creator-topic-finder'/'scripts'))
from radar import attach_history, analyse, post, collect, moment, validate, trend_rows
from review import summarize

NOW = moment('2026-01-06T00:00:00+08:00')
P = {'keywords':['AI','编辑'],'account':'tester','exclude':['抽奖']}


def item(i=1,hours=2,views=100,author='peer',format='photos',body='AI 编辑'):
    return dict(id=str(10000000000+i),author=dict(screen_name=author,followers=2000),
                text=body,created_at=(NOW-timedelta(hours=hours)).isoformat(),media={format:['a']},
                views=views,likes=11,bookmarks=0,replies=3)


def run_rows(*xs,profile=P):
    data={'observed_at':NOW.isoformat(),'posts':[post(x,'fixture') for x in xs]}
    return analyse(profile,data)


class Radar(unittest.TestCase):
    def test_window_and_self(self):
        d=run_rows(item(0,author='Tester'),item(1,24),item(2,72),item(3,73),item(4,-1))
        self.assertEqual([t['window'] for t in d['candidates']],['24h','24-72h'])
        self.assertEqual(len(d['own']),1)

    def test_duplicate_missing_zero(self):
        t=item()
        d=run_rows(t,{**t,'views':None},item(2,views=0),{**item(3),'bookmarks':None})
        self.assertEqual(len(d['candidates']),3)
        self.assertTrue(all(x['saves_per_1000'] is None for x in d['candidates']))

    def test_switch_niche(self):
        x,y=item(body='email'),item(2,body='AI 画稿')
        self.assertEqual(run_rows(x,y)['candidates'][0]['text'],'AI 画稿')
        self.assertEqual(run_rows(x,y,profile={'keywords':['email']})['candidates'][0]['text'],'email')
        self.assertEqual(run_rows(item(body='AI 抽奖'))['candidates'],[])

    def test_baseline(self):
        before=[item(i,100+i) for i in range(2,7)]
        extra=[item(20,110,format='videos'),item(21,110,author='notpeer'),
               item(22,1080),{**item(23,115),'reposted_by':'someone'},
               {**item(24,116),'replying_to':{'status':'123'}},item(25,123,body='coffee')]
        d=run_rows(item(1,views=350),*before,*extra)['candidates'][0]
        self.assertEqual((d['baseline_n'],d['vs_median'],d['small_breakout_lead']),(5,3.5,True))
        self.assertFalse(run_rows(item(1,views=350),*before[:-1],*extra)['candidates'][0]['small_breakout_lead'])
        self.assertFalse(run_rows({**item(1,views=350),'author':{'screen_name':'peer'}},*before)['candidates'][0]['small_breakout_lead'])
        self.assertFalse(run_rows(item(1,views=350),*[dict(t,views=0) for t in before])['candidates'][0]['small_breakout_lead'])

    def test_late_detail_excludes_reply(self):
        low=post(item(),'蓝不住 lanbuzhu.org')
        real=post({**item(),'replying_to':{'status':'1'}},'FxTwitter detail')
        for rows in ([real,low],[low,real]):
            self.assertEqual(analyse(P,dict(observed_at=NOW.isoformat(),posts=rows))['candidates'],[])

    def test_same_format_other_topic(self):
        hist=[item(i,100+i,body='编辑') for i in range(2,7)]
        d=run_rows(item(views=500,body='AI'),*hist)['candidates'][0]
        self.assertEqual(d['baseline_n'],0)
        p=dict(P,groups={'软件':['AI','编辑']})
        self.assertEqual(run_rows(item(views=500,body='AI'),*hist,profile=p)['candidates'][0]['baseline_n'],5)
        rows=[post(item(views=500),'FxTwitter detail')]+[post(x,'蓝不住 lanbuzhu.org') for x in hist]
        self.assertEqual(analyse(p,dict(observed_at=NOW.isoformat(),posts=rows))['candidates'][0]['baseline_n'],0)

    def test_one_bad_entry(self):
        def fake(url,raw):
            if '/hot?' in url:return {'rows':[item(),{'id':'invalid'}]}
            raise OSError('offline')
        d=collect(P,fake)
        self.assertEqual(len(d['posts']),2)
        self.assertTrue('skipped' in d['errors'][0]['reason'])

    def test_network_fallback_and_replies(self):
        t=item(hours=1)
        a={**item(31,author='reader'),'replying_to':{'status':t['id']}}
        def fake(url,raw):
            if '/media?' in url:return {'results':[t]}
            if '/conversation/' in url:return {'status':t,'replies':[a,a,item(32)]}
            raise OSError('offline')
        d=collect(dict(P,peers=['peer'],post_ids=[t['id']]),fake)
        self.assertTrue(d['errors'])
        self.assertEqual(len(d['discussions'][t['id']]),1)
        self.assertTrue(d['discussions'][t['id']][0]['direct'])
        self.assertEqual(d['posts'][0]['source'],'FxTwitter media')

    def test_scope_of_auto_discussions(self):
        t=item(author='tester')
        def fake(url,raw):
            if '/statuses?' in url:return {'results':[t]}
            if '/conversation/' in url:return {'status':t,'replies':[]}
            raise OSError('offline')
        d=collect(dict(P,auto_discussions=1),fake)
        self.assertIn(t['id'],d['discussions'])
        self.assertEqual(collect(P,fake)['discussions'],{})

    def test_no_silent_fallback(self):
        d=collect(P,lambda u,r: {})
        self.assertTrue(d['errors'])
        self.assertEqual(analyse(P,d)['candidates'],[])

    def test_projects(self):
        x=trend_rows('<article><h2><a href="/org/test">x</a></h2><p>AI charts</p>1,456 stars today</article>')
        d=analyse(P,{'observed_at':NOW.isoformat(),'projects':x})
        self.assertEqual(d['projects'][0]['window'],'ranking only')
        self.assertEqual(d['projects'][0]['stars_today'],1456)

    def test_bad_profile(self):
        for pair in ({'account':'x/../../'},{'repos':['a/..']},{'post_ids':['hi']},{'auto_discussions':8},{'keywords':[]}):
            with self.assertRaises(ValueError):validate(dict(P,**pair))

    def test_prior_is_separate(self):
        r=run_rows()
        h=run_rows(item(author='tester'))
        h['observed_at']=(NOW-timedelta(hours=1)).isoformat()
        attach_history(r,h)
        self.assertEqual((len(r['own']),len(r['candidates']),len(r['prior_own']['posts'])),(0,0,1))
        with self.assertRaises(ValueError):attach_history(r,dict(h,account='other'))
        with self.assertRaises(ValueError):attach_history(r,dict(h,observed_at=NOW.isoformat()))
        current=run_rows(item(author='tester'))
        attach_history(current,h)
        self.assertNotIn('prior_own',current)

    def test_review(self):
        a=dict(account='demo',hours='24',post_id='1',topic='A',views='200',bookmarks='2',minutes='10',reader_questions='')
        b={**a,'post_id':'2','views':'0','bookmarks':'0'}
        x=summarize([a,b,dict(a,hours='168')])
        self.assertEqual(len(x),2)
        self.assertEqual(x[0]['saves_per_1000'],{'n':1,'median':10})
        self.assertIsNone(x[0]['reader_questions']['median'])
        with self.assertRaises(ValueError):summarize([a,a])


if __name__=='__main__':
    unittest.main()
