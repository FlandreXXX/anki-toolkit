import { mount, unmount } from 'svelte';
import Resolution from '../frontend/src/Resolution.svelte';
import Analysis from '../frontend/src/Analysis.svelte';
import Manual from '../frontend/src/Manual.svelte';
import Editor from '../frontend/src/Editor.svelte';
import { AnalysisQuery } from '../frontend/src/analysis-query.svelte';
import { textResolutionQueue } from './resolution-consumer';

const calls = [];
window.ankiToolkitTransport = (request, receive) => {
  calls.push({ request, receive });
  if (request.action === 'morphology') receive({ ok: true, value: true });
};
const contourStyle = {
  highColor: '#d66796',
  lowColor: '#708bd4',
  width: 2.5,
  radius: 6,
  padding: 10,
  fontScale: 1,
};

function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}

export function show(name, delay = 0, applyDelay = 0) {
  if (name==='resolution') {
    const options = typeof delay === 'object' && delay !== null
      ? delay
      : { loadDelay: delay, applyDelay };
    const drafts=$state({});
    window.loadCount=0;
    window.editStale=false;
    const queue=textResolutionQueue();
    if (options.staleAfterEdit) {
      const edit=queue.edit;
      queue.edit=async id => {
        await edit(id);
        window.editStale=true;
      };
      const load=queue.load;
      queue.load=async (...args) => {
        const result=await load(...args);
        if (!window.editStale) return result;
        window.editStale=false;
        return { ...result, stale: [1] };
      };
    }
    const holds = { load: options.holdLoad ? deferred() : null, apply: options.holdApply ? deferred() : null };
    window.resolutionHold = {
      load: () => holds.load?.resolve(),
      apply: () => holds.apply?.resolve(),
    };
    if (options.loadDelay || holds.load) {
      const load=queue.load;
      queue.load=async (...args) => {
        if (holds.load) await holds.load.promise;
        if (options.loadDelay) await new Promise(resolve => setTimeout(resolve, options.loadDelay));
        return load(...args);
      };
    }
    if (options.applyDelay || holds.apply) {
      const apply=queue.apply;
      queue.apply=async (...args) => {
        if (holds.apply) await holds.apply.promise;
        if (options.applyDelay) await new Promise(resolve => setTimeout(resolve, options.applyDelay));
        return apply(...args);
      };
    }
    const view=mount(Resolution,{target:document.body,props:{queue,drafts,close:()=>{}}});
    window.dispose=()=>unmount(view);
    return;
  }
  if (name==='manual') {
    const view=mount(Manual,{target:document.body,props:{busy:false,onInstall:async()=>{}}});
    window.requests = calls;
    window.dispose=()=>unmount(view);
    return;
  }
  const form = $state({ mode: 'single', term: ' 工場 ', readings: ' こうば, ,こうじょう ', raw: '' });
  const editorProps = typeof delay === 'object' && delay !== null ? delay : {};
  const component = name === 'analysis'
    ? mount(Analysis, { target: document.body, props: {
        form,
        analysis: new AnalysisQuery(() => 0),
        contourStyle,
        onEdit: () => {},
      } })
    : mount(Editor, { target: document.body, props: {
        previous: null,
        contourStyle,
        onDone: () => {},
        onSaving: () => {},
        ...editorProps,
      } });
  window.requests = calls;
  window.dispose = () => unmount(component);
}
