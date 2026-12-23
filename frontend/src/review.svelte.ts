import type { Draft } from './resolution';
import { t } from './lib/i18n';

export const review = $state({ drafts: {} as Record<number,Draft> });

export function discardReviewDrafts(confirm: () => boolean): boolean {
  if (!Object.keys(review.drafts).length) return true;
  if (!confirm()) return false;
  review.drafts = {};
  return true;
}

export function closeDescription(drafts: boolean, editorDirty: boolean, dirty: boolean): string {
  return t('closeLoss') + '\n• ' + [
    dirty ? t('loseChanges') : '',
    editorDirty ? t('loseEntry') : '',
    drafts ? t('reviewLose') : '',
  ].filter(Boolean).join('\n• ');
}
