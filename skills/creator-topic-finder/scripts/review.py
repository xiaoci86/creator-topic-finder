"""Summarize local CSV only. Compare the same account and observation window."""
import argparse
import csv
import json
from collections import defaultdict
from statistics import median


def number(s):
    if s is None or not s.strip():
        return None
    if not s.isascii() or not s.isdigit():
        raise ValueError('expected nonnegative integer or blank')
    return int(s)


def summarize(rows):
    seen=set()
    by=defaultdict(list)
    for row in rows:
        account=row['account'].strip().lstrip('@').lower()
        hours=number(row['hours'])
        topic=row['topic'].strip()
        post=row['post_id'].strip()
        if not all((account, hours, topic, post)):
            raise ValueError('missing key fields')
        key=(account,hours,post)
        if key in seen:
            raise ValueError('duplicate observation: '+str(key))
        seen.add(key)
        v,b,q,m=[number(row[k]) for k in ('views','bookmarks','reader_questions','minutes')]
        if v==0 and b:
            raise ValueError('check views')
        by[account,hours,topic].append((v,b,1000*b/v if v and b is not None else None,q,m))
    summary=[]
    for (account,hours,topic),records in sorted(by.items()):
        out=dict(account=account,hours=hours,topic=topic,posts=len(records))
        for k,xs in zip(['views','bookmarks','saves_per_1000','reader_questions','minutes'],zip(*records)):
            valid=[v for v in xs if v is not None]
            out[k]=dict(n=len(valid),median=round(median(valid),2) if valid else None)
        summary.append(out)
    return summary


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('csv_path')
    with open(a.parse_args().csv_path,encoding='utf-8-sig',newline='') as f:
        print(json.dumps(summarize(csv.DictReader(f)),ensure_ascii=False,indent=2))
