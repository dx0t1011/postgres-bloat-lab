"""Check final empirical evidence, not mock implementations."""
import json
from lab import ROOT

def main():
    data=json.loads((ROOT/'результаты/experiment.json').read_text())
    assert data['parameters']['rows']==300000
    assert len(data['runs'])==12
    assert {(r['round'],r['method'])for r in data['runs']}=={
        (n,m)for n in range(1,4)for m in ['control','vacuum','reindex','full']}
    for r in data['runs']:
        assert r['exact_data_equal'] and r['clone_baseline_equal']
        assert r['signature']['rows']==120000
        assert r['after']['heap']['tuple_count']==120000
        assert r['reuse']['heap']['tuple_count']==150000
        assert r['before']['sizes']['heap_bytes']==163840000
        for q in r['benchmark'].values():
            assert len(q['plans'])==len(q['times_ms'])==10
            assert all(t>=0 for t in q['times_ms'])
    a=json.loads((ROOT/'результаты/autovacuum.json').read_text())
    assert a['logical_equal'] and len(a['cycles'])==3
    assert all(c['new_autovacuum_observed']for c in a['cycles'])
    print('Validated: 12 equal-baseline branches, exact data comparisons, 360 timed plans, 3 automatic-vacuum cycles.')

if __name__=='__main__':main()
