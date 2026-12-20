import {strict as assert} from 'node:assert';
import worker from '../worker.js';
import {test} from 'node:test';
const origin = 'https://jxst-nic.github.io';
const env = {DISCORD_WEBHOOK_URL:'https://example.invalid/mock'};
function send(files=false) {
  const body = new FormData();
  body.append('name','Test');
  body.append('message','Hello @everyone');
  if (files) body.append('files',new File(['test'],'proof.txt'));
  return worker.fetch(new Request('https://example.invalid/',{method:'POST',headers:{Origin:origin},body}),env);
}
test('Sends attachments and disables mentions',async t=>{
  const mock=t.mock.method(globalThis,'fetch',async()=>new Response(null,{status:204}));
  const r=await send(true);
  assert.equal(r.headers.get('Access-Control-Allow-Origin'),origin);
  assert.deepEqual(await r.json(),{ok:true,filesSent:1});
  const data=mock.mock.calls[0].arguments[1].body;
  assert.equal(data.get('files[0]').name,'proof.txt');
  assert.deepEqual(JSON.parse(data.get('payload_json')).allowed_mentions.parse,[]);
});
test('Reports attachment fallback',async t=>{
  let attempt=0;
  t.mock.method(globalThis,'fetch',async()=>new Response(null,{status:++attempt===1?413:204}));
  assert.deepEqual(await (await send(true)).json(),{ok:true,filesSent:0,fileFallback:true});
});
test('Does not confirm a failed delivery',async t=>{
  t.mock.method(globalThis,'fetch',async()=>new Response(null,{status:503}));
  const r=await send();
  assert.equal(r.status,502);
  assert.equal((await r.json()).ok,false);
});
