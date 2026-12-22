import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire, registerHooks } from 'node:module';
import { fileURLToPath } from 'node:url';

const frontend = createRequire(new URL('../frontend/package.json', import.meta.url));
const ts = frontend('typescript');
const remapping = frontend('@jridgewell/remapping');
const { compileModule } = frontend('svelte/compiler');

// Читаем контракт из дерева TypeScript независимо от пробелов и переносов.
const bridge = new URL('../frontend/src/bridge.ts', import.meta.url);
const tree = ts.createSourceFile('bridge.ts', readFileSync(bridge, 'utf8'), ts.ScriptTarget.Latest);
const contract = tree.statements.find(node => ts.isTypeAliasDeclaration(node) && node.name.text === 'Contract');
const actions = contract.type.members.map(member => member.name.text);
assert.equal(new Set(actions).size, actions.length);
console.log(JSON.stringify(actions));

registerHooks({
  resolve(specifier, context, next) {
    if (['./review.svelte', './bridge', './lib/i18n', './format'].includes(specifier)) return next(specifier + '.ts', context);
    return next(specifier, context);
  },
  load(url, context, next) {
    if (url.endsWith('.json')) return next(url, { ...context, importAttributes: { type: 'json' } });
    if (!url.endsWith('.ts')) return next(url, context);
    const filename = fileURLToPath(url);
    const result = ts.transpileModule(readFileSync(filename, 'utf8'), {
      fileName: filename,
      compilerOptions: { target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext, sourceMap: true, inlineSources: true },
    });
    let source = result.outputText.split('//# sourceMappingURL=')[0];
    let map = JSON.parse(result.sourceMapText);
    if (filename.endsWith('.svelte.ts')) {
      const compiled = compileModule(source, { filename, generate: 'client' });
      source = compiled.js.code;
      // compileModule описывает переход к JavaScript после удаления типов.
      map = remapping([compiled.js.map, map], () => null);
    }
    const data = Buffer.from(JSON.stringify(map)).toString('base64');
    return { format: 'module', shortCircuit: true, source: source + '\n//# sourceMappingURL=data:application/json;base64,' + data };
  },
});

globalThis.window = new EventTarget();
globalThis.document = { querySelector: () => null, documentElement: {} };
const { BridgeError, call, connect, start } = await import(bridge);
await assert.rejects(connect(), BridgeError);
await assert.rejects(call('close', {}), error => error instanceof BridgeError && error.diagnostic.kind === 'host_missing');

const requests = [];
window.ankiToolkitTransport = (request, receive) => requests.push({ ...request, receive });
await connect();
const reviewState = await import('../frontend/src/review.svelte.ts');
assert.equal(reviewState.discardReviewDrafts(() => { throw new Error('empty draft prompt'); }), true);
reviewState.review.drafts = {1: {}};
assert.equal(reviewState.discardReviewDrafts(() => false), false);
assert.deepEqual(Object.keys(reviewState.review.drafts), ['1']);
assert.equal(reviewState.discardReviewDrafts(() => true), true);
assert.deepEqual(reviewState.review.drafts, {});
const { AnalysisQuery } = await import('../frontend/src/analysis-query.svelte.ts');
let revision = 0;
const analysis = new AnalysisQuery(() => revision);
const first = analysis.check('語');
const second = analysis.check('語');
const [old, current] = requests;
assert.notEqual(old.id, current.id);
assert.equal(current.action, 'analyze');
assert.deepEqual(current.args, { query: '語' });
const failure = { ok: false, error: { kind: 'storage', message: 'Индекс недоступен' } };
const success = { ok: true, value: { status: 'found' } };
current.receive(failure);
await second;
old.receive(success);
await first;
assert.equal(analysis.current.error, failure.error.message);
assert.equal(analysis.current.pending, false);
assert.equal(analysis.current.result, null);
const retry = analysis.check('語');
revision++;
requests[2].receive(success);
await retry;
assert.equal(analysis.current, null);
analysis.refresh('別');
assert.equal(requests.length, 3);
analysis.refresh('語');
analysis.refresh('語');
assert.equal(requests.length, 4);
assert.equal(analysis.current.pending, true);
requests[3].receive(success);
await Promise.resolve();
assert.equal(analysis.current.request, requests[3].id);
assert.equal(analysis.current.result, success.value);
assert.equal(analysis.current.error, '');
const cleared = analysis.check('別');
analysis.clear();
requests[4].receive(failure);
await cleared;
assert.equal(analysis.current, null);

const commands = [];
window.pycmd = (command, receive) => { commands.push(command); receive(null); };
document.querySelector = () => ({});
await connect();
const a = start('segment', { reading: 'ご' });
const b = start('close', {});
assert.equal(commands[0], 'anki-toolkit:' + JSON.stringify({ id: a.id, action: 'segment', args: { reading: 'ご' } }));
function reply(id, value) {
  window.dispatchEvent(new CustomEvent('anki-toolkit:reply', { detail: { id, ...value } }));
}
reply(-1, success);
reply(b.id, failure);
reply(b.id, success);
reply(a.id, { ok: true, value: { morae: ['ご'] } });
await assert.rejects(b.result, error => error instanceof BridgeError && error.diagnostic === failure.error);
assert.deepEqual(await a.result, { morae: ['ご'] });
const { frequencyQueue } = await import('../frontend/src/frequencyQueue.ts');
const summary = {id:'plan',counts:{review:1}};
const queue = frequencyQueue(summary, value => assert.equal(value.id,'plan'));
const page = queue.load(0,'ambiguous');
const row = {id:123, category:'ambiguous', source:'今日', context:'説明', detail:'現在',
  fields:[{name:'順位',value:'19'}],prefix:'F',tags:['F::19'],overwrite:false,
  choices:[{id:'one',score:0,meanings:['today']},{id:'two',preliminary:12,meanings:[]},
    {id:'three',meanings:[],identity:{unit:'word',origin:'user',lemma:'今日'}}]};
reply(queue.task,{ok:true,value:{cases:[row],next:null,stale:[],summary}});
const [item] = (await page).cases;
assert.equal(item.options[0].value,'0');
assert.equal(item.choose('one','',false).decision,undefined);
assert.deepEqual(item.choose('one','',true).decision,{option:'one',action:'select',id:123,replace:true});
assert.equal(item.choose('two','',true).decision.action,'accept');
for (const input of ['','-1','1.5','101','true']) assert.equal(item.choose('three',input,true).decision,undefined);
const manual = item.choose('three','0',true);
assert.equal(manual.replacements,2);
assert.equal(manual.decision.value,0);
const applying = queue.apply([manual.decision]);
assert.deepEqual(JSON.parse(commands.at(-1).slice('anki-toolkit:'.length)).args,
  {id:'plan',confirmed:true,actions:[manual.decision]});
reply(queue.task,{ok:true,value:{summary,finished:{123:'written'},state:'done'}});
assert.equal((await applying).finished[123],'written');

const broken = new Error('Канал закрыт');
window.pycmd = () => { throw broken; };
await assert.rejects(call('close', {}), error => error === broken);
