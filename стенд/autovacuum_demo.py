"""Paired supplementary test: same data, automatic vacuum on versus off."""
import time
from pathlib import Path
from psycopg import sql
from lab import connect, save, ROOT

def metrics(c,name):
    c.execute('SELECT pg_stat_clear_snapshot()')
    d=c.execute('SELECT * FROM pgstattuple(%s::regclass)',(name,)).fetchone()
    d['stats']=c.execute('''SELECT n_live_tup,n_dead_tup,autovacuum_count,
        last_autovacuum FROM pg_stat_user_tables WHERE relname=%s''',(name,)).fetchone()
    return d

def main():
    db='bloat_autovac_demo_'+str(int(time.time()))
    with connect() as admin:
        admin.execute(sql.SQL('CREATE DATABASE {} TEMPLATE template0').format(sql.Identifier(db)))
        try:
            with connect(db) as c:
                c.execute('CREATE EXTENSION pgstattuple')
                for name,enabled in [('auto_on',True),('auto_off',False)]:
                    c.execute(sql.SQL('''CREATE TABLE {} (id bigint PRIMARY KEY, value bigint,
                     payload text) WITH (autovacuum_enabled={},
                     autovacuum_vacuum_threshold=50,autovacuum_vacuum_scale_factor=0.01,
                     autovacuum_vacuum_cost_delay=0)''').format(sql.Identifier(name),sql.Literal(enabled)))
                    c.execute(sql.SQL('''INSERT INTO {} SELECT g,g,repeat(md5(g::text),4)
                      FROM generate_series(1,100000) g''').format(sql.Identifier(name)))
                    c.execute(sql.SQL('VACUUM (ANALYZE) {}').format(sql.Identifier(name)))
                out={'rows_initial':100000,'poll_seconds':1,'timeout_seconds':30,
                     'scale_factor':0.01,'threshold':50,'cycles':[]}
                for cycle in range(1,4):
                    entry={'cycle':cycle}
                    for name in ['auto_on','auto_off']:
                        c.execute(sql.SQL('UPDATE {} SET value=value+1 WHERE id % 2=0').format(sql.Identifier(name)))
                    c.execute('SELECT pg_stat_force_next_flush()')
                    entry['immediate']={name:metrics(c,name) for name in ['auto_on','auto_off']}
                    start=time.perf_counter()
                    previous=entry['immediate']['auto_on']['stats']['autovacuum_count']
                    observed=False
                    while time.perf_counter()-start<30:
                        c.execute('SELECT pg_stat_clear_snapshot()')
                        count=c.execute("SELECT autovacuum_count FROM pg_stat_user_tables WHERE relname='auto_on'").fetchone()['autovacuum_count']
                        if count>previous:observed=True;break
                        time.sleep(1)
                    entry['wait_seconds']=time.perf_counter()-start
                    entry['new_autovacuum_observed']=observed
                    entry['settled']={name:metrics(c,name) for name in ['auto_on','auto_off']}
                    out['cycles'].append(entry)
                    print('autovac cycle',cycle,'observed',observed,'wait',round(entry['wait_seconds'],2),flush=True)
                equal=c.execute('''SELECT NOT EXISTS(
                  (SELECT * FROM auto_on EXCEPT ALL SELECT * FROM auto_off)
                  UNION ALL (SELECT * FROM auto_off EXCEPT ALL SELECT * FROM auto_on)) AS equal''').fetchone()['equal']
                out['logical_equal']=equal
                assert equal
                save(ROOT/'результаты/autovacuum.json',out)
        finally:admin.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(db)))

if __name__=='__main__':main()
