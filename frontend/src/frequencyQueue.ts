import { MAX_COMMAND, call, requestFits, start, type Batch, type Conflict } from './bridge';
import { t } from './lib/i18n';
import type { Case, Draft, Option, Queue } from './resolution';

type Choice = Conflict['choices'][number];

function categories(): Record<Conflict['category'], string> {
  return {
    ambiguous: t('reviewAmbiguous'),
    preliminary: t('reviewPreliminary'),
    missing: t('reviewMissing'),
    protected: t('reviewProtected'),
  };
}

function categoryReason(row: Conflict): string {
  if (row.category !== 'missing') return categories()[row.category];
  const reasons: Record<string, string> = {
    unavailable: t('freqMissing'),
    incomplete: t('freqIncomplete'),
    unconfirmed: t('freqUnconfirmed'),
    not_listed: t('freqNotListed'),
    insufficient: t('freqInsufficient'),
  };
  return reasons[row.status] ?? t('freqUnresolved');
}

function contextLabel(row: Conflict): string {
  if (!row.context) return t('reviewNoField');
  return row.detail || t('reviewEmptyField');
}

function choiceTitle(item: Choice, source: string): string {
  if (!item.identity) return source;
  return [item.identity.reading, item.identity.lemma].filter(Boolean).join(' · ');
}

function choiceInfo(identity: Choice['identity']): string {
  if (!identity) return '';
  const unit = t(identity.unit === 'expression' ? 'exprUnit' : 'wordUnit');
  const personal = identity.origin === 'user' ? t('personal') : null;
  return [identity.pos, identity.sublemma, unit, personal].filter(Boolean).join(' · ');
}

function choiceValue(item: Choice): string {
  if (item.score != null) return String(item.score);
  if (item.preliminary != null) return String(item.preliminary);
  return t('reviewMissing');
}

function choiceOption(row: Conflict, item: Choice, jmdict: boolean): Option {
  const manual = item.score == null && item.preliminary == null;
  const caption = manual ? t('reviewManual') : undefined;
  return {
    id: item.id,
    title: choiceTitle(item, row.source),
    description: item.meanings.join(' / ') || (jmdict ? t('reviewNoMeaning') : ''),
    caption: item.preliminary != null ? t('reviewEstimate') : caption,
    invalid: t('reviewInvalid'),
    info: choiceInfo(item.identity),
    value: choiceValue(item),
    tone: item.score != null ? 'success' : 'muted',
    input: manual ? t('freqRange') : undefined,
  };
}

function manualValid(item: Choice, input: string): boolean {
  if (item.score != null || item.preliminary != null) return true;
  return /^\d{1,3}$/.test(input) && Number(input) <= 100;
}

function nonManualAction(row: Conflict, item: Choice): 'accept' | 'select' | 'confirm' {
  if (item.preliminary != null) return 'accept';
  return row.category === 'ambiguous' ? 'select' : 'confirm';
}

function preview(row: Conflict, value: number, tag: boolean): string {
  const targets = row.fields.map(f => {
    const before = f.filled ? f.value : '';
    const action = f.value === String(value) ? '= ' + value : before + ' → ' + value;
    return t('reviewTarget') + ' ' + f.name + ' ' + action.trim();
  });
  if (row.prefix) {
    const before = row.tags.join(', ');
    const operation = before ? before + ' → ' : '+ ';
    const action = tag ? operation + row.prefix + '::' + value : '= ' + before;
    targets.push(t('tag') + ' ' + action);
  }
  return targets.join(' · ');
}

function fillDraft(
  draft: Draft,
  row: Conflict,
  item: Choice,
  replace: boolean,
  values: Conflict['fields'],
): Draft {
  const value = item.score ?? item.preliminary ?? Number(draft.input);
  const manual = item.score == null && item.preliminary == null;
  const prefix = row.prefix;
  const tag = Boolean(prefix) && (row.tags.length !== 1 || Number(row.tags[0].split('::').at(-1)) !== value);
  draft.preview = preview(row, value, tag);
  draft.change = tag || row.fields.some(f => f.value !== String(value));
  draft.replacements = values.filter(f => f.value !== String(value)).length + Number(Boolean(tag && row.tags.length));
  draft.protected = draft.replacements > 0 && !row.overwrite;
  if (draft.protected && !replace) return draft;
  if (manual) {
    draft.decision = { id: row.id, option: item.id, replace: draft.protected && replace, action: 'manual', value };
  } else {
    draft.decision = {
      id: row.id,
      option: item.id,
      replace: draft.protected && replace,
      action: nonManualAction(row, item),
    };
  }
  return draft;
}

function conflict(row: Conflict, jmdict: boolean): Case {
  const values = row.fields.filter(f => f.filled);
  return {
    id: row.id,
    title: row.source,
    reason: categoryReason(row),
    context: contextLabel(row),
    contextField: row.context ?? undefined,
    detail: row.model + ' · ' + row.id,
    keep: Boolean(values.length || row.tags.length),
    current: [...values.map(f => t('reviewTarget') + ' ' + f.name + ' · ' + f.value), ...row.tags.map(tag => t('tag') + ' · ' + tag)].join(' · '),
    options: row.choices.map(item => choiceOption(row, item, jmdict)),
    choose(option, input, replace) {
      const draft: Draft = {
        option,
        input,
        replace,
        preview: '',
        replacements: 0,
        protected: false,
        change: false,
      };
      const item = row.choices.find(c => c.id === option);
      if (!item) return draft;
      if (!manualValid(item, input)) return draft;
      return fillDraft(draft, row, item, replace, values);
    },
  };
}

export function frequencyQueue(plan: Batch, update: (result: Batch) => void): Queue {
  const id = plan.id;
  let task = 0;
  return {
    get task() { return task; },
    session: id,
    title: t('freqTitle'),
    total: plan.counts.review ?? 0,
    filters: categories(),
    limit: t('reviewLimit', { limit: MAX_COMMAND }),
    async load(after, category) {
      const request = start('reviewPage', { id, after, category });
      task = request.id;
      const result = await request.result;
      update(result.summary);
      return {
        cases: result.cases.map(row => conflict(row, result.jmdict)),
        hint: result.jmdict ? undefined : t('reviewDictionary'),
        matched: result.matched,
        pages: Math.ceil(result.matched / 8),
        next: result.next, stale: result.stale,
      };
    },
    async apply(actions) {
      const request = start('reviewApply', { id, actions, confirmed: true });
      task = request.id;
      const result = await request.result;
      update(result.summary);
      return result;
    },
    async edit(note) { await call('reviewEdit', { id, note }); },
    cancel() { void call('cancel', { id: task }); },
    fits(actions) { return requestFits('reviewApply', { id, actions, confirmed: true }); },
  };
}
