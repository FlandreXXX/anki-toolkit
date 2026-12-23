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
  <AlertDialogContent>
    <AlertDialogHeader class="min-h-0 overflow-y-auto wrap-anywhere" tabindex={0}>
      <AlertDialogTitle>{title}</AlertDialogTitle>
      <AlertDialogDescription class="whitespace-pre-line text-[13px]">{description}</AlertDialogDescription>
    </AlertDialogHeader>
    <AlertDialogFooter class="shrink-0">
      <button class={buttonVariants({ variant: 'outline', size: 'sm' })} onclick={() => onAnswer(false)}>{cancel}</button>
      <button class={buttonVariants({ variant: 'default', size: 'sm' })} onclick={() => onAnswer(true)}>{label}</button>
    </AlertDialogFooter>
  </AlertDialogContent>
</AlertDialog>
