<script lang="ts">
  import { t } from '$lib/i18n';
  import { onMount, tick } from 'svelte';
  import {
    AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
    AlertDialogHeader, AlertDialogTitle,
  } from '$lib/components/ui/alert-dialog/index.js';
  import { buttonVariants } from '$lib/components/ui/button/index.js';

  let { title, description, label = t('confirm'), cancel = t('cancel'), onAnswer }: {
    title: string;
    description: string;
    label?: string;
    cancel?: string;
    onAnswer: (confirmed: boolean) => void;
  } = $props();

  let open = $state(true);
  let bodyHeight = $state(0);
  let textHeight = $state(0);
  let scrollable = $derived(textHeight > bodyHeight);

  onMount(() => {
    const previous = document.activeElement;
    return () => {
      void tick().then(() => {
        if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
      });
    };
  });
</script>

<AlertDialog
  bind:open
  onOpenChange={(next) => { if (!next) onAnswer(false); }}
>
  <AlertDialogContent class="max-[480px]:p-4">
    <AlertDialogHeader class="min-h-0 wrap-anywhere">
      <AlertDialogTitle class="max-h-[30dvh] shrink-0 overflow-y-auto focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring" tabindex={0} data-confirm-title>{title}</AlertDialogTitle>
      <div class={['min-h-0 overflow-y-auto overscroll-contain focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring', { 'pr-2': scrollable }]}
        data-confirm-body role="group" aria-label={t('confirmDetails')}
        bind:clientHeight={bodyHeight}>
        <div bind:clientHeight={textHeight}>
          <AlertDialogDescription class="whitespace-pre-line text-[13px]">{description}</AlertDialogDescription>
        </div>
      </div>
      {#if scrollable}<p class="text-meta shrink-0">{t('confirmScroll')}</p>{/if}
    </AlertDialogHeader>
    <AlertDialogFooter class="shrink-0">
      <button class={buttonVariants({ variant: 'outline', size: 'sm' })} data-confirm-cancel onclick={() => onAnswer(false)}>{cancel}</button>
      <button class={buttonVariants({ variant: 'default', size: 'sm' })} data-confirm-confirm onclick={() => onAnswer(true)}>{label}</button>
    </AlertDialogFooter>
  </AlertDialogContent>
</AlertDialog>
