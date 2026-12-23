export type Decision<Action = unknown> =
  | { id: number; action: 'skip' | 'keep' }
  | Action;
export type DraftStatus = { text: string; tone?: 'success' | 'muted' };
export type DraftToggle = { label: string; checked: boolean };
export type Draft<Action = unknown> = {
  option: string;
  input: string;
  preview?: string;
  status?: DraftStatus;
  toggle?: DraftToggle;
  valid?: boolean;
  data?: unknown;
  decision?: Decision<Action>;
};
export type Option = {
  id: string;
  title: string;
  description?: string;
  info?: string;
  value?: string;
  caption?: string;
  invalid?: string;
  tone?: 'success' | 'muted';
  disabled?: boolean;
  input?: string;
};
export type Case<Action = unknown> = {
  id: number;
  title: string;
  reason: string;
  options: Option[];
  current: string;
  keep: boolean;
  choose: (option: string, input: string, toggle?: boolean) => Draft<Action>;
};
export type Queue<Action = unknown> = {
  session: string;
  task?: number;
  title: string;
  total: number;
  filters: Record<string, string>;
  load: (
    after: number,
    filter: string,
  ) => Promise<{
    cases: Case<Action>[];
    hint?: string;
    matched?: number;
    pages?: number;
    next: number | null;
    stale: number[];
  }>;
  apply(actions: Decision<Action>[]): Promise<{ finished: Record<string, string>; state: string }>;
  limit?: string;
  fits(actions: Decision<Action>[]): boolean;
  confirm(ready: Draft<Action>[]): string[];
  edit?: (id: number) => Promise<void>;
  cancel: () => void;
};
