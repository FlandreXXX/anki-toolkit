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
  let loadFailed = $state(false);
  let error = $state('');
  let notice = $state('');
  let hint = $state('');
  let matched = $state<number>();
  let pages = $state<number>();
  let limited = $state(false);
  let applying = $state(false);
  let list: HTMLDivElement;
  let alive = true;
  const chosen = $derived(Object.values(drafts));
  const ready = $derived(chosen.filter(d => d.decision));
  const skipped = $derived(ready.filter(d => d.decision?.action==='skip').length);
  const changes = $derived(ready.filter(d => d.change).length);
  const replaced = $derived(ready.filter(d => d.replacements > 0).length);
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
    loadFailed=false;
    error='';
    const session=queue.session;
    try {
      const result=await queue.load(path[path.length-1],category);
      if (!alive || session!==queue.session) return;
      for (const id of result.stale) delete drafts[id];
      if (result.stale.length) {
        notice=t('reviewStale');
        if (result.next !== null || path.length > 1) {
          busy=false;
          await load([0],category);
          return;
        }
      }
      for (const item of result.cases) {
        const d=drafts[item.id];
        if (d?.option && !item.options.some(o=>o.id===d.option)) {
          delete drafts[item.id];
          notice=t('reviewStale');
        }
      }
      hint=result.hint ?? '';
      matched=result.matched;
      pages=result.pages;
      cases=result.cases;
      next=result.next;
      filter=category;
      cursors=path;
      list.scrollTop=0;
      list.focus();
    } catch (reason) { loadFailed=true; error=message(reason); }
    finally { busy=false; }
  }

  function remember(id:number,draft?:Draft): boolean {
    if (draft) {
      const next={...drafts,[id]:draft};
      const actions=Object.values(next).flatMap(item=>item?.decision ? [item.decision] : []);
      if (!queue.fits(actions)) {
        limited=true;
        return false;
      }
    }
    if (draft) drafts[id]=draft;
    else delete drafts[id];
    limited=false;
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
      limited=true;
      return;
    }
    confirming=false;
    work='';
    busy=true;
    applying=true;
    loadFailed=false;
    limited=false;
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
      applying=false;
      await load([0]);
    } catch (reason) { error=message(reason); }
    finally { busy=applying=false; }
  }
</script>

<AlertDialog open onOpenChange={open=>{ if (!open && !busy) close(); }}>
  <AlertDialogContent class="bg-card w-[calc(100%-1rem)] gap-2 rounded-xl p-3 sm:max-w-4xl" data-resolution>
    <div class="flex flex-wrap items-center justify-between gap-x-2">
      <AlertDialogTitle>{t('reviewTitle')}</AlertDialogTitle>
      <AlertDialogDescription>{queue.title}{#if total}{' · '}{t('reviewReady')} {ready.length} / {total}{/if}</AlertDialogDescription>
    </div>
    {#if total}
      <progress class="h-1 w-full shrink-0 overflow-hidden rounded-full" aria-label={t('reviewReady')} value={ready.length} max={total}></progress>
      <div class="flex flex-wrap items-center gap-x-2">
        {#if Object.keys(queue.filters).length}
          <select aria-label={t('reviewAll')} class="bg-accent rounded-md border p-1" disabled={busy || confirming}
            value={filter} onchange={e=>void load([0],e.currentTarget.value)}>
            <option value="">{t('reviewAll')}</option>
            {#each Object.entries(queue.filters) as [key,label] (key)}<option value={key}>{label}</option>{/each}
          </select>
        {/if}
        {#if matched !== undefined}<span class="text-meta">{t('reviewCount',{count:matched})}</span>{/if}
        {#if cursors.length>1 || next!==null}
          <Button class="ml-auto" size="sm" variant="outline" aria-label={t('prev')} disabled={busy || confirming || cursors.length===1} onclick={()=>load(cursors.slice(0,-1))}>←</Button>
          <span class="tabular-nums">{cursors.length}{#if pages} / {pages}{/if}</span>
          <Button size="sm" variant="outline" aria-label={t('next')} data-next disabled={busy || confirming || next===null} onclick={()=>next!==null && load([...cursors,next])}>→</Button>
        {/if}
        {#if hint}<span class="text-meta">{hint}</span>{/if}
      </div>
    {/if}
    {#if notice}<p class="text-meta" role="status" data-review-result>{notice}</p>{/if}
    {#if limited && !confirming}<p role="alert">{t('reviewTooLarge',{count:ready.length})} {queue.limit ?? ''}</p>{/if}
    {#if error}<div role="alert" class="text-destructive wrap-anywhere">{error} {#if loadFailed}<Button size="sm" variant="outline" onclick={()=>load()}>{t('retry')}</Button>{/if}</div>{/if}
    <div bind:this={list} tabindex="-1" class="grid min-h-0 content-start gap-2 overflow-y-auto pr-1 wrap-anywhere outline-none" inert={busy || confirming}>
      {#each cases as item (item.id)}
        {@const draft=drafts[item.id]}
        <article class="border-border grid min-w-0 gap-1 rounded-xl border px-3 py-2" data-case={item.id}>
          <div class="flex flex-wrap items-center gap-x-2">
            <h3 class="text-lg font-semibold">{item.title}</h3>
            <span>{item.reason}</span>
            <span class="text-meta ml-auto min-w-0 max-w-[32%] text-right">{item.detail}</span>
            {#if queue.edit}<Button size="sm" variant="ghost" data-edit onclick={()=>queue.edit?.(item.id).catch(e=>error=message(e))}>{t('reviewEdit')}</Button>{/if}
          </div>
          <p class="whitespace-pre-wrap"><span class="text-meta mr-2">{t('reviewContext')}{#if item.contextField}{' · '}{item.contextField}{/if}</span>{item.context}</p>
          {#if item.current && !draft?.preview}<p class="text-meta">{item.current}</p>{/if}
          <fieldset class="grid min-w-0 gap-1">
            <legend class="sr-only">{item.title}</legend>
            {#each item.options as option (option.id)}
              {@const selected=draft?.option===option.id}
              <label class="bg-background has-checked:border-primary has-checked:bg-accent has-disabled:opacity-50 flex cursor-pointer items-center gap-3 rounded-lg border px-3 py-1.5">
                <input type="radio" name={'case-'+item.id} class="accent-primary" disabled={option.disabled} checked={selected}
                  onchange={(e)=>{if(!remember(item.id,item.choose(option.id,'',false))) restoreRadios(e.currentTarget,item,draft?.option)}}/>
                <span class="min-w-0 grow">
                  <strong class="mr-2 text-base">{option.title}</strong>
                  {#if option.info}<span class="text-meta">{option.info}</span>{/if}
                  {#if option.description}<span class="block">{option.description}</span>{/if}
                </span>
                {#if option.value}
                  <span class="max-w-[35%] shrink-0 text-right">
                    <strong class={['text-base tabular-nums',option.tone==='success' && 'text-success']}>{option.value}</strong>
                    {#if option.caption || option.input}<span class="text-meta block">{option.caption ?? option.input}</span>{/if}
                  </span>
                {/if}
              </label>
              {#if selected && option.input}
                <label class="flex flex-wrap items-center gap-2">{option.input}
                  <Input class="w-24" inputmode="numeric" value={draft.input} aria-invalid={!draft.preview}
                    oninput={(e)=>{if(!remember(item.id,item.choose(option.id,e.currentTarget.value,false))) e.currentTarget.value=draft.input}}/>
                  {#if !draft.preview}<span class="text-destructive" role="alert">{option.invalid}</span>{/if}
                </label>
              {/if}
            {/each}
          </fieldset>
          {#if draft?.preview}<p class="font-medium">{draft.preview}</p>{/if}
          {#if draft?.protected}
            <label><input class="accent-primary align-middle" type="checkbox" checked={draft.replace} onchange={(e)=>{if(!remember(item.id,item.choose(draft.option,draft.input,e.currentTarget.checked))) e.currentTarget.checked=draft.replace}}/> {t('reviewReplace')}</label>
          {/if}
          <div class="flex flex-wrap items-center gap-1">
            {#if item.keep}<Button size="sm" variant="outline" aria-pressed={draft?.decision?.action==='keep'} onclick={()=>omit(item.id,'keep')}>{t('reviewKeep')}</Button>{/if}
            <Button size="sm" data-skip variant="outline" aria-pressed={draft?.decision?.action==='skip'} onclick={()=>omit(item.id,'skip')}>{t('reviewSkip')}</Button>
            {#if draft}
              <Button size="sm" variant="ghost" onclick={()=>remember(item.id)}>{t('reviewReset')}</Button>
              <span class="ml-auto font-medium" role="status">
                {#if draft.decision?.action==='skip'}{t('reviewSkipped')}
                {:else if draft.decision && !draft.change}{t('reviewKept')}
                {:else if draft.decision}<span class="text-success">✓ {t('reviewReady')}</span>
                {:else if draft.protected}{t('reviewPending')}{/if}
              </span>
            {/if}
          </div>
        </article>
      {:else}
        {#if !busy && !error}
          <div class="grid justify-items-center gap-2 py-6">
            {#if total}
              <p>{t('reviewFiltered')}</p>
              <Button variant="outline" onclick={()=>load([0],'')}>{t('reviewAll')}</Button>
            {:else}
              <h3 class="text-success text-lg font-semibold">✓ {t('reviewDone')}</h3>
              <p>{t('reviewEmpty')}</p>
            {/if}
          </div>
        {/if}
      {/each}
    </div>
    <footer class="flex shrink-0 flex-wrap items-center justify-end gap-2">
      {#if busy}
        <p role="status" class="mr-auto">{t(applying?'reviewWriting':'reviewWait')} {work}</p>
        <Button variant="outline" onclick={queue.cancel}>{t('cancel')}</Button>
      {:else if confirming}
        <div class="border-primary bg-accent w-full rounded-lg border-l-4 px-3 py-2" role="status">
          <strong>{t('reviewQuestion')}</strong>
          <span class="text-meta ml-2">{t('reviewScope')} · {ready.length}</span>
          <div class="flex flex-wrap gap-x-4">
            <span>{t('reviewConfirm',{changes,replaced})}</span>
            <span>{t('reviewKeepCount',{kept:ready.length-changes-skipped})}</span>
            <span>{t('reviewSkipCount',{skipped})}</span>
            <span>{t('reviewLeft',{left:total-ready.length})}</span>
          </div>
        </div>
        <Button variant="outline" onclick={()=>confirming=false}>{t('reviewBack')}</Button>
        <Button data-apply onclick={save}>{t('reviewApply')}</Button>
      {:else}
        {#if total}<p class="text-meta mr-auto">{t('reviewStats',{chosen:chosen.length,skipped,left:total-ready.length})}</p>{/if}
        <Button variant="outline" data-back onclick={close}>{t('close')}</Button>
        {#if total}<Button data-save-decisions disabled={!ready.length} onclick={()=>{error=''; confirming=true}}>{t('reviewSave')}</Button>{/if}
      {/if}
    </footer>
  </AlertDialogContent>
</AlertDialog>

<style>
  progress::-webkit-progress-bar { background:var(--accent); }
  progress::-webkit-progress-value { background:var(--primary); }
</style>
