<script lang="ts">
  import { AlertDialog } from 'bits-ui';

  let { title, description, label = 'Подтвердить', onAnswer }: {
    title: string; description: string; label?: string; onAnswer: (confirmed: boolean) => void;
  } = $props();
</script>

<AlertDialog.Root open={true} onOpenChange={(open) => { if (!open) onAnswer(false); }}>
  <AlertDialog.Portal>
    <AlertDialog.Overlay class="dialog-overlay" />
    <AlertDialog.Content class="dialog-content" data-slot="alert-dialog-content">
      <AlertDialog.Title class="dialog-title">{title}</AlertDialog.Title>
      <AlertDialog.Description class="muted">{description}</AlertDialog.Description>
      <div class="actions dialog-actions">
        <AlertDialog.Cancel class="button" onclick={() => onAnswer(false)}>Отмена</AlertDialog.Cancel>
        <button class="button primary" onclick={() => onAnswer(true)}>{label}</button>
      </div>
    </AlertDialog.Content>
  </AlertDialog.Portal>
</AlertDialog.Root>
