import { mount, unmount } from 'svelte';
import Analysis from '../frontend/src/Analysis.svelte';
import Editor from '../frontend/src/Editor.svelte';
import { AnalysisQuery } from '../frontend/src/analysis-query.svelte';

const calls = [];
window.ankiToolkitTransport = (request, receive) => calls.push({ request, receive });

export function show(name) {
  const form = $state({ mode: 'single', term: ' 工場 ', readings: ' こうば, ,こうじょう ', raw: '' });
  const component = name === 'analysis'
    ? mount(Analysis, { target: document.body, props: {
        form,
        analysis: new AnalysisQuery(() => 0),
      } })
    : mount(Editor, { target: document.body, props: { previous: null } });
  window.requests = calls;
  window.dispose = () => unmount(component);
}
