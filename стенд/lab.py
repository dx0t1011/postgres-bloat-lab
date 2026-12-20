#!/usr/bin/env python3
"""Reproducible PostgreSQL 18 bloat laboratory, isolated Unix socket only."""
from __future__ import annotations
import argparse, csv, json, os, platform, statistics, subprocess, time
from pathlib import Path
import psycopg
from psycopg import sql
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / '.runtime' / 'pgdata'
SOCKET = Path('/tmp/bloat_course_socket')
BIN = Path(os.environ.get('PG_BIN', '/opt/homebrew/opt/postgresql@18/bin'))
PORT = 55439

def connect(db='postgres'):
    return psycopg.connect(host=str(SOCKET), port=PORT, user='bloat_lab',
                           dbname=db, autocommit=True, row_factory=dict_row)

def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str))

def start():
    SOCKET.mkdir(exist_ok=True, mode=0o700)
    if not DATA.exists():
        DATA.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([str(BIN/'initdb'), '-D', str(DATA), '-U', 'bloat_lab',
                        '--locale=C', '-E', 'UTF8', '--auth-local=trust',
                        '--auth-host=reject'], check=True)
    cfg = DATA/'postgresql.auto.conf'
    cfg.write_text("listen_addresses = ''\nport = 55439\n"
                   f"unix_socket_directories = '{SOCKET}'\n"
                   "shared_buffers = '256MB'\nwork_mem = '16MB'\n"
                   "maintenance_work_mem = '128MB'\nmax_connections = 20\n"
                   "max_parallel_workers_per_gather = 0\njit = off\n"
                   "track_io_timing = on\nlog_autovacuum_min_duration = 0\n"
                   "autovacuum_naptime = '1s'\nmax_wal_size = '2GB'\n")
    if subprocess.run([str(BIN/'pg_ctl'), '-D', str(DATA), 'status'],
                      capture_output=True).returncode:
        subprocess.run([str(BIN/'pg_ctl'), '-D', str(DATA), '-l',
                        str(DATA.parent/'server.log'), '-w', 'start'], check=True)

def stop():
    subprocess.run([str(BIN/'pg_ctl'), '-D', str(DATA), '-m', 'fast', '-w', 'stop'], check=True)

def signature(c):
    return c.execute('''SELECT count(*) AS rows, sum(id)::text AS sum_id,
      sum(sort_key)::text AS sum_key, sum(amount)::text AS sum_amount,
      sum(hashtextextended(payload,0)::numeric)::text AS payload_checksum
      FROM operations''').fetchone()

def verify_exact(c, rows, seed):
    return c.execute('''WITH expected AS (
      SELECT g::bigint AS id,
        (g::bigint*130363+%s)::bigint %% 1000000007 AS sort_key,
        (g %% 10000)::int+2 AS amount, repeat(md5(g::text),4) AS payload
      FROM generate_series(1,%s) g WHERE g %% 10 >= 6)
      SELECT NOT EXISTS(
        (SELECT * FROM operations EXCEPT ALL SELECT * FROM expected)
        UNION ALL
        (SELECT * FROM expected EXCEPT ALL SELECT * FROM operations)) AS equal''',
                     (2*15485863+seed, rows)).fetchone()['equal']

def collect(c):
    c.execute('SELECT pg_stat_clear_snapshot()')
    sizes = c.execute("""SELECT pg_relation_size('operations') AS heap_bytes,
       pg_table_size('operations') AS table_bytes,
       pg_indexes_size('operations') AS indexes_bytes,
       pg_total_relation_size('operations') AS total_bytes""").fetchone()
    heap = c.execute("SELECT * FROM pgstattuple('operations'::regclass)").fetchone()
    indexes = {name: c.execute('SELECT * FROM pgstatindex(%s::regclass)', (name,)).fetchone()
               for name in ['operations_pkey','operations_sort_idx']}
    stats = c.execute("""SELECT n_live_tup,n_dead_tup,n_tup_upd,n_tup_hot_upd,
        last_vacuum,last_autovacuum,last_analyze,autovacuum_count
        FROM pg_stat_user_tables WHERE relname='operations'""").fetchone()
    return {'sizes':sizes,'heap':heap,'indexes':indexes,'stats':stats}

def environment(c):
    settings=['server_version','block_size','shared_buffers','work_mem','maintenance_work_mem',
              'max_parallel_workers_per_gather','jit','autovacuum','autovacuum_naptime',
              'track_io_timing','fsync','full_page_writes','synchronous_commit','data_checksums',
              'random_page_cost','effective_cache_size']
    env={'platform':platform.platform(),'machine':platform.machine(),
         'python':platform.python_version(),'psycopg':psycopg.__version__,
         'version':c.execute('SELECT version() AS value').fetchone()['value'],
         'settings':{k:c.execute('SELECT current_setting(%s) AS v',(k,)).fetchone()['v'] for k in settings},
         'extensions':c.execute('SELECT extname,extversion FROM pg_extension').fetchall()}
    for args,key in [(['sysctl','-n','hw.memsize'],'ram_bytes'),
                     (['sysctl','-n','machdep.cpu.brand_string'],'cpu')]:
        try:env[key]=subprocess.check_output(args,text=True).strip()
        except (OSError,subprocess.CalledProcessError):pass
    return env

def create_source(admin, db, rows, seed):
    admin.execute(sql.SQL('CREATE DATABASE {} TEMPLATE template0').format(sql.Identifier(db)))
    with connect(db) as c:
        c.execute('CREATE EXTENSION pgstattuple')
        c.execute('''CREATE TABLE operations(
            id bigint PRIMARY KEY, sort_key bigint NOT NULL,
            amount integer NOT NULL, payload text NOT NULL
        ) WITH (fillfactor=100, autovacuum_enabled=false)''')
        c.execute('''INSERT INTO operations SELECT g,
            (g::bigint*104729+%s)::bigint %% 1000000007, (g %% 10000)::int,
            repeat(md5(g::text),4) FROM generate_series(1,%s) g''',(seed,rows))
        c.execute('CREATE INDEX operations_sort_idx ON operations(sort_key) WITH (fillfactor=90)')
        c.execute('VACUUM (ANALYZE) operations')
        initial=collect(c)
        holder=connect(db)
        try:
            holder.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
            holder.execute('SELECT count(*) FROM operations')
            for cycle in [1,2]:
                c.execute('''UPDATE operations SET sort_key=
                    (id*130363+%s)::bigint %% 1000000007, amount=amount+1''',
                          (cycle*15485863+seed,))
            c.execute('DELETE FROM operations WHERE id % 10 < 6')
            expected=signature(c)
            retained=collect(c)
        finally:
            holder.execute('ROLLBACK');holder.close()
        c.execute('SELECT pg_stat_force_next_flush()')
        c.execute('ANALYZE operations')
        prepared=collect(c)
        env=environment(c)
    admin.execute(sql.SQL('ALTER DATABASE {} ALLOW_CONNECTIONS false').format(sql.Identifier(db)))
    return initial,retained,prepared,expected,env

def benchmark(c, point_key, repeats):
    queries={
      'point':f'SELECT amount,payload FROM operations WHERE sort_key={point_key}',
      'range':'SELECT sum(amount),sum(octet_length(payload)) FROM operations WHERE sort_key BETWEEN 100000000 AND 120000000',
      'scan':'SELECT sum(amount),sum(octet_length(payload)) FROM operations'}
    result={}
    for name,q in queries.items():
        for _ in range(3):c.execute(q).fetchall()
        plans=[]
        for _ in range(repeats):
            plan=c.execute('EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+q).fetchone()['QUERY PLAN'][0]
            plans.append(plan)
        times=[p['Execution Time'] for p in plans]
        result[name]={'sql':q,'times_ms':times,'median_ms':statistics.median(times),
                      'min_ms':min(times),'max_ms':max(times),'plans':plans}
    return result

def flat_metrics(out, target):
    rows=[]
    for r in out['runs']:
        for phase in ['before','after','reuse']:
            m=r[phase]
            row={'round':r['round'],'method':r['method'],'phase':phase,
                 **m['sizes'],**{'heap_'+k:v for k,v in m['heap'].items()}}
            for idx,stats in m['indexes'].items():
                row.update({idx+'_'+k:v for k,v in stats.items()})
            rows.append(row)
    # Keep short demonstration runs separate from the main experiment's CSV.
    f=(ROOT/'результаты'/'metrics.csv' if target.name == 'experiment.json'
       else target.with_name(target.stem + '.metrics.csv'))
    with f.open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    return f

def show_graphs(out, source=None, saved=False):
    """Show measured medians from this run without changing its data."""
    methods=[('control','Без обслуживания'),('vacuum','VACUUM'),
             ('reindex','REINDEX'),('full','VACUUM FULL')]
    runs=out.get('runs', [])
    if not runs:
        raise ValueError('В файле нет завершённых результатов эксперимента')
    params=out.get('parameters', {})
    rounds=len({r['round'] for r in runs})
    print('\nРЕЗУЛЬТАТЫ ЭКСПЕРИМЕНТА')
    if source is not None:
        print(f'Источник: {source}')
        if saved and source.name == 'experiment.json':
            print('Показаны сохранённые результаты основной серии из курсовой.')
        elif not saved:
            print('Показаны результаты только что выполненного эксперимента.')
        else:
            print('Показаны сохранённые результаты выбранного файла.')
    print(f"Исходных строк: {params.get('rows', 'не указано')}; "
          f"повторов: {rounds}. Для нескольких повторов показана медиана.")

    def chart(title, units, measure, decimals=2):
        values=[]
        for method,label in methods:
            group=[measure(r) for r in runs if r['method']==method]
            if group:
                values.append((label,statistics.median(group)))
        if not values:
            return
        limit=max(value for _,value in values)
        print('\n'+title+' ('+units+')')
        for label,value in values:
            length=round(30*value/limit) if limit else 0
            if value>0 and length==0:
                length=1
            print(f"  {label:<18} | {'█'*length:<30} {value:8.{decimals}f}")
        print('  Чем длиннее полоса, тем больше значение в этом графике.')

    chart('Размер таблицы после обслуживания', 'МиБ',
          lambda r:r['after']['sizes']['heap_bytes']/2**20)
    chart('Размер двух индексов после обслуживания', 'МиБ',
          lambda r:r['after']['sizes']['indexes_bytes']/2**20)
    chart('Свободное место в таблице после обслуживания', '%',
          lambda r:r['after']['heap']['free_percent'])
    chart('Плотность листовых страниц вторичного индекса', '%',
          lambda r:r['after']['indexes']['operations_sort_idx']['avg_leaf_density'])
    chart('Время диапазонного запроса — медиана измерений', 'мс',
          lambda r:r['benchmark']['range']['median_ms'], decimals=3)
    print('\nРазмеры указаны до повторной вставки. Время относится к указанной серии.')

def experiment(args):
    start();out={'parameters':vars(args),'runs':[],'sources':[]}
    target=ROOT/'результаты'/args.output
    methods=['control','vacuum','reindex','full']
    with connect() as admin:
        for rnd in range(1,args.rounds+1):
            source=f'bloat_source_{rnd}_{int(time.time())}'
            seed=777+rnd
            print(f'round {rnd}: prepare {args.rows} rows',flush=True)
            initial,retained,prepared,expected,env=create_source(admin,source,args.rows,seed)
            out['sources'].append({'round':rnd,'seed':seed,'initial':initial,
                                  'retained_snapshot':retained,'prepared':prepared,
                                  'signature':expected,'environment':env})
            # Rotate order to reduce association with thermal/cache drift.
            order=methods[rnd-1:]+methods[:rnd-1]
            ref=None
            for method in order:
                db=f'bloat_branch_{rnd}_{method}_{int(time.time())}'
                admin.execute(sql.SQL('CREATE DATABASE {} TEMPLATE {} STRATEGY FILE_COPY').format(
                    sql.Identifier(db),sql.Identifier(source)))
                try:
                    with connect(db) as c:
                        before=collect(c)
                        physical={'sizes':before['sizes'],'heap':before['heap'],'indexes':before['indexes']}
                        if ref is None:ref=physical
                        if physical!=ref:raise AssertionError('Physical baseline differs between clones')
                        wal0=c.execute('SELECT pg_current_wal_insert_lsn() AS lsn').fetchone()['lsn']
                        t=time.perf_counter()
                        command={'control':None,'vacuum':'VACUUM (INDEX_CLEANUP ON) operations',
                                 'reindex':'REINDEX TABLE CONCURRENTLY operations',
                                 'full':'VACUUM FULL operations'}[method]
                        if command:c.execute(command)
                        maintenance_ms=(time.perf_counter()-t)*1000
                        wal_bytes=c.execute('SELECT pg_wal_lsn_diff(pg_current_wal_insert_lsn(),%s)::bigint AS n',
                                            (wal0,)).fetchone()['n']
                        c.execute('ANALYZE operations')
                        after=collect(c)
                        last_id=args.rows-1
                        while last_id%10<6:last_id-=1
                        point_key=(last_id*130363+2*15485863+seed)%1000000007
                        bench=benchmark(c,point_key,args.repeats)
                        actual=signature(c)
                        if actual!=expected:raise AssertionError('Logical data changed during maintenance')
                        exact=verify_exact(c,args.rows,seed)
                        if not exact:raise AssertionError('Full row comparison failed')
                        c.execute('''INSERT INTO operations SELECT g,
                          (g::bigint*104729+%s)::bigint %% 1000000007,(g %% 10000)::int,
                          repeat(md5(g::text),4) FROM generate_series(%s::bigint,%s::bigint) g''',
                                  (seed,args.rows+1,args.rows+args.rows//10))
                        reuse=collect(c)
                        record={'round':rnd,'method':method,'command':command,
                                'maintenance_ms':maintenance_ms,'wal_bytes':wal_bytes,
                                'before':before,'after':after,'reuse':reuse,
                                'benchmark':bench,'signature':actual,'signature_ok':True,
                                'exact_data_equal':exact,
                                'clone_baseline_equal':True}
                        out['runs'].append(record);save(target,out)
                        print(f"  {method}: heap={after['sizes']['heap_bytes']} indexes={after['sizes']['indexes_bytes']} maintenance={maintenance_ms:.1f}ms",flush=True)
                finally:
                    admin.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(db)))
            admin.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(source)))
    csv_path=flat_metrics(out,target);save(target,out)
    print('completed:',target,flush=True)
    print('CSV:',csv_path,flush=True)
    show_graphs(out, source=target)

def monitor(args):
    with connect(args.database) as c:save(Path(args.output),collect(c))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='action',required=True)
    sub.add_parser('start');sub.add_parser('stop')
    run=sub.add_parser('run');run.add_argument('--rows',type=int,default=300000)
    run.add_argument('--rounds',type=int,default=3);run.add_argument('--repeats',type=int,default=10)
    run.add_argument('--output',default='experiment.json')
    graph=sub.add_parser('graphs', help='Показать графики из сохранённого JSON')
    graph.add_argument('--input',default='experiment.json',help='Имя файла в папке результаты или полный путь')
    mon=sub.add_parser('monitor');mon.add_argument('--database',required=True)
    mon.add_argument('--output',required=True)
    args=p.parse_args()
    if args.action=='start':start()
    elif args.action=='stop':stop()
    elif args.action=='run':experiment(args)
    elif args.action=='graphs':
        path=Path(args.input)
        if not path.is_absolute():path=ROOT/'результаты'/path
        try:
            show_graphs(json.loads(path.read_text()), source=path, saved=True)
        except (OSError,ValueError,KeyError) as exc:
            p.exit(1, f'Не удалось показать графики из {path}: {exc}\n')
    else:monitor(args)

if __name__=='__main__':main()
