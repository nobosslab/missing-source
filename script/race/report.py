"""Verify the frozen result and calculate costs. No compiler, chain or internet needed."""
import json, statistics, sys, random, hashlib
from pathlib import Path
from collections import defaultdict
from statistics import median

def inspect(folder):
    def load(f):
        return json.loads((folder/f).read_text())
    def lines(f):
        return [json.loads(row) for row in (folder/f).read_text().splitlines()]
    meta=load('run.json')
    saved=load('targets.json')
    rows=lines('outcomes.jsonl')
    post=lines('audit.jsonl')
    assert load('audit-end.json')['at']>=meta['frozen']>=meta['begin']
    assert meta['outcomes_sha256']==hashlib.sha256((folder/'outcomes.jsonl').read_bytes()).hexdigest()
    assert meta['cap']==6 and meta['deadline_ns']==12_000_000_000
    assert meta['seeds']==[292601,292602,292603]
    assert len(rows)==128 and len(post)==len(saved['cases'])==len(saved['outputs'])==32
    assert len(meta['warmup'])==2 and all('0.8.24+commit.e11b9ed9' in c['version'] for c in meta['versions'])
    queues={'A':[0,1,2,3,4,5], 'B':[7,5,3,1,6,4], 'interleaved':[0,7,1,5,2,3], 'parallel':[0,7,1,5,2,3]}
    price_rng, target_rng,order_rng=map(random.Random,meta['seeds'])
    arms=defaultdict(list)
    distinct, checked, paired=[],[],[]
    for i,(case,target,check) in enumerate(zip(saved['cases'],saved['outputs'],post)):
        assert case['n']==check['n']==i+1
        price=1000*(i+1)+price_rng.randrange(111,999)
        fee=price_rng.randrange(21,211)
        assert len(case['sources'])==4
        for v,s in enumerate(case['sources']):
            assert f'(items % 10000) * {price} + {fee+v};' in s
        assert target_rng.randrange(8)==case['target']
        order=list(queues)
        order_rng.shuffle(order)
        assert case['arms']==order
        choices=[v['runtime'] for v in check['builds']]
        assert len(choices)==8 and choices[case['target']]==target['runtime']
        distinct.append(len(set(choices)))
        part=rows[4*i:4*i+4]
        assert [r['name'] for r in part]==order
        for j,r in enumerate(part):
            name=r['name']
            assert r['n']==i+1
            width=2 if name=='parallel' else 1
            a=r['attempts']
            assert 0<len(a)<=6 and len(a)%width==0
            assert [v['idx'] for v in a]==queues[name][:len(a)]
            assert a[-1]['wave_end_ns']==r['elapsed_ns']
            for pos,b in enumerate(a):
                assert b['worker']==(i+j+pos%width)%2 and b['wave']==1+pos//width
                assert b['runtime']==choices[b['idx']]
                assert b['same']==(b['runtime']==target['runtime'])
                assert b['elapsed_ns']>0 and b['user_us']>=0 and b['system_us']>=0
                w=b['wave_end_ns']
                if pos%width: assert w==a[pos-1]['wave_end_ns']
                elif pos: assert w>a[pos-1]['wave_end_ns'] and a[pos-1]['wave_end_ns']<meta['deadline_ns']
            assert all(not b['same'] for b in a[:-width])
            assert len(a)==6 or r['elapsed_ns']>=meta['deadline_ns'] or any(b['same'] for b in a[-width:])
            assert r['hit']==any(b['same'] and b['wave_end_ns']<=meta['deadline_ns'] for b in a)
            cpu=sum(b['user_us']+b['system_us'] for b in a)
            arms[name].append(dict(n=i+1,hit=r['hit'],builds=len(a),cpu_us=cpu,wall_ns=r['elapsed_ns'],
                                   late=r['elapsed_ns']>meta['deadline_ns']))
        serial,parallel=[arms[k][-1] for k in ('interleaved','parallel')]
        paired.append(dict(n=i+1,serial=serial,parallel=parallel))
    def totals(data):
        hits=sum(r['hit'] for r in data)
        cpu=sum(r['cpu_us'] for r in data)
        elapsed=sum(r['wall_ns'] for r in data)
        return dict(n=len(data),hits=hits,builds=sum(r['builds'] for r in data),timeouts=sum(r['late'] for r in data),
                    cpu_s=cpu/1e6,cpu_s_per_hit=round(cpu/1e6/hits,6) if hits else None,wall_s=round(elapsed/1e9,6),
                    median_ms=round(median(r['wall_ns'] for r in data)/1e6,4))
    scores={name:totals(arms[name]) for name in queues}
    s=scores['interleaved']
    p=scores['parallel']
    common=[pair for pair in paired if pair['serial']['hit'] and pair['parallel']['hit']]
    diffs=[(pair['serial']['wall_ns']-pair['parallel']['wall_ns'])/1e6 for pair in common]
    total_saving=1-p['wall_s']/s['wall_s']
    means={k:round(median(pair[k]['wall_ns'] for pair in common)/1e6,4) if common else None for k in ('serial','parallel')}
    more=sum(r['parallel']['builds']-r['serial']['builds'] for r in common)
    winner=dict(equal_coverage=all(pair['parallel']['hit']==pair['serial']['hit'] for pair in paired),
                common_hits=len(common),median_on_hits_ms=means,paired_median_saving_ms=round(median(diffs),4) if diffs else None,
                faster=sum(d>0 for d in diffs),tied=sum(d==0 for d in diffs),slower=sum(d<0 for d in diffs),
                additional_builds_on_hits=more,additional_attempts=p['builds']-s['builds'],
                elapsed_saved_pct=round(100*total_saving,3),extra_cpu_pct=round(100*(p['cpu_s']/s['cpu_s']-1),3),
                speed_gate=total_saving>=.20 and p['hits']>=s['hits'] and min(distinct)==8)
    return dict(outcomes_sha256=meta['outcomes_sha256'],distinct8=sum(c==8 for c in distinct),checked_attempts=sum(len(r['attempts']) for r in rows),
                target_builds=len(post),audit_builds=sum(len(r['builds']) for r in post),
                scores=scores,comparison=winner)
if __name__=='__main__':
    print(json.dumps(inspect(Path(sys.argv[1])),indent=2))
