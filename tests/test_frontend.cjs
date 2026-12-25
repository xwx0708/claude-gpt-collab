// Run with node --test tests/test_frontend.cjs; no browser or package installation required.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '../web/index.html'), 'utf8');
const source = html.slice(html.indexOf('async function loadSessions()'), html.indexOf('window.addEventListener("hashchange"'));

test('the full page script has valid JavaScript syntax', () => {
  new vm.Script(html.slice(html.indexOf('<script>') + 8, html.indexOf('</script>')));
});

test('verification shows execution evidence and escapes its output', () => {
  const context = vm.createContext({icon: () => '',
    esc: s => String(s).replace(/</g, '&lt;').replace(/>/g, '&gt;'),
    claudeName: s => s,
  });
  const render = html.slice(html.indexOf('function render(ev)'), html.indexOf('// ---------- questions:'));
  vm.runInContext(render, context);
  context.ev = {who:'claude', kind:'verify', text:'test', meta:{executed:true, result:'fail', exit_code:7, duration_s:1, output:'<script>bad</script>'}};
  const result = vm.runInContext('render(ev)', context);
  assert.match(result, /退出码 7/);
  assert.match(result, /&lt;script&gt;/);
  assert.ok(!result.includes('<script>'));
});

test('initial nonempty session list opens a session and counts unseen sessions', async () => {
  const opened = [], notices = [];
  const context = vm.createContext({
    fetch: async () => ({json: async () => [{id:'a', title:'A'}, {id:'b', title:'B'}]}),
    sessionsCache: [], firstLoad: true, current: null,
    paintSessions() {}, seenSet: () => new Set(),
    toast: s => notices.push(s), open: s => opened.push(s),
    location: {hash: ''}, thread: {}, decodeURIComponent,
  });
  await vm.runInContext(source + '\nloadSessions()', context);
  assert.deepEqual(opened, ['a']);
  assert.equal(context.firstLoad, false);
  assert.match(notices[0], /2/);
});

test('roles and GPT authored actions are displayed without attributing them to Claude', () => {
  const context = vm.createContext({icon: () => '', esc: String, claudeName: s => s,
    time: s => s, md: s => s, message: (who, name, model, ts, body) => `${who} ${name} ${body}`});
  const render = html.slice(html.indexOf('function render(ev)'), html.indexOf('// ---------- questions:'));
  vm.runInContext(render, context);
  context.ev = {who:'system', kind:'session', text:'新会话', meta:{roles:{leader:'gpt',peer:'claude'}}};
  assert.match(vm.runInContext('render(ev)', context), /GPT 主导，Claude 协作/);
  context.ev = {who:'gpt', kind:'delegate', meta:{to:'claude',name:'task'}};
  assert.match(vm.runInContext('render(ev)', context), /gpt GPT .*交给 Claude/);
  context.ev = {who:'gpt', kind:'summary', text:'完成', meta:{}};
  assert.match(vm.runInContext('render(ev)', context), /GPT 的总结/);
});
