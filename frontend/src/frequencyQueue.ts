import { MAX_COMMAND, call, requestFits, start, type Batch, type Conflict } from './bridge';
import { t } from './lib/i18n';
import type { Case, Decision, Draft, Option, Queue } from './resolution';

type Choice = Conflict['choices'][number];

export type FrequencyAction =
  | { id: number; option: string; replace: boolean; action: 'select' | 'accept' | 'confirm' }
  | { id: number; option: string; replace: boolean; action: 'manual'; value: number };
type FrequencyData = { change: boolean; replacements: number };

function omission(draft: Draft<FrequencyAction>): 'skip' | 'keep' | undefined {
  const decision = draft.decision;
  if (typeof decision !== 'object' || decision === null || !('action' in decision)) return;
  return decision.action === 'skip' || decision.action === 'keep' ? decision.action : undefined;
}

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
  row: Conflict,
  item: Choice,
  replace: boolean,
  values: Conflict['fields'],
  option: string,
  input: string,
): Draft<FrequencyAction> {
  const value = item.score ?? item.preliminary ?? Number(input);
  const manual = item.score == null && item.preliminary == null;
  const prefix = row.prefix;
  const tag = Boolean(prefix) && (row.tags.length !== 1 || Number(row.tags[0].split('::').at(-1)) !== value);
  const change = tag || row.fields.some(f => f.value !== String(value));
  const replacements = values.filter(f => f.value !== String(value)).length + Number(Boolean(tag && row.tags.length));
  const protectedValue = replacements > 0 && !row.overwrite;
  const toggle = protectedValue ? { label: t('reviewReplace'), checked: replace } : undefined;
  const data: FrequencyData = { change, replacements };
  const previewText = preview(row, value, tag);
  if (protectedValue && !replace) {
    return {
      option,
      input,
      preview: previewText,
      status: { text: t('reviewPending') },
      toggle,
      valid: true,
      data,
    };
  }
  const decision: FrequencyAction = manual
    ? {
        id: row.id,
        option: item.id,
        replace: protectedValue && replace,
        action: 'manual',
        value,
      }
    : {
        id: row.id,
        option: item.id,
        replace: protectedValue && replace,
        action: nonManualAction(row, item),
      };
  return {
    option,
    input,
    preview: previewText,
    status: change
      ? { text: '✓ ' + t('reviewReady'), tone: 'success' }
      : { text: t('reviewKept') },
    toggle,
    valid: true,
    data,
    decision,
  };
}

function conflict(row: Conflict, jmdict: boolean): Case<FrequencyAction> {
  const values = row.fields.filter(f => f.filled);
  return {
    id: row.id,
    title: row.source,
    reason: categoryReason(row),
    keep: Boolean(values.length || row.tags.length),
    current: [...values.map(f => t('reviewTarget') + ' ' + f.name + ' · ' + f.value), ...row.tags.map(tag => t('tag') + ' · ' + tag)].join(' · '),
    options: row.choices.map(item => choiceOption(row, item, jmdict)),
    choose(option, input, replace = false) {
      const item = row.choices.find(c => c.id === option);
      if (!item) return { option, input };
      if (!manualValid(item, input)) return { option, input, valid: false };
      return fillDraft(row, item, replace, values, option, input);
    },
  };
}

export function frequencyQueue(plan: Batch, update: (result: Batch) => void): Queue<FrequencyAction> {
  const id = plan.id;
  const total = plan.counts.review ?? 0;
  let task = 0;
  return {
    get task() { return task; },
    session: id,
    title: t('freqTitle'),
    total,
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
    async apply(actions: Decision<FrequencyAction>[]) {
      const request = start('reviewApply', { id, actions, confirmed: true });
      task = request.id;
      const result = await request.result;
      update(result.summary);
      return result;
    },
    async edit(note) { await call('reviewEdit', { id, note }); },
    cancel() { void call('cancel', { id: task }); },
    fits(actions: Decision<FrequencyAction>[]) { return requestFits('reviewApply', { id, actions, confirmed: true }); },
    confirm(ready) {
      const prepared = ready.filter(draft => !omission(draft));
      const changes = prepared.filter(draft => (draft.data as FrequencyData | undefined)?.change).length;
      const replaced = prepared.filter(draft => ((draft.data as FrequencyData | undefined)?.replacements ?? 0) > 0).length;
      const skipped = ready.filter(draft => omission(draft) === 'skip').length;
      return [
        t('reviewConfirm', { changes, replaced }),
        t('reviewKeepCount', { kept: ready.length - changes - skipped }),
        t('reviewSkipCount', { skipped }),
        t('reviewLeft', { left: total - ready.length }),
      ];
    },
  };
}
