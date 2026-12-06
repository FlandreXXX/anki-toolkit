import { call, message, type Analysis } from './bridge';

type Submission = {
  query: string;
  revision: number;
  pending: boolean;
  result: Analysis | null;
  error: string;
};

export class AnalysisQuery {
  private submitted = $state.raw<Submission | null>(null);

  constructor(private readonly dictionaryRevision: () => number) {}

  get current() {
    return this.submitted?.revision === this.dictionaryRevision() ? this.submitted : null;
  }

  clear() {
    this.submitted = null;
  }

  refresh(query: string) {
    if (this.submitted?.query === query && !this.current) void this.check(query);
  }

  async check(query: string) {
    const submitted = { query, revision: this.dictionaryRevision(), pending: true, result: null, error: '' };
    this.submitted = submitted;
    try {
      const result = await call('analyze', { query });
      if (this.current === submitted) this.submitted = { ...submitted, pending: false, result };
    } catch (reason) {
      if (this.current === submitted) this.submitted = { ...submitted, pending: false, error: message(reason) };
    }
  }
}
