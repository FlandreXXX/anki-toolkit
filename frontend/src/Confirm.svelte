<script lang="ts">
  import {
    AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
    AlertDialogHeader, AlertDialogTitle,
  } from '$lib/components/ui/alert-dialog/index.js';
  import { buttonVariants } from '$lib/components/ui/button/index.js';

  let { title, description, label = 'Подтвердить', onAnswer }: {
    title: string;
    description: string;
    label?: string;
    onAnswer: (confirmed: boolean) => void;
  } = $props();

  let open = $state(true);
</script>

<AlertDialog
  bind:open
  onOpenChange={(next) => { if (!next) onAnswer(false); }}
>
  <AlertDialogContent>
    <AlertDialogHeader>
      <AlertDialogTitle>{title}</AlertDialogTitle>
      <AlertDialogDescription class="text-[13px]">{description}</AlertDialogDescription>
    </AlertDialogHeader>
    <AlertDialogFooter>
      <button class={buttonVariants({ variant: 'outline', size: 'sm' })} onclick={() => onAnswer(false)}>Отмена</button>
      <button class={buttonVariants({ variant: 'default', size: 'sm' })} onclick={() => onAnswer(true)}>{label}</button>
    </AlertDialogFooter>
  </AlertDialogContent>
</AlertDialog>
