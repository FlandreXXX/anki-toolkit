import type { Draft } from './resolution';

export const review = $state({ drafts: {} as Record<number,Draft> });

export function discardReviewDrafts(confirm: () => boolean): boolean {
  if (!Object.keys(review.drafts).length) return true;
  if (!confirm()) return false;
  review.drafts = {};
  return true;
}
