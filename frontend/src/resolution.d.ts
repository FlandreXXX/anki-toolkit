export type Decision = { id: number; action: 'skip' | 'keep' } | {
  id: number; action: 'select' | 'manual' | 'accept' | 'confirm';
  option: string; replace: boolean; value?: number;
};
export type Draft = {
  option: string; input: string; replace: boolean;
  preview: string; replacements: number; protected: boolean; change: boolean;
  decision?: Decision;
};
export type Option = {
  id: string; title: string; description: string; info: string; value: string;
  caption?: string; invalid?: string; tone?: 'success' | 'muted'; disabled?: boolean; input?: string;
};
export type Case = {
  id: number; title: string; context: string; contextField?: string; detail: string; reason: string;
  options: Option[]; current: string; keep: boolean;
  choose: (option: string, input: string, replace: boolean) => Draft;
};
export type Queue = {
  session: string; task?:number; title: string; total: number; filters: Record<string,string>;
  load: (after: number, filter: string) => Promise<{cases: Case[]; hint?: string; matched?: number; pages?: number; next: number | null; stale: number[]}>;
  apply: (actions: Decision[]) => Promise<{finished: Record<string,string>; state:string}>;
  limit?: string;
  fits: (actions: Decision[]) => boolean;
  edit?: (id: number) => Promise<void>;
  cancel: () => void;
};
