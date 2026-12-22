import type { Draft } from './resolution';

export const review = $state({ drafts: {} as Record<number,Draft> });
