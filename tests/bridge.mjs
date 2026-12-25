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
const { BridgeError, MAX_COMMAND, call, connect, requestFits, start } = await import(bridge);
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
assert.equal(reviewState.closeDescription(true, false, false), 'Unsaved changes will be lost\n• Review decisions');
assert.equal(
  reviewState.closeDescription(true, true, true),
  'Unsaved changes will be lost\n• Settings\n• User dictionary\n• Review decisions',
);
reviewState.review.drafts = {1: {}};
let prompts = 0;
window.confirm = () => { prompts++; return false; };
const initialize = start('initialize', {});
assert.equal(prompts, 0);
assert.equal(requests.length, 1);
requests[0].receive({ok: true, value: {config: {frequency: {rules: [], overwrite: false}}}});
await initialize.result;
requests.length = 0;
const appearanceOnly = start('saveConfig', {config: {frequency: {rules: [], overwrite: false}}});
assert.equal(prompts, 0);
assert.equal(requests.length, 1);
assert.equal(requests[0].action, 'saveConfig');
assert.deepEqual(Object.keys(reviewState.review.drafts), ['1']);
requests[0].receive({ok: true, value: {frequency: {rules: [], overwrite: false}}});
await appearanceOnly.result;
requests.length = 0;
const blocked = start('saveConfig', {config: {frequency: {rules: [], overwrite: true}}});
await assert.rejects(blocked.result, error => error instanceof BridgeError && error.diagnostic.kind === 'cancelled');
assert.equal(prompts, 1);
assert.equal(requests.length, 0);
assert.deepEqual(Object.keys(reviewState.review.drafts), ['1']);
window.confirm = () => { prompts++; return true; };
const allowed = start('saveConfig', {config: {frequency: {rules: [], overwrite: true}}});
assert.equal(prompts, 2);
assert.equal(requests.length, 1);
assert.equal(requests[0].action, 'saveConfig');
assert.deepEqual(reviewState.review.drafts, {});
requests[0].receive({ok: true, value: {frequency: {rules: [], overwrite: true}}});
await allowed.result;
requests.length = 0;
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
const row = {id:123, category:'ambiguous', source:'今日',
  fields:[{name:'順位',value:'19',filled:true}],prefix:'F',tags:['F::19'],overwrite:false,
  choices:[{id:'one',score:0,meanings:['today']},{id:'two',preliminary:12,meanings:[]},
    {id:'three',meanings:[],identity:{unit:'word',origin:'user',lemma:'今日'}}]};
reply(queue.task,{ok:true,value:{cases:[row],next:null,stale:[],summary,jmdict:true,matched:1}});
const [item] = (await page).cases;
assert.equal(item.options[0].value,'0');
assert.equal(item.options[1].value,'12');
assert.equal(item.options[1].caption,'Preliminary');
assert.equal(item.options[1].description,'No definition found');
assert.equal(item.options[2].caption,'Enter manually');
assert.equal(item.choose('one','',false).decision,undefined);
assert.deepEqual(item.choose('one','',true).decision,{option:'one',action:'select',id:123,replace:true});
assert.equal(item.choose('two','',true).decision.action,'accept');
for (const input of ['','-1','1.5','101','true']) assert.equal(item.choose('three',input,true).decision,undefined);
const manual = item.choose('three','0',true);
assert.equal(manual.data.replacements,2);
assert.equal(manual.preview, 'Field 順位 19 → 0 · Tag F::19 → F::0');
assert.equal(manual.decision.value,0);
assert.deepEqual(manual.toggle,{label:'Allow replacement in this note',checked:true});
assert.equal(manual.status.text,'✓ Ready to apply');
assert.equal(manual.status.tone,'success');
const pending = item.choose('three','0',false);
assert.equal(pending.decision,undefined);
assert.equal(pending.preview,manual.preview);
assert.equal(pending.toggle.checked,false);
assert.equal(pending.status.text,'Allow replacement to proceed');
for (const key of ['protected','replacements','change','replace']) assert.equal(Object.hasOwn(manual,key),false);
assert.deepEqual(queue.confirm([manual]),[
  'Notes to change: 1 · Notes with replacements: 1',
  'Keeping existing values: 0',
  'To skip: 0',
  'Remaining in queue 0',
]);
const applying = queue.apply([manual.decision]);
assert.deepEqual(JSON.parse(commands.at(-1).slice('anki-toolkit:'.length)).args,
  {id:'plan',confirmed:true,actions:[manual.decision]});
reply(queue.task,{ok:true,value:{summary,finished:{123:'written'},state:'done'}});
assert.equal((await applying).finished[123],'written');
const statuses = ['unavailable', 'incomplete', 'unconfirmed', 'not_listed', 'insufficient', 'other'];
const missingRows = statuses.map((status, index) => ({
  id: 300 + index, category: 'missing', status, source: '猫',
  fields: [], prefix: null, tags: [], overwrite: false,
  choices: [{id: 'missing', identity: null, meanings: [], score: null, preliminary: null}]
}));
const protectedRow = {
  id: 201, category: 'protected', status: 'complete', source: '鳥',
  fields: [
    {name: 'A', value: '0', filled: true},
    {name: 'B', value: '5', filled: true},
    {name: 'C', value: ' '.repeat(4096) + '…', filled: false},
  ],
  prefix: null, tags: ['старый'], overwrite: false,
  choices: [{id: 's', identity: null, meanings: [], score: 0, preliminary: null}]
};
const expressionRow = {
  id: 202, category: 'preliminary', status: 'preliminary', source: '犬',
  fields: [{name: 'A', value: '0', filled: true}], prefix: 'F', tags: ['F::0'], overwrite: true,
  choices: [{
    id: 'p', identity: {unit: 'expression', origin: 'user', lemma: '犬', reading: 'いぬ', pos: null, sublemma: null},
    meanings: ['dog'], score: null, preliminary: 12
  }]
};
const sameRow = {
  id: 203, category: 'ambiguous', status: 'ambiguous', source: '鳥',
  fields: [{name: 'A', value: '12', filled: true}], prefix: 'F', tags: ['F::12'], overwrite: false,
  choices: [{id: 'same', identity: null, meanings: [], score: 12, preliminary: null}]
};
const secondLoad = queue.load(0, '');
reply(queue.task, {ok: true, value: {
  cases: [...missingRows, protectedRow, expressionRow, sameRow], next: null, stale: [9], summary
}});
const more = await secondLoad;
assert.deepEqual(more.stale, [9]);
assert.match(more.hint, /JMdict/);
assert.equal(more.cases[0].options[0].description, '');
assert.equal(more.cases.length, 9);
for (const missingCase of more.cases.slice(0, statuses.length)) {
  assert.ok(missingCase.reason);
  assert.equal(missingCase.title, '猫');
  for (const key of ['model', 'context', 'detail']) assert.equal(Object.hasOwn(missingCase, key), false);
  assert.equal(missingCase.options[0].title, '猫');
  assert.equal(missingCase.options[0].input !== undefined, true);
  assert.equal(missingCase.options[0].info, '');
}
assert.equal(new Set(more.cases.slice(0, statuses.length).map(c => c.reason)).size, 6);
const missingCase = more.cases[0];
assert.equal(missingCase.keep, false);
assert.equal(missingCase.choose('none', '0', false).decision, undefined);
assert.equal(missingCase.choose('missing', '101', true).decision, undefined);
assert.equal(missingCase.choose('missing', '100', true).decision.value, 100);
assert.equal(missingCase.choose('missing', '00', true).decision.value, 0);
const protectedCase = more.cases[6];
assert.ok(protectedCase.current.includes('A · 0'));
assert.ok(protectedCase.current.includes('старый'));
const kept = protectedCase.choose('s', '', false);
assert.equal(kept.decision, undefined);
assert.equal(kept.preview, 'Field A = 0 · Field B 5 → 0 · Field C → 0');
assert.equal(kept.data.replacements, 1);
assert.equal(kept.data.change, true);
assert.equal(kept.toggle.checked, false);
assert.equal(kept.status.text, 'Allow replacement to proceed');
const replacement = protectedCase.choose('s', '', true);
assert.deepEqual(replacement.decision, {
  id: 201, option: 's', replace: true, action: 'confirm'
});
assert.equal(replacement.toggle.checked, true);
assert.equal(replacement.status.text, '✓ Ready to apply');
const expressionCase = more.cases[7];
assert.equal(expressionCase.options[0].title, 'いぬ · 犬');
assert.equal(expressionCase.options[0].description, 'dog');
assert.equal(expressionCase.options[0].input, undefined);
assert.ok(expressionCase.options[0].info.includes(' · '));
const accepted = expressionCase.choose('p', '', true);
assert.equal(accepted.decision.action, 'accept');
assert.equal(accepted.preview, 'Field A 0 → 12 · Tag F::0 → F::12');
assert.equal(accepted.data.replacements, 2);
assert.equal(accepted.toggle, undefined);
assert.equal(accepted.status.text, '✓ Ready to apply');
const sameCase = more.cases[8];
assert.equal(sameCase.keep, true);
const unchanged = sameCase.choose('same', '', false);
assert.ok(unchanged.preview.length > 0);
assert.notEqual(unchanged.preview, 'Field A 0 → 12 · Tag F::0 → F::12');
assert.equal(unchanged.data.change, false);
assert.equal(unchanged.data.replacements, 0);
assert.equal(unchanged.status.text, 'Existing values will be kept');
assert.equal(unchanged.decision.action, 'select');
const manyDecisions = Array.from({length: 2000}, (_, index) => ({
  id: 10 ** 12 + index, action: 'manual', option: 'x'.repeat(64), replace: false, value: 50,
}));
assert.equal(queue.fits(manyDecisions.slice(0, 10)), true);
assert.equal(queue.fits(manyDecisions), false);
const exactBase = (
  'anki-toolkit:' +
  JSON.stringify({id: Number.MAX_SAFE_INTEGER, action: 'reviewApply', args: {x: ''}})
).length;
assert.equal(requestFits('reviewApply', {x: '日'.repeat(MAX_COMMAND - exactBase)}), true);
assert.equal(requestFits('reviewApply', {x: '日'.repeat(MAX_COMMAND - exactBase + 1)}), false);

const broken = new Error('Канал закрыт');
window.pycmd = () => { throw broken; };
await assert.rejects(call('close', {}), error => error === broken);
