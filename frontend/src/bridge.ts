export type Theme = 'inherit' | 'light' | 'dark';
export type Tone = 'H' | 'L';
export type Position = number | string;

export type Config = {
  schema_version: number;
  pitch_accent: { enabled: boolean };
  appearance: { theme: Theme };
  dictionaries: { check_for_updates: boolean; data_dir: string | null };
  display: {
    high_tone_color: string;
    low_tone_color: string;
    outline_width: number;
    corner_radius: number;
    padding: number;
    font_scale: number;
  };
};
export type Entry = { term: string; reading: string; positions: Position[] };
export type Contour = { tones: Tone[]; following_tone: Tone | null };
export type EntryView = { entry: Entry; morae: string[]; contours: Contour[] };
export type EntryPage = {
  entries: EntryView[]; total: number; matched: number; page: number; page_size: number;
};
export type Initial = {
  config: Config; defaults: Config; dark: boolean;
  version: string; directory: string;
};
export type Diagnostic = {
  message: string; kind: string; dictionary_kind?: string;
};
export type Variant = {
  source: string; revision: string; contour: Contour | null; diagnostic: Diagnostic | null;
};
export type Reading = {
  term: string | null; reading: string | null; display_reading: string | null;
  status: string; selected: number | null; diagnostic: Diagnostic | null;
  morae: string[]; variants: Variant[];
};
export type Analysis = {
  status: string; readings: Reading[]; diagnostic: Diagnostic | null; reason: string | null;
  candidates: { reading: string; decision: string }[];
};
export type Source = {
  id: string; title: string; channel: string; capabilities: string[];
  origin: string | null; license: string | null; attribution: string | null;
  format: number | 'user' | 'jmdict'; state: string; revision: string | null;
  issue: string | null;
  archive: { sha256: string; size: number } | null;
};
export type Sources = { sources: Source[]; priority: string[] };
export type Update = {
  source_id: string; status: 'available' | 'current' | 'unsupported' | 'unknown';
  external_revision: string | null; error: Diagnostic | null;
};
export type Phase = 'download' | 'validate' | 'import' | 'verify' | 'rebuild';
export type Unit = 'bytes' | 'banks' | 'records';
export type Progress = {
  id: number; phase: Phase; completed: number; total: number | null; unit: Unit;
};

type NoArgs = Record<string, never>;
type Contract = {
  initialize: [NoArgs, Initial];
  saveConfig: [{ config: Config }, Config];
  segment: [{ reading: string }, { morae: string[] }];
  claimCheck: [NoArgs, boolean];
  close: [NoArgs, null];
  openDirectory: [NoArgs, null];
  cancel: [{ id: number }, null];
  importDecision: [{ confirmed: boolean }, null];
  import: [{ id?: string }, object | null];
  sources: [NoArgs, Sources];
  entries: [{ query: string; page: number; refresh: boolean }, EntryPage];
  entry: [{ entry: Entry }, EntryView];
  personalExample: [NoArgs, EntryView | null];
  existing: [{ term: string; reading: string }, EntryView | null];
  saveEntry: [{ entry: Entry; previous: Entry | null }, EntryView];
  removeEntry: [{ entry: Entry }, null];
  analyze: [{ query: string }, Analysis];
  priority: [{ order: string[] }, string[]];
  check: [{ id?: string }, Update[]];
  install: [{ id: string }, object];
  verify: [{ id: string }, object];
  rebuild: [{ id: string }, object];
  removeSource: [{ id: string }, object];
  update: [{ id: string; replace: boolean }, { check: Update; result: object | null }];
};
type Reply = { ok: true; value: unknown } | { ok: false; error: Diagnostic };
type Request = { id: number; action: keyof Contract; args: object };
type Transport = (request: Request, receive: (reply: Reply | null) => void) => void;
type Host = Window & {
  pycmd?: (command: string, receive: (reply: Reply | null) => void) => void;
  ankiToolkitTransport?: Transport;
};
const host = window as Host;

export class BridgeError extends Error {
  constructor(public diagnostic: Diagnostic) { super(diagnostic.message); }
}

let sequence = 0;
const pending = new Map<number, (reply: Reply) => void>();
window.addEventListener('anki-toolkit:reply', (event) => {
  const reply = (event as CustomEvent<Reply & { id: number }>).detail;
  pending.get(reply.id)?.(reply);
});

export async function connect() {
  const native = document.querySelector('meta[name="anki-toolkit-host"]');
  if (!native && host.ankiToolkitTransport) return;
  const deadline = performance.now() + 5000;
  while (native && !host.pycmd && performance.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  if (!native || !host.pycmd) throw new Error('Не удалось подключиться к Anki.');
}

export function start<K extends keyof Contract>(action: K, args: Contract[K][0]) {
  const id = ++sequence;
  const result = new Promise<Contract[K][1]>((resolve, reject) => {
    const receive = (reply: Reply | null) => {
      if (!reply || !pending.delete(id)) return;
      clearTimeout(timer);
      if (reply.ok) resolve(reply.value as Contract[K][1]);
      else reject(new BridgeError(reply.error));
    };
    const timer = setTimeout(() => receive({
      ok: false, error: { kind: 'timeout', message: 'Время ожидания операции истекло.' },
    }), 10 * 60 * 1000);
    pending.set(id, receive);
    const request = { id, action, args };
    if (host.pycmd) host.pycmd('anki-toolkit:' + JSON.stringify(request), receive);
    else if (host.ankiToolkitTransport) host.ankiToolkitTransport(request, receive);
    else receive({ ok: false, error: { kind: 'host_missing', message: 'Нет связи с Anki.' } });
  });
  return { id, result };
}

export function call<K extends keyof Contract>(action: K, args: Contract[K][0]) {
  return start(action, args).result;
}

export function message(error: unknown): string {
  return error instanceof Error ? error.message : 'Не удалось выполнить операцию.';
}
