import { discardReviewDrafts } from './review.svelte';
import { t } from './lib/i18n';
import type { FrequencyAction } from './frequencyQueue';
import type { Decision } from './resolution';
export type Theme = 'inherit' | 'light' | 'dark';
export type Tone = 'H' | 'L';
export type Position = number | string;

export type NoteType = { model: string; name: string; schema: string; fields: string[] };
export type Deck = { id: string; name: string };
export type Collection = { collection: string; decks: (Deck & { models: string[] })[]; types: NoteType[] };
export type Rule = Omit<NoteType, 'fields'> & { collection: string; source: string; deck?: string | null; reading?: string | null; pos?: string | null; targets: string[]; prefix: string | null };
export type Identity = { unit: 'word' | 'expression'; origin: string; lemma: string; reading: string | null; pos: string | null; sublemma: string | null };
export type Frequency = {
  status: string; normalized: string; unit: string; score: number | null; preliminary: number | null;
  identity: Identity | null; candidates: Identity[]; profile: { version: string }; reference: string;
  evidence: { source: string; status: string; count: number | null; tokens: number | null }[];
  revisions: Record<string, [string,string]>;
};
export type Band = { hz: number; db: number; q: number };
export type Compressor = { threshold: number; ratio: number; attack_ms: number; release_ms: number; knee: number; makeup: number };
export type Profile = {
  model: string | null; style_id: number | null;
  speed: number; tempo: number; pitch: number; expression: number; volume: number;
  before: number; after: number; source_rate: number; source_channels: number;
  normalize: boolean; lufs: number; peak_dbtp: number; eq: Band[]; compressor: Compressor | null;
  format: 'wav' | 'mp3'; rate: number; channels: number; kbps: number;
};
export type Voice = {
  uuid: string; name: string; version: string; architecture: string; license: string | null;
  source_url?: string | null;
  loaded: boolean; update_available: boolean; latest_version: string | null;
  speakers: { uuid: string; name: string; languages: string[] | null;
    styles: { id: number; name: string; type?: string }[] }[];
};
export type Track = { media: string; rate: number; channels: number; seconds: number;
  lufs: number; peak_dbtp: number; envelope: [number, number][] };
export type Engine = { state: 'missing' | 'ready' | 'starting' | 'stopped' | 'external' | 'unresponsive';
  version?: string; device?: string; endpoint?: string; executable?: string;
  devices?: Record<string,boolean>; installation?: string; restart_required?: boolean };
export type AudioResult = {
  engine?: Engine; missing?: string[]; models?: Voice[]; model?: Voice;
  hub?: { uuid: string; name: string; version: string; license_type: string; license_text: string | null;
    license_url?: string | null; source: string; fingerprint: string };
  details?: { executable?: string; version?: string };
  cache?: { entries: number; bytes: number; sources: number; source_bytes: number; limit: number; removed: number };
  source?: Track; output?: Track;
};
export type AudioAction = 'support' | 'status' | 'start' | 'stop' | 'restart' | 'install' | 'update-engine'
  | 'discover' | 'verify' | 'list' | 'hub' | 'add' | 'check' | 'load' | 'unload' | 'update'
  | 'delete' | 'stats' | 'prune' | 'clear' | 'preview';
export type Config = {
  frequency: { rules: Rule[]; overwrite: boolean };
  schema_version: number;
  pitch_accent: { enabled: boolean };
  appearance: { theme: Theme };
  audio: {
    enabled: boolean;
    profiles: Record<string, Profile> | null;
    word_profile: string | null;
    sentence_profile: string | null;
    cache_mib: number;
    endpoint: string | null;
    executable: string | null;
    port: number;
    device: 'cpu' | 'gpu';
    threads: number;
    timeout: number;
  };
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
export type Entry = { term: string; reading: string; positions: Position[]; frequency?: number | null; unit?: string; pos?: string | null; sublemma?: string | null };
export type Contour = { tones: Tone[]; following_tone: Tone | null };
export type EntryView = { entry: Entry; morae: string[]; contours: Contour[] };
export type EntryPage = {
  entries: EntryView[]; total: number; matched: number; page: number; page_size: number;
};
export type Initial = {
  config: Config; defaults: Config; dark: boolean; profile: Profile;
  version: string; directory: string;
};
export type Diagnostic = {
  message: string; kind: string; location?: string | null; dictionary_kind?: string;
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
  id: string; title: string; channel: string; capabilities: ('pitch' | 'readings' | 'meanings' | 'frequency')[];
  origin: string | null; license: string | null; attribution: string | null;
  format: 3 | 'user' | 'jmdict' | 'ninjal' | 'tatoeba'; state: string; revision: string | null;
  file?: string | null; edition?: string | null;
  issue: string | null; issueMessage: string | null;
  archive: { sha256: string; size: number } | null;
};
export type Sources = { sources: Source[]; priority: string[] };
export type Update = {
  source_id: string; status: 'available' | 'current' | 'unsupported' | 'unknown';
  external_revision: string | null; error: Diagnostic | null;
};
export type Phase = 'download' | 'validate' | 'import' | 'verify' | 'rebuild' | 'scan' | 'fill';
export type Unit = 'bytes' | 'banks' | 'records' | 'notes';
export type Progress = {
  id: number; phase: Phase; completed: number; total: number | null; unit: Unit;
};

export type BulkAction = 'scan'|'generate'|'preview'|'export';
export type BulkResult = {
  token:string; found:number; unique:number; ready:number; missing:number; skipped:number;
  error: Diagnostic | null;
  generated:number; source:number; hit:number; errors:number; files:number; existing:number;
  copied:number; ambiguous:number; notes:number; changed:number; cancelled:boolean;
};

type NoArgs = Record<string, never>;
export type BatchCountKey =
  | 'total' | 'ready' | 'written' | 'writtenAssignments' | 'assignments' | 'replacements'
  | 'complete' | 'personal' | 'unconfirmed' | 'overlap' | 'unavailable' | 'incomplete' | 'not_listed' | 'unresolved' | 'insufficient'
  | 'same' | 'protected' | 'ambiguous' | 'preliminary' | 'missing' | 'empty' | 'invalid'
  | 'error' | 'stale' | 'review' | 'kept' | 'skipped' | 'unsafe';
export type BatchCounts = Partial<Record<BatchCountKey, number>>;
export type BatchState = 'scanning' | 'scanned' | 'filled' | 'failed' | 'cancelled';
export type Batch = {
  id: string; valid: boolean; state: BatchState; counts: BatchCounts;
};
export type ProjectionData = { source_digest: string; fields: string[]; tags: string[] };
export type BatchRule = Required<Rule>;
export type BatchAnalysisResult = {
  status: string; reason?: string | null; normalized?: string; unit?: string;
  candidates?: Identity[]; identity?: Identity | null; preliminary?: number | null;
  score?: number | null; request?: string; reference?: string; reading?: string | null; pos?: string | null;
};
export type BatchNoteResult = {
  id: number; rule: BatchRule; current: ProjectionData; result: BatchAnalysisResult;
  outcome: string;
};
export type Conflict = {
  id: number; category: 'ambiguous' | 'missing' | 'protected'; status: string;
  reason?: string | null;
  source: string; overwrite: boolean;
  fields: {name: string; value: string; filled: boolean}[]; prefix: string | null; tags: string[];
  choices: {id: string; identity: Identity | null; meanings: string[]; score: number | null; preliminary: number | null}[];
};
export type BatchPage = Batch & {
  revisions: Record<string, [string, string]>;
  generations: Record<string, string>;
  overwrite: boolean;
  rows: BatchNoteResult[];
};
type Contract = {
  audio: [{ operation: AudioAction; value?: string; expected?: string; mode?: 'word' | 'sentence'; text?: string; profile?: Profile; force?: boolean }, AudioResult];
  audioFile: [{ model: boolean }, string];
  copyText: [{ text: string }, null];
  saveText: [{ text: string; name: string }, string | null];
  openUrl: [{ url: string }, null];
  openCache: [NoArgs, null];
  canPreview: [NoArgs, boolean];
  reviewPage: [{id:string; after:number; category:string}, {summary:Batch; cases:Conflict[]; matched:number; jmdict:boolean; stale:number[]; next:number|null}];
  reviewEdit: [{id:string; note:number}, null];
  reviewApply: [{id:string; confirmed:true; actions:Decision<FrequencyAction>[]},
    {summary:Batch; finished:Record<string,string>; state:string}];
  scan: [NoArgs, Batch];
  fill: [{ id: string; confirmed: true }, Batch];
  batchPage: [{ id: string; after?: number; limit?: number }, BatchPage];
  initialize: [NoArgs, Initial];
  bulkAudio: [{operation:BulkAction; deck:string; mode:string; replace:boolean; token:string}, BulkResult];
  noteTypes: [NoArgs, Collection];
  decks: [NoArgs, { decks: Deck[] }];
  morphology: [NoArgs, boolean];
  installMorphology: [NoArgs, null];
  frequency: [{ text: string; unit: string; reading: string | null; pos: string | null; sublemma: string | null; lemma?: string | null; exact_sublemma?: boolean }, Frequency];
  saveConfig: [{ config: Config }, Config];
  segment: [{ reading: string }, { morae: string[] }];
  claimCheck: [NoArgs, boolean];
  close: [NoArgs, null];
  openDirectory: [NoArgs, null];
  cancel: [{ id: number }, null];
  importDecision: [{ id: number; confirmed: boolean; origin: boolean }, null];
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
  install: [{ id: string; replace?: boolean; expected?: string | null }, object];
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
let savedFrequency: string | null = null;
export const MAX_COMMAND = 256_000;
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
  if (!native || !host.pycmd) throw new BridgeError({ kind: 'host_missing', message: t('connectFailed') });
}

export function requestFits(action: string, args: object): boolean {
  const request = { id: Number.MAX_SAFE_INTEGER, action, args };
  return ('anki-toolkit:' + JSON.stringify(request)).length <= MAX_COMMAND;
}

export function start<K extends keyof Contract>(action: K, args: Contract[K][0]) {
  const id = ++sequence;
  const result = new Promise<Contract[K][1]>((resolve, reject) => {
    const receive = (reply: Reply | null) => {
      if (!reply || !pending.delete(id)) return;
      if (reply.ok) {
        if (action === 'initialize') {
          savedFrequency = JSON.stringify((reply.value as Initial).config.frequency);
        } else if (action === 'saveConfig') {
          savedFrequency = JSON.stringify((reply.value as Config).frequency);
        }
        resolve(reply.value as Contract[K][1]);
      } else reject(new BridgeError(reply.error));
    };
    const mutation = ['installMorphology','saveEntry','removeEntry','priority','install','verify','rebuild','removeSource','update','import'].includes(action);
    const frequencyChanged = action === 'saveConfig'
      && (savedFrequency === null || JSON.stringify((args as {config: Config}).config.frequency) !== savedFrequency);
    if ((mutation || frequencyChanged) && !discardReviewDrafts(() => window.confirm(t('reviewDiscard')))) {
      reject(new BridgeError({kind:'cancelled', message:t('cancelled')}));
      return;
    }
    pending.set(id, receive);
    const request = { id, action, args };
    try {
      if (host.pycmd) host.pycmd('anki-toolkit:' + JSON.stringify(request), receive);
      else if (host.ankiToolkitTransport) host.ankiToolkitTransport(request, receive);
      else receive({ ok: false, error: { kind: 'host_missing', message: t('offline') } });
    } catch (reason) {
      pending.delete(id);
      reject(reason);
    }
  });
  return { id, result };
}

export function call<K extends keyof Contract>(action: K, args: Contract[K][0]) {
  return start(action, args).result;
}

export function message(error: unknown): string {
  if (error instanceof BridgeError) return error.message;
  console.error('Ошибка окна конфигурации.', error);
  return t('unexpected');
}
