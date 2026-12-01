#!/usr/bin/env python3
"""Read-only Stash GraphQL performer duplicate auditor. Python 3.9+, no dependencies."""
import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from pathlib import Path

QUERY = '''query PerformerAudit($filter: FindFilterType!) {
  findPerformers(filter: $filter) {
    count
    performers { id name alias_list }
  }
}'''

def normalize(value):
    value = unicodedata.normalize('NFKD', value or '')
    value = ''.join(c for c in value if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]+', '', value.casefold())

def graphql(endpoint, api_key, query, variables):
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if api_key:
        headers['ApiKey'] = api_key
    req = Request(endpoint, data=json.dumps({'query': query, 'variables': variables}).encode(), headers=headers, method='POST')
    with urlopen(req, timeout=90) as response:
        result = json.load(response)
    if result.get('errors'):
        raise RuntimeError(json.dumps(result['errors'], indent=2))
    return result['data']['findPerformers']

def get_performers(endpoint, api_key, page_size):
    page = 1
    found = []
    while True:
        result = graphql(endpoint, api_key, QUERY, {'filter': {'page': page, 'per_page': page_size}})
        batch = result['performers']
        found.extend(batch)
        total = result['count']
        print(f'Fetched {len(found)}/{total} performers', file=sys.stderr)
        if not batch or len(found) >= total:
            break
        page += 1
    return found

def write_csv(path, headers, rows):
    with path.open('w', newline='', encoding='utf-8-sig') as handle:
        writer = csv.DictWriter(handle, fieldnames=headers, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', required=True, help='Stash base URL, e.g. http://localhost:9999')
    parser.add_argument('--api-key', default='', help='Stash API key, if authentication enabled')
    parser.add_argument('--output', default='stash_audit', help='Output folder')
    parser.add_argument('--threshold', type=float, default=88, help='Fuzzy score minimum 0-100 (default: 88)')
    parser.add_argument('--page-size', type=int, default=500)
    parser.add_argument('--min-length', type=int, default=5, help='Minimum normalized length for fuzzy comparisons')
    args = parser.parse_args()
    if not 0 <= args.threshold <= 100 or args.page_size < 1 or args.min_length < 1:
        parser.error('Invalid threshold, page size, or minimum length')
    base = args.url.rstrip('/')
    endpoint = base if base.endswith('/graphql') else base + '/graphql'
    profile_base = base[:-8] if base.endswith('/graphql') else base
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    try:
        performers = get_performers(endpoint, args.api_key, args.page_size)
    except (HTTPError, URLError, RuntimeError, TimeoutError) as exc:
        sys.exit(f'GraphQL request failed: {exc}')

    names = []
    performer_rows = []
    for p in performers:
        pid = str(p['id'])
        primary = p.get('name') or ''
        aliases = p.get('alias_list') or []
        if isinstance(aliases, str):
            aliases = [a.strip() for a in aliases.split(',') if a.strip()]
        aliases = list(dict.fromkeys(a.strip() for a in aliases if a and a.strip()))
        url = f'{profile_base}/performers/{pid}'
        performer_rows.append({'performer_id': pid, 'name': primary, 'aliases': ' | '.join(aliases), 'stash_url': url})
        for kind, value in [('primary', primary)] + [('alias', a) for a in aliases]:
            key = normalize(value)
            if key:
                names.append({'id': pid, 'primary': primary, 'kind': kind, 'value': value, 'key': key, 'url': url})

    write_csv(out / 'all_performers.csv', ['performer_id', 'name', 'aliases', 'stash_url'], performer_rows)
    index = defaultdict(list)
    for item in names:
        index[item['key']].append(item)

    # Pair-level deduplication: retain the strongest evidence for each performer pair.
    matches = {}
    def record(a, b, score, match_type):
        if a['id'] == b['id']:
            return
        if int(a['id']) > int(b['id']):
            a, b = b, a
        pair = (a['id'], b['id'])
        rank = (score, int(a['kind'] == 'primary') + int(b['kind'] == 'primary'))
        previous = matches.get(pair)
        if previous is None or rank > previous[0]:
            matches[pair] = (rank, {
                'match_type': match_type, 'score': round(score, 1),
                'performer_1_id': a['id'], 'performer_1_name': a['primary'],
                'performer_1_field': a['kind'], 'performer_1_matched_name': a['value'],
                'performer_1_url': a['url'],
                'performer_2_id': b['id'], 'performer_2_name': b['primary'],
                'performer_2_field': b['kind'], 'performer_2_matched_name': b['value'],
                'performer_2_url': b['url'],
            })

    for group in index.values():
        if len(group) > 1:
            for i, a in enumerate(group):
                for b in group[i + 1:]:
                    record(a, b, 100.0, 'EXACT_NORMALIZED')

    # Block by initial and length to avoid O(N^2) comparisons across entire database.
    # This is a candidate heuristic, not exhaustive fuzzy matching.
    blocks = defaultdict(list)
    for item in names:
        key = item['key']
        if len(key) >= args.min_length:
            blocks[key[0]].append(item)
    comparisons = 0
    for block in blocks.values():
        unique = defaultdict(list)
        for item in block:
            unique[item['key']].append(item)
        keys = sorted(unique, key=len)
        for i, left in enumerate(keys):
            for right in keys[i + 1:]:
                if len(right) - len(left) > max(2, int(len(right) * (1 - args.threshold / 100)) + 1):
                    continue
                comparisons += 1
                score = 100 * SequenceMatcher(None, left, right, autojunk=False).ratio()
                if score >= args.threshold:
                    for a in unique[left]:
                        for b in unique[right]:
                            record(a, b, score, 'FUZZY')

    rows = [v[1] for v in matches.values()]
    rows.sort(key=lambda r: (-r['score'], r['performer_1_name'].casefold(), r['performer_2_name'].casefold()))
    fields = ['match_type', 'score', 'performer_1_id', 'performer_1_name', 'performer_1_field',
              'performer_1_matched_name', 'performer_1_url', 'performer_2_id', 'performer_2_name',
              'performer_2_field', 'performer_2_matched_name', 'performer_2_url']
    write_csv(out / 'possible_duplicates.csv', fields, rows)
    write_csv(out / 'exact_duplicates.csv', fields, [r for r in rows if r['match_type'] == 'EXACT_NORMALIZED'])
    write_csv(out / 'fuzzy_duplicates.csv', fields, [r for r in rows if r['match_type'] == 'FUZZY'])
    print(f'\nPerformers: {len(performers)} | Names/aliases: {len(names)} | Candidate comparisons: {comparisons}')
    print(f'Possible duplicate pairs: {len(rows)} (exact: {sum(r["match_type"] == "EXACT_NORMALIZED" for r in rows)}, fuzzy: {sum(r["match_type"] == "FUZZY" for r in rows)})')
    print(f'CSV files saved to: {out.resolve()}')

if __name__ == '__main__':
    main()
