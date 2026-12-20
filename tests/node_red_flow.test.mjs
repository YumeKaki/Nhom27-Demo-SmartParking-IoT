import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const flow=JSON.parse(fs.readFileSync(new URL('../integrations/node-red-v2-local.json',import.meta.url)));
test('local Node-RED is observation only with versioned validation',()=>{
 assert.equal(flow.filter(n=>n.type==='mqtt out').length,0);
 assert.equal(flow.find(n=>n.type==='mqtt-broker').broker,'127.0.0.1');
 const code=flow.find(n=>n.id==='validate').func;
 const memory=new Map();const sandbox={msg:{payload:{}},global:{get:k=>memory.get(k),set:(k,v)=>memory.set(k,v)}};
 const result=vm.runInNewContext('(function(){'+code+'})()',sandbox);
 assert.equal(result,null);assert.equal(memory.get('rejected'),1);
});
