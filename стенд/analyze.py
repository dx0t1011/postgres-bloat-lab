import csv, json, statistics
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from lab import ROOT, save

LABELS={'control':'Контроль','vacuum':'VACUUM','reindex':'REINDEX\nCONCURRENTLY','full':'VACUUM FULL'}
COLORS=['#777777','#2a6f97','#c07a22','#39785a']

def main():
    d=json.loads((ROOT/'результаты/experiment.json').read_text())
    a=json.loads((ROOT/'результаты/autovacuum.json').read_text())
    figdir=ROOT/'результаты/рисунки';figdir.mkdir(exist_ok=True)
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.spines.top':False,
                         'axes.spines.right':False,'savefig.dpi':220})
    groups={k:[r for r in d['runs'] if r['method']==k] for k in LABELS}
    agg={}
    for k,rs in groups.items():
        base=rs[0]
        agg[k]={'heap_mib':base['after']['sizes']['heap_bytes']/2**20,
          'index_mib':base['after']['sizes']['indexes_bytes']/2**20,
          'total_mib':base['after']['sizes']['total_bytes']/2**20,
          'maintenance_ms':statistics.median(r['maintenance_ms'] for r in rs),
          'wal_mib':statistics.median(r['wal_bytes'] for r in rs)/2**20,
          'dead_pct':base['after']['heap']['dead_tuple_percent'],
          'free_pct':base['after']['heap']['free_percent'],
          'density':base['after']['indexes']['operations_sort_idx']['avg_leaf_density'],
          'fragmentation':base['after']['indexes']['operations_sort_idx']['leaf_fragmentation'],
          'reuse_heap_delta_mib':(base['reuse']['sizes']['heap_bytes']-base['after']['sizes']['heap_bytes'])/2**20,
          'queries':{}}
        for q in ['point','range','scan']:
            med=[r['benchmark'][q]['median_ms'] for r in rs]
            times=[t for r in rs for t in r['benchmark'][q]['times_ms']]
            plans=[p for r in rs for p in r['benchmark'][q]['plans']]
            agg[k]['queries'][q]={'median_of_medians_ms':statistics.median(med),
              'round_medians_ms':med,'min_ms':min(times),'max_ms':max(times),
              'buffers':statistics.median(p['Plan'].get('Shared Hit Blocks',0)+p['Plan'].get('Shared Read Blocks',0) for p in plans)}
    save(ROOT/'результаты/summary.json',agg)
    def finish(fig,name):
        fig.tight_layout();fig.savefig(figdir/(name+'.png'));fig.savefig(figdir/(name+'.pdf'));plt.close(fig)
    xs=np.arange(4);labs=list(LABELS.values())
    fig,ax=plt.subplots(figsize=(7.2,3.6))
    ax.bar(xs,[agg[k]['heap_mib'] for k in LABELS],color='#658ca3',label='Основной файл таблицы')
    ax.bar(xs,[agg[k]['index_mib'] for k in LABELS],bottom=[agg[k]['heap_mib'] for k in LABELS],color='#b7c8d2',label='Два индекса')
    ax.set_xticks(xs,labs);ax.set_ylabel('Размер, МиБ');ax.legend(fontsize=9)
    finish(fig,'01-size')
    fig,ax=plt.subplots(figsize=(7.2,3.6))
    ax.bar(xs,[agg[k]['dead_pct'] for k in LABELS],color='#a56855',label='Мёртвые версии')
    ax.bar(xs,[agg[k]['free_pct'] for k in LABELS],bottom=[agg[k]['dead_pct'] for k in LABELS],color='#7da18c',label='Свободное место')
    ax.set_xticks(xs,labs);ax.set_ylabel('Доля основного файла, %');ax.set_ylim(0,100);ax.legend(fontsize=9)
    finish(fig,'02-space')
    fig,axes=plt.subplots(1,2,figsize=(7.2,3.6))
    for ax,key,label in zip(axes,['density','fragmentation'],['Средняя плотность листьев, %','Фрагментация листьев, %']):
        vals=[agg[k][key] for k in LABELS];ax.bar(xs,vals,color=COLORS);ax.set_xticks(xs,labs,rotation=20,fontsize=8);ax.set_ylabel(label);ax.set_ylim(0,105)
        for x,v in zip(xs,vals):ax.text(x,v+2,f'{v:.1f}',ha='center',fontsize=8)
    finish(fig,'03-index')
    fig,axes=plt.subplots(1,2,figsize=(7.2,3.8))
    for ax,q,label in zip(axes,['range','scan'],['Диапазонная выборка','Полное сканирование']):
        vals=[agg[k]['queries'][q]['median_of_medians_ms'] for k in LABELS]
        ax.bar(xs,vals,color=COLORS);ax.set_xticks(xs,labs,rotation=20,fontsize=8);ax.set_ylabel('Время, мс');ax.set_title(label,fontsize=10)
    finish(fig,'04-time')
    fig,ax=plt.subplots(figsize=(7.2,3.3))
    for k,color in [('auto_on','#39785a'),('auto_off','#a56855')]:
        ax.plot([c['cycle'] for c in a['cycles']],[c['settled'][k]['table_len']/2**20 for c in a['cycles']],marker='o',color=color,label='Автоочистка '+('включена' if k=='auto_on' else 'отключена'))
    ax.set_xticks([1,2,3]);ax.set_xlabel('Цикл обновления');ax.set_ylabel('Размер основного файла, МиБ');ax.legend(fontsize=9)
    finish(fig,'05-auto')
    fig,ax=plt.subplots(figsize=(7.2,3.3))
    vals=[agg[k]['reuse_heap_delta_mib'] for k in LABELS];ax.bar(xs,vals,color=COLORS);ax.set_xticks(xs,labs);ax.set_ylabel('Прирост heap после 30 000 вставок, МиБ')
    for x,v in zip(xs,vals):ax.text(x,v+0.08,f'{v:.2f}',ha='center',fontsize=9)
    ax.set_ylim(0,max(vals)*1.25)
    finish(fig,'06-reuse')
    print(json.dumps(agg,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
