import { call, start, type Batch, type Conflict } from './bridge';
import { t } from './lib/i18n';
import type { Case, Draft, Queue } from './resolution';

function categories() {
  return {ambiguous:t('reviewAmbiguous'), preliminary:t('reviewPreliminary'),
    missing:t('reviewMissing'), protected:t('reviewProtected')};
}

function conflict(row: Conflict): Case {
  const values = row.fields.filter(f => !/^(?:\s|&nbsp;|<br\s*\/?>|<\/?(?:div|p)>)*$/i.test(f.value));
  const keep = !!(values.length || row.tags.length);
  const reason = row.category === 'missing' ? ({
    unavailable:t('freqMissing'), incomplete:t('freqIncomplete'), unconfirmed:t('freqUnconfirmed'),
    not_listed:t('freqNotListed'), insufficient:t('freqInsufficient')
  } as Record<string,string>)[row.status] ?? t('freqUnresolved') : categories()[row.category];
  return {
    id:row.id, title:row.source, reason,
    context:row.context ? row.context + ' · ' + (row.detail || t('reviewEmptyField')) : t('reviewNoField'),
    detail:row.model + ' · ' + row.id, keep,
    current:[...row.fields.map(f => f.name + ' · ' + (f.value || '—')), ...row.tags].join(' · '),
    options:row.choices.map(({id,identity:i,meanings,score,preliminary}) => ({
      id, title:i ? [i.reading, i.lemma].filter(Boolean).join(' · ') : row.source,
      description:meanings.join(' / '),
      info:i ? [i.pos,i.sublemma,t(i.unit==='expression'?'exprUnit':'wordUnit'),
        i.origin==='user'?t('personal'):null].filter(Boolean).join(' · ') : '',
      value:score != null ? String(score) : preliminary != null ? t('reviewEstimate',{value:preliminary}) : t('reviewMissing'),
      tone:score != null ? 'success':'muted',
      input:score == null && preliminary == null ? t('freqRange') : undefined
    })),
    choose(option,input,replace) {
      const draft: Draft = {option,input,replace,preview:'',replacements:0,protected:false,change:false};
      const item = row.choices.find(c => c.id===option);
      if (!item) return draft;
      const manual = item.score == null && item.preliminary == null;
      if (manual && (!/^[0-9]{1,3}$/.test(input) || Number(input)>100)) return draft;
      const value = item.score ?? item.preliminary ?? Number(input);
      const tag = row.prefix && (row.tags.length!==1 || Number(row.tags[0].split('::').at(-1))!==value);
      const targets = row.fields.filter(f => f.value!==String(value)).map(f => f.name+' → '+value);
      if (tag) targets.push(row.prefix+'::'+value);
      draft.preview = targets.join(' · ') || t('reviewKeep');
      draft.change = targets.length>0;
      draft.replacements = values.filter(f => f.value!==String(value)).length + Number(!!tag && !!row.tags.length);
      draft.protected = draft.replacements>0 && !row.overwrite;
      if (!draft.protected || replace) draft.decision = {
        id:row.id, option, replace:draft.protected && replace,
        action:manual?'manual':item.preliminary!=null?'accept':row.category==='ambiguous'?'select':'confirm',
        ...(manual ? {value} : {})
      };
      return draft;
    }
  };
}

export function frequencyQueue(plan:Batch, update:(result:Batch)=>void): Queue {
  const id = plan.id;
  let task = 0;
  return {
    get task() { return task; },
    session:id, title:t('freqTitle'), total:plan.counts.review ?? 0, filters:categories(),
    async load(after,category) {
      const request = start('reviewPage',{id,after,category});
      task = request.id;
      const result = await request.result;
      update(result.summary);
      return {cases:result.cases.map(conflict),next:result.next,stale:result.stale};
    },
    async apply(actions) {
      const request = start('reviewApply',{id,actions,confirmed:true});
      task = request.id;
      const result = await request.result;
      update(result.summary);
      return result;
    },
    async edit(note) { await call('reviewEdit',{id,note}); },
    cancel() { void call('cancel',{id:task}); }
  };
}
