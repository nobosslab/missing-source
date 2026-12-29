"""Gather the frozen comparison inputs. Downloads only. No compiler runs and no wallet."""
import argparse
import hashlib
import json
import re
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = json.loads((HERE / 'cases.json').read_text())
SOURCES = HERE.parents[1] / 'dist' / 'submissions.json'
LAB = 'https://raw.githubusercontent.com/nobosslab/missing-source-answers/5bb17f90725ada0e12f286011b48bd04930ced9b/'
BIN = 'https://binaries.soliditylang.org/bin/'
MIRROR = 'https://raw.githubusercontent.com/ethereum/solc-bin/e58d6a7acb15ac6bbad00466018fc6fd882e5ab0/bin/'
READERS = ['https://ethereum-rpc.publicnode.com', 'https://ethereum.public.blockpi.network/v1/rpc/public']


def require(ok, label):
    if not ok:
        raise ValueError(label)


def fetch(url, post=None, limit=4_000_000):
    data = None if post is None else json.dumps(post).encode()
    req = urllib.request.Request(url, data, {'Content-Type': 'application/json', 'User-Agent': 'MissingSource/1.0'})
    with urllib.request.urlopen(req, timeout=60) as response:
        raw = response.read(limit + 1)
    require(len(raw) <= limit, 'Download exceeds limit')
    return raw


def compiler(info):
    try:
        return fetch(BIN + info['file'], limit=info['bytes'])
    except OSError:
        return fetch(MIRROR + info['file'], limit=info['bytes'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, help='dedicated directory outside this checkout')
    parser.add_argument('--offline', action='store_true', help='check contents of an existing cache only')
    parser.add_argument('--reader', choices=['publicnode', 'blockpi'], default='blockpi')
    parser.add_argument('--historical', action='store_true', help='request the original block if the node retains it')
    args = parser.parse_args()
    args.folder.mkdir(exist_ok=True, parents=True)
    total = files = 0

    def save(name, expected, read, *, hex_text=False):
        nonlocal total, files
        path = args.folder / name
        require(not path.is_symlink() and path.parent == args.folder, 'Invalid path')
        exists = path.exists()
        if args.offline and not exists:
            raise ValueError('Missing ' + name)
        data = path.read_bytes() if exists else read()
        raw = bytes.fromhex(data.decode('ascii')) if hex_text else data
        require(hashlib.sha256(raw).hexdigest() == expected, 'Digest mismatch for ' + name)
        if not exists:
            with path.open('xb') as out:
                out.write(data)
        total += len(data)
        files += 1

    last_call = 0.0

    def rpc(method, params):
        nonlocal last_call
        # Public providers may have a one-request-per-second limit.
        time.sleep(max(0, last_call + 1.2 - time.monotonic()))
        last_call = time.monotonic()
        host = READERS[int(args.reader == 'blockpi')]
        result = json.loads(fetch(host, dict(jsonrpc='2.0', id=1, method=method, params=params)))
        require(result.get('id') == 1 and 'result' in result,
                'No response for ' + method + ' (RPC code ' + str(result.get('error', {}).get('code')) + ')')
        return result['result']

    height = CASES['ethereum']
    tag = None

    def runtime(address):
        nonlocal tag
        if not tag:
            require(rpc('eth_chainId', []) == '0x1', 'Wrong chain')
            block = rpc('eth_getBlockByNumber', [height['number'] if args.historical else 'finalized', False])
            if args.historical:
                require(all(block[k] == v for k, v in height.items()), 'Wrong block')
            tag = block['number']
            require(re.fullmatch('0x[a-f0-9]+', tag) and int(tag, 16) >= int(height['number'], 16), 'Invalid block')
            print('Reading block', tag, block['hash'], 'and checking every runtime against the original SHA-256')
        text = rpc('eth_getCode', [address, tag])
        require(re.fullmatch(r'0x(?:[\da-fA-F]{2})+', text), 'Missing runtime')
        return text[2:].lower().encode('ascii')

    sources = json.loads(SOURCES.read_text())['files']
    codes = {}
    for case in CASES['builds']:
        digest, address = case['digest'], case['address']
        require(re.fullmatch('[a-f0-9]{64}', digest) and re.fullmatch('0x[a-f0-9]{40}', address), 'Invalid case')
        require(codes.setdefault(address, case['codeHash']) == case['codeHash'], 'Conflicting runtimes')
        # The two deliberate misses never belonged in the collection of full scores.
        save(digest + '.json', digest,
             lambda: sources[digest].encode('utf-8') if case['exact'] else fetch(LAB + digest + '.json'))

    for address, expected in codes.items():
        save(address + '.hex', expected, lambda: runtime(address), hex_text=True)
    for version, info in CASES['compilers'].items():
        require(re.fullmatch(r'0\.\d+\.\d+', version) and re.fullmatch(
            r'soljson-v' + re.escape(version) + r'\+commit\.[a-f0-9]{8}\.js', info['file']), 'Wrong compiler name')
        save(version + '.cjs', info['sha256'], lambda: compiler(info))
    print('Verified', files, 'files,', total, 'bytes')


if __name__ == '__main__':
    main()
