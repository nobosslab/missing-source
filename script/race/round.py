"""One fixed-budget search round. Read protocol.md before running. Python 3.11+ and Node 24."""
import argparse, datetime, gzip, hashlib, json, os, platform, random, subprocess, time
from pathlib import Path
from contextlib import ExitStack, contextmanager

ROOT = Path(__file__).resolve().parent
COMPILER = '11b054b55273ec55f6ab3f445eb0eb2c83a23fed43d10079d34ac3eabe6ed8b1'
PROTOCOL = '1d1652a162e98ae2c85c8659ec721c924170198c8e0252a8091dd3aa44af79fc'
N, CAP, DEADLINE = 32, 6, 12_000_000_000
SEEDS = [292601, 292602, 292603]
A = list(range(8))
B = [7, 5, 3, 1, 6, 4, 2, 0]
WEAVE = list(dict.fromkeys(x for ab in zip(A, B) for x in ab))
ARMS = {'A': A, 'B': B, 'interleaved': WEAVE, 'parallel': WEAVE}
assert WEAVE[:6] == [0,7,1,5,2,3]

def digest(x):
    return hashlib.sha256(x).hexdigest()

def source(price, fee):
    return ('// SPDX-License-Identifier: MIT\npragma solidity 0.8.24;\n'
            'contract Subtotal {\n'
            '    function subtotal(uint256 items) external pure returns (uint256) {\n'
            f'        return (items % 10000) * {price} + {fee};\n'
            '    }\n}\n')

def inventory():
    prices, targets, rotations = map(random.Random, SEEDS)
    for n in range(1, N+1):
        # Disjoint ranges ensure no two orders use the same integer price.
        price = 1000*n + prices.randrange(111,999)
        fee = prices.randrange(21,211)
        options = [source(price, fee+v) for v in range(4)]
        order = list(ARMS)
        rotations.shuffle(order)
        yield dict(n=n, sources=options, target=targets.randrange(8), arms=order)

def request(case, idx):
    return {'source': case['sources'][idx//2], 'optimize': bool(idx % 2)}

def dispatch(proc, question):
    proc.stdin.write(json.dumps(question, separators=(',',':'))+'\n')
    proc.stdin.flush()

def response(proc):
    line = proc.stdout.readline()
    if not line:
        raise RuntimeError(f'Compiler ended, code {proc.poll()}')
    return json.loads(line)

@contextmanager
def worker(compiler, versions):
    start = time.perf_counter_ns()
    proc = subprocess.Popen(['node', '--v8-pool-size=1', str(ROOT/'builder.cjs'), str(compiler.resolve())],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    try:
        version = response(proc)
        versions.append(dict(setup_ns=time.perf_counter_ns()-start, **version))
        yield proc
    finally:
        proc.stdin.close()
        if proc.wait(timeout=30) != 0:
            raise RuntimeError('Compiler did not exit cleanly')
        proc.stdout.close()

def arm(case, name, pool, first, target):
    width = 2 if name=='parallel' else 1
    commands = [(idx,request(case,idx)) for idx in ARMS[name][:CAP]]
    attempts = []
    started = time.perf_counter_ns()
    for pos in range(0,CAP,width):
        elapsed = time.perf_counter_ns()-started
        if elapsed >= DEADLINE: break
        wave = commands[pos:pos+width]
        for offset,(_,question) in enumerate(wave):
            dispatch(pool[(first+offset)%2], question)
        results = [response(pool[(first+offset)%2]) for offset in range(width)]
        elapsed = time.perf_counter_ns()-started
        for offset,((idx,_),out) in enumerate(zip(wave,results)):
            attempts.append(dict(idx=idx,worker=(first+offset)%2,wave=pos//width+1,
                                 wave_end_ns=elapsed,same=out['runtime']==target,**out))
        if any(out['runtime']==target for out in results): break
    return dict(n=case['n'], name=name, elapsed_ns=elapsed, attempts=attempts,
                hit=any(a['same'] and a['wave_end_ns']<=DEADLINE for a in attempts))

def stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def write(path, obj):
    with path.open('x') as out:
        json.dump(obj,out,separators=(',',':'))
        out.write('\n')

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler',type=Path,help='pinned soljson 0.8.24 as a .cjs file or gzip')
    parser.add_argument('out',type=Path,help='empty output directory')
    args=parser.parse_args()
    args.out.mkdir(exist_ok=True)
    assert not list(args.out.glob('*.json*')), 'Preserve every round. Use an empty results directory.'
    assert digest((ROOT/'protocol.md').read_bytes())==PROTOCOL
    raw=args.compiler.read_bytes()
    if raw.startswith(bytes.fromhex('1f8b')): raw=gzip.decompress(raw)
    assert digest(raw)==COMPILER
    assert int(os.environ.get('LAB_CPUS','2'))==2, 'This comparison needs two CPUs'
    info=dict(start=stamp(),seeds=SEEDS,deadline_ns=DEADLINE,cap=CAP,protocol=PROTOCOL,compiler=COMPILER,
              scripts={p.name:digest(p.read_bytes()) for p in (ROOT/'builder.cjs',ROOT/'round.py')},
              python=platform.python_version(),os=platform.system(),machine=platform.machine(),
              cpus=os.environ.get('LAB_CPUS'),versions=[],warmup=[],queues=ARMS)
    cases=list(inventory())
    targets=[]
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        tmp=Path(td)/'soljson.cjs'
        tmp.write_bytes(raw)
        with worker(tmp,info['versions']) as prepare:
            for case in cases:
                dispatch(prepare,request(case,case['target']))
                targets.append(response(prepare))
        write(args.out/'targets.json',dict(cases=cases,outputs=targets))
        info['prepared']=stamp()
        with ExitStack() as work:
            pool=[work.enter_context(worker(tmp,info['versions'])) for _ in range(2)]
            for i,proc in enumerate(pool):
                dispatch(proc,dict(source=source(7+i,3+i),optimize=bool(i)))
                info['warmup'].append(response(proc))
            info['begin']=stamp()
            with (args.out/'outcomes.jsonl').open('x') as log:
                for i,(case,t) in enumerate(zip(cases,targets)):
                    for j,name in enumerate(case['arms']):
                        result=arm(case,name,pool,(i+j)%2,t['runtime'])
                        print(json.dumps(result,separators=(',',':')),file=log,flush=True)
                    print('scored',case['n'],'of',N,flush=True)
            info['frozen']=stamp()
        info['outcomes_sha256']=digest((args.out/'outcomes.jsonl').read_bytes())
        write(args.out/'run.json',info)
        # Rebuild all eight versions only after the outcome file has closed.
        with worker(tmp,info['versions']) as verifier, (args.out/'audit.jsonl').open('x') as audit:
            for case,t in zip(cases,targets):
                options=[]
                for idx in range(8):
                    dispatch(verifier,request(case,idx))
                    options.append(response(verifier))
                print(json.dumps(dict(n=case['n'],builds=options),separators=(',',':')),file=audit,flush=True)
        write(args.out/'audit-end.json',dict(at=stamp(),process=info['versions'][-1]))

if __name__=='__main__': main()
