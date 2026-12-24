import { mount, unmount } from 'svelte';
import Resolution from '../frontend/src/Resolution.svelte';
import Analysis from '../frontend/src/Analysis.svelte';
import Editor from '../frontend/src/Editor.svelte';
import { AnalysisQuery } from '../frontend/src/analysis-query.svelte';
import { textResolutionQueue } from './resolution-consumer';

const calls = [];
window.ankiToolkitTransport = (request, receive) => calls.push({ request, receive });
const contourStyle = {
  highColor: '#d66796',
  lowColor: '#708bd4',
  width: 2.5,
  radius: 6,
  padding: 10,
  fontScale: 1,
};

export function show(name, delay = 0, applyDelay = 0) {
  if (name==='resolution') {
    const drafts=$state({});
    window.loadCount=0;
    const queue=textResolutionQueue();
    if (delay) {
      const load=queue.load;
      queue.load=async (...args) => {
        await new Promise(resolve => setTimeout(resolve, delay));
        return load(...args);
      };
    }
    if (applyDelay) {
      const apply=queue.apply;
      queue.apply=async (...args) => {
        await new Promise(resolve => setTimeout(resolve, applyDelay));
        return apply(...args);
      };
    }
    const view=mount(Resolution,{target:document.body,props:{queue,drafts,close:()=>{}}});
    window.dispose=()=>unmount(view);
    return;
  }
  const form = $state({ mode: 'single', term: ' 工場 ', readings: ' こうば, ,こうじょう ', raw: '' });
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
      } });
  window.requests = calls;
  window.dispose = () => unmount(component);
}
