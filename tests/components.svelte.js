import { mount, unmount } from 'svelte';
import Analysis from '../frontend/src/Analysis.svelte';
import Editor from '../frontend/src/Editor.svelte';
import { AnalysisQuery } from '../frontend/src/analysis-query.svelte';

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

export function show(name) {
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
