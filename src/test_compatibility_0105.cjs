const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm');
const ctx={};
vm.runInNewContext(require('node:fs').readFileSync(require('node:path').join(__dirname,'web/health_snapshot.js'),'utf8'),ctx);
const cli={current:{validated:true,version:'2026.12.21'}},sdk={proof:{version:'2026.12.21',api_compatible:true,available:true}};
const hand={fresh:true,kind:'hand',generation:'hand2',revision:'2.3',version:'3.3.0'};
const glove={fresh:true,kind:'glove',revision:'1.3',version:'1.2.0'};
const check=(row,c=cli,s=sdk)=>ctx.WujiHealth.compatibility(row,c,s);
test('quick check matches December releases by component, model and checked firmware',()=>{
  for(const row of [hand,glove,{...hand,revision:'2.2',version:'3.10.0'}]){
    assert.equal(check(row),'baseline');
    assert.equal(check({...row,version:null}),'firmware_unknown');
    assert.equal(check(row,{current:{version:'2026.12.7',validated:true}}),'components_old');
    assert.equal(check(row,cli,{proof:{...sdk.proof,version:'2026.9.30'}}),'components_old');
  }
  assert.equal(check({...hand,version:'3.2.9'}),'hand_older');
  assert.equal(check({...glove,version:'1.1.4'}),'glove_older');
  assert.equal(check({...hand,revision:'2.1'}),'archived');
  for(const change of [{fresh:false},{conflict:true},{revision:null},{generation:'hand1'}])
    assert.equal(check({...hand,...change}),null);
});
test('stale, partial, failed or busy component evidence cannot confirm compatibility',()=>{
  for(const change of [{busy:true},{error:'probe failed'},{context_current:false},{recovery_required:true},
    {catalog_current:false,phase:'expired'},{proof:{...sdk.proof,available:false}},
    {proof:null},{proof:{version:'2026.12.21',api_compatible:false}},{proof:{version:'2026.12.21x',api_compatible:true}}])
    assert.equal(check(hand,cli,{...sdk,...change}),'components_unknown');
  for(const c of [null,{...cli,busy:true},{...cli,update:{recovery_required:true}},{current:{version:'2026.12.21',validated:false}}])
    assert.equal(check(hand,c),'components_unknown');
});
