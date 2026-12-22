<script lang="ts">
  import { onMount } from 'svelte';
  import { Button } from '$lib/components/ui/button/index.js';
  import { Input } from '$lib/components/ui/input/index.js';
  import { AlertDialog, AlertDialogContent, AlertDialogTitle, AlertDialogDescription } from '$lib/components/ui/alert-dialog/index.js';
  import { t } from '$lib/i18n';
  import { message } from './bridge';
  import type { Queue, Case, Draft, Decision } from './resolution';

  let { queue, close, drafts = $bindable() }: {
    queue: Queue; close: () => void; drafts: Record<number,Draft>;
  } = $props();
  let cases = $state<Case[]>([]);
  let cursors = $state([0]);
  let next = $state<number|null>(null);
  let filter = $state('');
  let work = $state('');
  let busy = $state(false);
  let confirming = $state(false);
  let error = $state('');
  let notice = $state('');
  let list: HTMLDivElement;
  let alive = true;
  const chosen = $derived(Object.values(drafts));
  const ready = $derived(chosen.filter(d => d.decision));
  const skipped = $derived(ready.filter(d => d.decision?.action==='skip').length);
  const changes = $derived(ready.filter(d => d.change).length);
  const total = $derived(queue.total);

  onMount(() => {
    function progress(event:Event) {
      const {id,completed,total}=(event as CustomEvent).detail;
      if (id===queue.task && total) work=completed+' / '+total;
    }
    function changed(event:Event) {
      const { id } = (event as CustomEvent<{id?:string}>).detail ?? {};
      if (alive && id===queue.session) void load();
    }
    window.addEventListener('anki-toolkit:progress',progress);
    window.addEventListener('anki-toolkit:reviewChanged',changed);
    void load();
    return () => {
      alive=false;
      window.removeEventListener('anki-toolkit:progress',progress);
      window.removeEventListener('anki-toolkit:reviewChanged',changed);
      if (busy) queue.cancel();
    };
  });

  async function load(path=cursors, category=filter) {
    if (busy) return;
    work='';
    busy=true;
    error='';
    const session=queue.session;
    try {
      const result=await queue.load(path[path.length-1],category);
      if (!alive || session!==queue.session) return;
      for (const id of result.stale) delete drafts[id];
      if (result.stale.length) notice=t('reviewStale');
      for (const item of result.cases) {
        const d=drafts[item.id];
        if (d?.option && !item.options.some(o=>o.id===d.option)) {
          delete drafts[item.id];
          notice=t('reviewStale');
        }
      }
      cases=result.cases;
      next=result.next;
      filter=category;
      cursors=path;
      list.scrollTop=0;
      list.focus();
    } catch (reason) { error=message(reason); }
    finally { busy=false; }
  }

  function remember(id:number,draft?:Draft): boolean {
    if (draft) {
      const next={...drafts,[id]:draft};
      const actions=Object.values(next).flatMap(item=>item?.decision ? [item.decision] : []);
      if (!queue.fits(actions)) {
        error=t('reviewTooLarge');
        return false;
      }
    }
    if (draft) drafts[id]=draft;
    else delete drafts[id];
    if (error===t('reviewTooLarge')) error='';
    return true;
  }

  function restoreRadios(target:HTMLInputElement,item:Case,option?:string) {
    target.closest('fieldset')?.querySelectorAll<HTMLInputElement>('input[type="radio"]').forEach((input,index)=>{
      input.checked=item.options[index]?.id===option;
    });
  }

  function omit(id:number,action:'skip'|'keep') {
    remember(id,{option:'',input:'',replace:false,preview:'',replacements:0,
      protected:false,change:false,decision:{id,action}});
  }

  async function save() {
    if (busy || !ready.length) return;
    const actions=ready.map(d=>d.decision as Decision);
    if (!queue.fits(actions)) {
      confirming=false;
      error=t('reviewTooLarge');
      return;
    }
    confirming=false;
    work='';
    busy=true;
    error=notice='';
    const session=queue.session;
    try {
      const result=await queue.apply(actions);
      if (!alive || session!==queue.session) return;
      for (const id of Object.keys(result.finished)) delete drafts[Number(id)];
      const count=(name:string)=>Object.values(result.finished).filter(v=>v===name).length;
      notice=t('reviewResult',{written:count('written'),kept:count('kept'),skipped:count('skipped'),stale:count('stale')});
      if (result.state!=='done') notice+=' · '+t(result.state==='cancelled'?'cancelled':'batchFailed');
      cases=[];
      busy=false;
      await load([0]);
    } catch (reason) { error=message(reason); }
    finally { busy=false; }
  }
</script>

<AlertDialog open onOpenChange={open=>{ if (!open && !busy) close(); }}>
  <AlertDialogContent class="bg-card gap-3 rounded-xl p-4 sm:max-w-3xl" data-resolution>
    <div class="flex flex-wrap items-center justify-between gap-2">
      <AlertDialogTitle>{t('reviewTitle')}</AlertDialogTitle>
      <AlertDialogDescription>{queue.title} · {ready.length} / {total}</AlertDialogDescription>
    </div>
    <progress class="h-1 w-full overflow-hidden rounded-full" aria-label={t('reviewTitle')} value={ready.length} max={Math.max(total,1)}></progress>
    <div class="flex flex-wrap items-center gap-2">
      <select aria-label={t('reviewAll')} class="bg-accent mr-auto rounded-md border p-1.5" disabled={busy || confirming}
        value={filter} onchange={e=>void load([0],e.currentTarget.value)}>
        <option value="">{t('reviewAll')}</option>
        {#each Object.entries(queue.filters) as [key,label] (key)}<option value={key}>{label}</option>{/each}
      </select>
      <Button size="sm" variant="outline" disabled={busy || confirming || cursors.length===1} onclick={()=>load(cursors.slice(0,-1))}>{t('prev')}</Button>
      <Button size="sm" variant="outline" data-next disabled={busy || confirming || next===null} onclick={()=>next!==null && load([...cursors,next])}>{t('next')}</Button>
    </div>
    {#if notice}<p role="status" data-review-result>{notice}</p>{/if}
    {#if error}<div role="alert" class="text-destructive wrap-anywhere">{error} <Button size="sm" variant="outline" onclick={()=>load()}>{t('retry')}</Button></div>{/if}
    <div bind:this={list} tabindex="-1" class="grid min-h-0 gap-3 overflow-y-auto pr-1 wrap-anywhere outline-none" inert={busy || confirming}>
      {#each cases as item (item.id)}
        {@const draft=drafts[item.id]}
        <article class="border-border grid min-w-0 gap-2 rounded-xl border p-3" data-case={item.id}>
          <div class="flex items-start justify-between gap-2">
            <h3 class="text-lg font-semibold">{item.title}</h3>
            {#if queue.edit}<Button size="sm" variant="ghost" data-edit onclick={()=>queue.edit?.(item.id).catch(e=>error=message(e))}>{t('edit')}</Button>{/if}
          </div>
          <p class="text-meta">{item.detail} · {item.reason}</p>
          <p class="whitespace-pre-wrap">{item.context}</p>
          {#if item.current}<p class="text-meta">{item.current}</p>{/if}
          <fieldset class="grid min-w-0 gap-2">
            <legend class="sr-only">{item.title}</legend>
            {#each item.options as option (option.id)}
              {@const selected=draft?.option===option.id}
              <label class="bg-background has-checked:border-primary has-checked:bg-accent has-disabled:opacity-50 flex cursor-pointer items-center gap-3 rounded-lg border p-3">
                <input type="radio" name={'case-'+item.id} class="accent-primary" disabled={option.disabled} checked={selected}
                  onchange={(e)=>{if(!remember(item.id,item.choose(option.id,'',false))) restoreRadios(e.currentTarget,item,draft?.option)}}/>
                <span class="grid min-w-0 grow gap-0.5">
                  <strong class="text-base">{option.title}</strong>
                  {#if option.description}<span>{option.description}</span>{/if}
                  <span class="text-meta">{option.info}</span>
                </span>
                <span class={['max-w-[35%] text-right font-semibold tabular-nums',option.tone==='success' && 'text-success',option.tone==='muted' && 'text-muted-foreground']}>{option.value}</span>
              </label>
              {#if selected && option.input}
                <label>{option.input}
                  <Input inputmode="numeric" value={draft.input} aria-invalid={!draft.preview}
                    oninput={(e)=>{if(!remember(item.id,item.choose(option.id,e.currentTarget.value,false))) e.currentTarget.value=draft.input}}/>
                </label>
              {/if}
            {/each}
          </fieldset>
          {#if draft?.preview}<p class="font-medium">{draft.preview}</p>{/if}
          {#if draft?.protected}
            <label><input type="checkbox" checked={draft.replace} onchange={(e)=>{if(!remember(item.id,item.choose(draft.option,draft.input,e.currentTarget.checked))) e.currentTarget.checked=draft.replace}}/> {t('reviewReplace')}</label>
          {/if}
          <div class="flex flex-wrap gap-2">
            {#if item.keep}<Button size="sm" variant={draft?.decision?.action==='keep'?'default':'outline'} onclick={()=>omit(item.id,'keep')}>{t('reviewKeep')}</Button>{/if}
            <Button size="sm" data-skip variant={draft?.decision?.action==='skip'?'default':'outline'} onclick={()=>omit(item.id,'skip')}>{t('reviewSkip')}</Button>
            {#if draft}<Button size="sm" variant="ghost" onclick={()=>remember(item.id)}>{t('clear')}</Button>{/if}
          </div>
        </article>
      {:else}
        {#if !busy && !error}<p class="py-4">{t('reviewEmpty')}</p>{/if}
      {/each}
    </div>
    <footer class="flex flex-wrap items-center justify-end gap-2">
      {#if busy}
        <p role="status" class="mr-auto">{t('reviewWait')} {work}</p>
        <Button variant="outline" onclick={queue.cancel}>{t('cancel')}</Button>
      {:else if confirming}
        <p class="mr-auto">{t('reviewConfirm',{changes,replaced:ready.reduce((a,d)=>a+d.replacements,0),same:ready.length-changes})}</p>
        <Button variant="outline" onclick={()=>confirming=false}>{t('cancel')}</Button>
        <Button data-apply onclick={save}>{t('confirm')}</Button>
      {:else}
        <p class="text-meta mr-auto">{t('reviewStats',{chosen:chosen.length,ready:ready.length,skipped,left:total-ready.length})}</p>
        <Button variant="outline" data-back onclick={close}>{t('close')}</Button>
        <Button data-save-decisions disabled={!ready.length} onclick={()=>confirming=true}>{t('reviewSave')}</Button>
      {/if}
    </footer>
  </AlertDialogContent>
</AlertDialog>

<style>
  progress::-webkit-progress-bar { background:var(--accent); }
  progress::-webkit-progress-value { background:var(--primary); }
</style>
