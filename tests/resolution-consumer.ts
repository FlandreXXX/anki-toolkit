import type { Case, Draft, Option, Queue } from '../frontend/src/resolution';

type TextAction = { id: number; option: string; action: 'choose' };
type TestWindow = Window & {
  loadCount?: number;
  blockFits?: boolean;
  attempt?: boolean;
  edited?: number;
  decisions?: unknown[];
};

const titles = ['color', 'colour'];

function options(): Option[] {
  return titles.map(title => ({ id: title, title, description: '', info: '' }));
}

function textCase(id: number): Case<TextAction> {
  return {
    id,
    title: 'Title ' + id,
    reason: 'Spelling',
    current: '',
    keep: id === 1,
    options: options(),
    choose(option: string) {
      const draft: Draft<TextAction> = {
        option,
        input: '',
        preview: option,
        status: { text: 'Ready', tone: 'success' },
        decision: { id, option, action: 'choose' },
      };
      return draft;
    },
  };
}

function omission(draft: Draft<TextAction>): string | undefined {
  const decision = draft.decision;
  if (typeof decision !== 'object' || decision === null || !('action' in decision)) return;
  const action = decision.action;
  return action === 'skip' || action === 'keep' ? action : undefined;
}

export function textResolutionQueue(): Queue<TextAction> {
  const view = window as TestWindow;
  return {
    session: 'text',
    title: 'Spelling',
    total: 5,
    filters: {},
    cancel() {},
    fits: () => !view.blockFits,
    async edit(id: number) {
      view.edited = id;
    },
    async load() {
      view.loadCount = (view.loadCount ?? 0) + 1;
      return { next: null, stale: [], cases: [1, 2].map(textCase) };
    },
    async apply(actions) {
      if (!view.attempt) {
        view.attempt = true;
        throw new Error('test');
      }
      view.decisions = actions;
      return { state: 'done', finished: { 1: 'written', 2: 'skipped' } };
    },
    confirm(ready) {
      const skipped = ready.filter(draft => omission(draft) === 'skip').length;
      return [
        `Ready to apply: ${ready.length}`,
        `To skip: ${skipped}`,
        `Remaining in queue: ${5 - ready.length}`,
      ];
    },
  };
}
