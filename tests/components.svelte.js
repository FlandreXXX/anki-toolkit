import { mount, unmount } from 'svelte';
import Resolution from '../frontend/src/Resolution.svelte';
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
  if (name==='resolution') {
    const drafts=$state({});
    window.loadCount=0;
    const queue={
      session:'text',title:'Spelling',total:5,filters:{},cancel:()=>{},fits:()=>!window.blockFits,
      async edit(id) { window.edited=id; },
      async load() {
        window.loadCount++;
        return {next:null,stale:[],cases:[1,2].map(id=>({
          id,title:'Title '+id,reason:'Spelling',current:'',keep:false,
          options:['color','colour'].map(title=>({id:title,title})),
          choose:option=>({option,preview:option,change:true,replacements:0,decision:{id,action:'select',option,replace:false}})
        }))};
      },
      async apply(actions) {
        if (!window.attempt) {
          window.attempt=true;
          throw new Error('test');
        }
        window.decisions=actions;
        return {state:'done',finished:{1:'written',2:'skipped'}};
      }
    };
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
